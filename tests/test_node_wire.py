"""Sell, renew and revoke a subscription through the bundled node and a real Xray.

Set XRAY_TEST_BIN to an Xray executable. All endpoints, including the TLS
destination, listen on loopback. No root privileges or external sites needed.
"""
import base64
import json
import os
import socket
import ssl
import subprocess
import sys
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import tg
from test_load import _xray_client
from test_node import AGENT


@pytest.mark.skipif(not os.getenv("XRAY_TEST_BIN"), reason="set XRAY_TEST_BIN to run the real node")
def test_shop_node_carries_and_revokes_traffic(client, admin, env, monkeypatch, tmp_path):
    with ExitStack() as ports:
        sockets = [ports.enter_context(socket.socket()) for _ in range(6)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        api, control, tcp, xhttp, origin, socks = [sock.getsockname()[1] for sock in sockets]

    xray = str(Path(os.environ["XRAY_TEST_BIN"]).resolve())
    node_env = dict(os.environ, BN_STATE_DIR=str(tmp_path), BN_XRAY_BIN=xray, BN_RESTART_CMD="/bin/true",
                    BN_XRAY_CONF=str(tmp_path / "config.json"), BN_XRAY_ASSETS=str(tmp_path),
                    BN_API_ADDR=f"127.0.0.1:{control}")
    def run(*cmd):
        return subprocess.check_output(cmd, env=node_env, cwd=tmp_path, stderr=subprocess.PIPE, timeout=20, text=True)

    run("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
        "-nodes", "-days", "1", "-subj", "/CN=localhost", "-keyout", "key.pem", "-out", "cert.pem")
    run(sys.executable, AGENT, "init", "--host", "127.0.0.1", "--listen", f"127.0.0.1:{api}",
        "--tcp-port", str(tcp), "--xhttp-port", str(xhttp))
    line = run(sys.executable, AGENT, "connect").strip()
    config = json.loads((tmp_path / "config.json").read_text())
    for inbound in config["inbounds"]:
        inbound["listen"] = "127.0.0.1"
        if inbound["tag"] != "api":
            inbound["streamSettings"]["realitySettings"]["target"] = f"127.0.0.1:{origin}"
    config["routing"]["rules"].insert(0, {"type": "field", "inboundTag": ["vless-tcp"], "ip": ["127.0.0.1"],
                                          "port": str(origin), "outboundTag": "direct"})
    direct = next(o for o in config["outbounds"] if o["tag"] == "direct")
    direct["settings"]["finalRules"] = [{"action": "allow", "network": "tcp", "ip": ["127.0.0.1/32"],
                                         "port": origin}, {"action": "block"}]
    (tmp_path / "loopback.json").write_text(json.dumps(config))
    node_env["BN_RESTART_CMD"] = "/bin/false"  # adding a customer must use the live API
    monkeypatch.setenv("PAYMENTS_TEST_MODE", "1")
    env.__init__()

    with ExitStack() as processes:
        def start(*cmd, port):
            proc = subprocess.Popen(cmd, cwd=tmp_path, env=node_env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            def stop():
                proc.terminate()
                proc.communicate(timeout=10)
            processes.callback(stop)
            for _ in range(80):
                if proc.poll() is not None:
                    pytest.fail(proc.stderr.read().decode())
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=.2).close()
                    return
                except OSError:
                    time.sleep(.05)
            pytest.fail(f"{cmd[0]} did not start listening on {port}")

        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
        tls.set_ecdh_curve("X25519")
        tls.set_alpn_protocols(["h2", "http/1.1"])

        class Origin(BaseHTTPRequestHandler):
            def setup(self):
                self.request = tls.wrap_socket(self.request, server_side=True)
                super().setup()

            def finish(self):
                try:
                    super().finish()
                finally:
                    self.request.close()

            def do_GET(self):
                body = b"VPN Seller test origin"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        http = processes.enter_context(ThreadingHTTPServer(("127.0.0.1", origin), Origin))
        http.handle_error = lambda *args: None  # REALITY probes may close during the handshake
        Thread(target=http.serve_forever, daemon=True).start()
        processes.callback(http.shutdown)
        start(xray, "run", "-c", "loopback.json", port=control)
        start(sys.executable, AGENT, "serve", port=api)
        added = client.post("/api/admin/servers", headers=admin, json={"name":"Test", "kind":"node", "url":line})
        assert added.status_code == 200, added.text
        headers = tg(83027)
        plan = next(p for p in client.get("/api/app/config").json()["plans"] if not p["is_trial"])
        def buy():
            result = client.post("/api/app/order", headers=headers, json={"plan_id": plan["id"]})
            assert result.json().get("status") == "success", result.text
            return client.get("/api/app/me", headers=headers).json()

        first = buy()
        def subscription():
            url = urlsplit(first["sub_url"]).path
            response = client.get(url, headers={"X-HWID": "wire-test", "User-Agent": "Happ/3"})
            response.raise_for_status()
            return base64.b64decode(response.text).decode().splitlines()

        links = subscription()
        link = next(link for link in links if parse_qs(urlsplit(link).query)["type"] == ["tcp"])
        query = parse_qs(urlsplit(link).query)
        client_config = _xray_client(link, socks)
        client_config["outbounds"][0]["streamSettings"]["realitySettings"] = {
            "serverName": query["sni"][0], "fingerprint": query["fp"][0],
            "publicKey": query["pbk"][0], "shortId": query["sid"][0]}
        (tmp_path / "client.json").write_text(json.dumps(client_config))
        start(xray, "run", "-c", "client.json", port=socks)
        probe = ["curl", "--silent", "--fail", "--insecure", "--http1.1", "--noproxy", "",
                 "--socks5", f"127.0.0.1:{socks}", "--max-time", "5", f"https://127.0.0.1:{origin}/"]
        assert run(*probe) == "VPN Seller test origin"
        renewed = buy()
        assert renewed["expires_at"] == first["expires_at"] + plan["days"] * 86400
        assert subscription() == links
        blocked = client.post("/api/admin/users/83027/action", headers=admin, json={"action": "block"})
        assert blocked.status_code == 200, blocked.text
        with pytest.raises(subprocess.CalledProcessError):
            run(*probe)
