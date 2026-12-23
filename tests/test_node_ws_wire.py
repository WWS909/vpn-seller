"""Import a node's WS link into real Xray and exercise TLS termination on loopback."""
import importlib.util
import json
import os
import select
import socket
import ssl
import subprocess
import time
import uuid
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from test_load import _xray_client
from test_node import AGENT

LOCAL = "127.0.0.1"
DOMAIN = "vpn.example.org"
PATH = "/abc12345"


def _start(stack, tmp, binary, config, port):
    path = tmp / f"{port}.json"
    path.write_text(json.dumps(config))
    log = stack.enter_context(path.with_suffix(".log").open("w+"))
    proc = subprocess.Popen([binary, "run", "-c", path], cwd=tmp, stdout=log, stderr=log)
    stack.callback(proc.wait, timeout=5)
    stack.callback(proc.terminate)
    for _ in range(80):
        if proc.poll() is not None:
            break
        try:
            socket.create_connection((LOCAL, port), timeout=.2).close()
            return proc
        except OSError:
            time.sleep(.05)
    log.seek(0)
    pytest.fail(f"Xray did not listen on {port}: {log.read()}")


def _ws_proxy(backend_port, upgraded):
    class Proxy(BaseHTTPRequestHandler):
        # Leave WS frames on the socket when HTTP switches protocols.
        rbufsize = 0

        def do_GET(self):
            if (self.path != PATH or self.headers.get("Host", "").split(":")[0] != DOMAIN
                    or self.headers.get("Upgrade", "").lower() != "websocket"):
                self.send_error(404)
                return
            with socket.create_connection((LOCAL, backend_port), timeout=5) as upstream:
                headers = b"".join(f"{k}: {v}\r\n".encode("latin1") for k, v in self.headers.items())
                upstream.sendall(self.raw_requestline + headers + b"\r\n")
                with upstream.makefile("rb", buffering=0) as response:
                    status = response.readline(8192)
                    if not status.startswith(b"HTTP/1.1 101 "):
                        self.send_error(502)
                        return
                    upgraded.set()
                    self.connection.sendall(status)
                peers = {upstream: self.connection, self.connection: upstream}
                try:
                    while True:
                        ready, _, _ = select.select(list(peers), [], [], 5)
                        if not ready:
                            return
                        for src in ready:
                            chunk = src.recv(65536)
                            if not chunk:
                                return
                            peers[src].sendall(chunk)
                except OSError:
                    pass  # the node closes the socket on rejected credentials

    return Proxy


@pytest.mark.skipif(not os.getenv("XRAY_TEST_BIN"), reason="set XRAY_TEST_BIN to exercise WS over TLS")
def test_ws_tls_through_reverse_proxy(tmp_path, monkeypatch):
    from app.providers.node import NodePanel

    xray = str(Path(os.environ["XRAY_TEST_BIN"]).resolve())
    for key, value in {"BN_XRAY_BIN": xray, "BN_STATE_DIR": tmp_path, "BN_XRAY_ASSETS": tmp_path,
                       "BN_RESTART_CMD": "/bin/true", "BN_XRAY_CONF": tmp_path / "node.json"}.items():
        monkeypatch.setenv(key, str(value))
    spec = importlib.util.spec_from_file_location("ws_agent", AGENT)
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)
    node = agent.Node(agent.new_state(LOCAL, "localhost"))
    # Stage a real config with the test supervisor. Start it on isolated ports below.
    apply = node.apply_full
    monkeypatch.setattr(node, "apply_full", lambda state: apply(state, initial=True))
    uid = str(uuid.uuid4())
    node.state["clients"]["tester"] = {"uuid": uid, "enable": True, "tags": []}
    info = node.settings({"tcp_port": 2443, "ws_mode": "live", "ws_host": DOMAIN, "ws_path": PATH})
    panel = NodePanel(SimpleNamespace(url="https://127.0.0.1:23456", api_token="", inbound_ids=""))
    links = panel.entry_links(info, uid)
    link, = [v for v in links if parse_qs(urlsplit(v).query).get("type") == ["ws"]]
    parts = urlsplit(link)
    q = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True, strict_parsing=True).items()}
    assert parts.scheme == "vless" and parts.hostname == DOMAIN and parts.port == 443
    assert q["security"] == "tls" and q["host"] == q["sni"] == DOMAIN and q["path"] == PATH
    assert q.get("encryption", "none") == "none" and not q.get("flow") and q["alpn"] == "http/1.1"
    assert not {"allowinsecure", "insecure", "skip-cert-verify"} & {k.lower() for k in q}
    assert str(uuid.UUID(parts.username)) == parts.username != uid

    cert = tmp_path / "cert.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-days", "1", "-subj", f"/CN={DOMAIN}", "-addext", f"subjectAltName=DNS:{DOMAIN}",
                    "-keyout", "key.pem", "-out", cert], check=True, capture_output=True, timeout=10, cwd=tmp_path)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, tmp_path / "key.pem")
    tls.set_alpn_protocols(["http/1.1"])
    tls.set_servername_callback(
        lambda sock, name, ctx: None if name == DOMAIN else ssl.ALERT_DESCRIPTION_UNRECOGNIZED_NAME)
    upgraded = Event()
    received = []

    class Origin(BaseHTTPRequestHandler):
        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            received.append(data)
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data[::-1])

    with ExitStack() as stack:
        with ExitStack() as ports:
            sockets = [ports.enter_context(socket.socket()) for _ in range(4)]
            for sock in sockets:
                sock.bind((LOCAL, 0))
            backend, good, bad, untrusted = [sock.getsockname()[1] for sock in sockets]
            origin = stack.enter_context(ThreadingHTTPServer((LOCAL, 0), Origin))
            proxy = stack.enter_context(ThreadingHTTPServer((LOCAL, 0), _ws_proxy(backend, upgraded)))
        proxy.socket = tls.wrap_socket(proxy.socket, server_side=True)
        for server in (proxy, origin):
            Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)

        cfg = json.loads((tmp_path / "node.json").read_text())
        ws, = [i for i in cfg["inbounds"] if i.get("streamSettings", {}).get("network") == "ws"]
        assert ws["listen"] == LOCAL and ws["port"] == 10086
        ws["port"] = backend
        cfg["inbounds"] = [ws]
        cfg.pop("dns", None)
        cfg["routing"]["rules"].insert(0, {"type": "field", "inboundTag": [ws["tag"]], "ip": [LOCAL],
                                           "port": str(origin.server_port), "outboundTag": "direct"})
        direct = next(o for o in cfg["outbounds"] if o["tag"] == "direct")
        direct["settings"]["finalRules"] = [{"action": "allow", "network": "tcp", "ip": [LOCAL + "/32"],
                                             "port": origin.server_port}, {"action": "block"}]
        server = _start(stack, tmp_path, xray, cfg, backend)
        for port in (good, bad, untrusted):
            client = _xray_client(link, port)
            out = client["outbounds"][0]
            # Keep certificate validation, SNI and WS Host from the published profile.
            # Override only the socket destination, so no DNS or public traffic is needed.
            out["settings"].update(address=LOCAL, port=proxy.server_port)
            if port == bad:
                out["settings"]["id"] = uid  # the original REALITY credential must not work here
            settings = {"serverName": q["sni"], "fingerprint": q["fp"], "alpn": q["alpn"].split(",")}
            if port != untrusted:
                settings["certificates"] = [{"certificateFile": str(cert), "usage": "verify"}]
            out["streamSettings"]["tlsSettings"] = settings
            out["streamSettings"]["wsSettings"] = {"path": q["path"], "host": q["host"]}
            _start(stack, tmp_path, xray, client, port)

        payload = os.urandom(65536)

        def post(port):
            upgraded.clear()
            result = subprocess.run(["curl", "-q", "--silent", "--fail", "--noproxy", "",
                                     "--socks5", f"{LOCAL}:{port}", "--max-time", "5", "--data-binary", "@-",
                                     f"http://{LOCAL}:{origin.server_port}/echo"],
                                    input=payload, capture_output=True, timeout=7)
            assert upgraded.is_set() == (port != untrusted)
            return result

        assert post(untrusted).returncode != 0
        assert "certificate" in (tmp_path / f"{untrusted}.log").read_text().lower()
        successful = post(good)
        assert successful.returncode == 0 and successful.stdout == payload[::-1]
        assert post(bad).returncode != 0
        assert server.poll() is None and received == [payload]
