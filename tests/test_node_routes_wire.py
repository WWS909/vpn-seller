"""Exercise two exit nodes and two transports on one node with real Xray on loopback."""
import importlib.util
import json
import os
import socket
import ssl
import subprocess
import time
import uuid
from contextlib import ExitStack
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer
from threading import Event, Thread

import pytest

from test_node import AGENT


LOCAL = "127.0.0.1"
FIRST, SECOND = "127.0.0.2", "127.0.0.3"


@pytest.mark.skipif(not os.getenv("XRAY_TEST_BIN"), reason="set XRAY_TEST_BIN to exercise real Xray routes")
@pytest.mark.parametrize("one_exit", [False, True], ids=["two-nodes", "xhttp-and-tcp"])
def test_observatory_switches_encrypted_exits_and_fails_closed(tmp_path, monkeypatch, one_exit):
    xray = str(Path(os.environ["XRAY_TEST_BIN"]).resolve())
    monkeypatch.setenv("BN_XRAY_BIN", xray)
    monkeypatch.setenv("BN_XRAY_ASSETS", str(tmp_path))
    spec = importlib.util.spec_from_file_location("route_agent", AGENT)
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)

    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-days", "1", "-subj", "/CN=localhost", "-keyout", "key.pem", "-out", "cert.pem"],
                   check=True, capture_output=True, timeout=10, cwd=tmp_path)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
    tls.set_ecdh_curve("X25519")
    tls.set_alpn_protocols(["h2", "http/1.1"])

    class Target(BaseRequestHandler):
        def handle(self):
            self.request.settimeout(4)
            try:
                tls.wrap_socket(self.request, server_side=True).close()
            except OSError:
                pass  # REALITY only needs the beginning of the TLS handshake.

    probes = {ip: Event() for ip in (FIRST, SECOND)}
    leak = Event()

    class Origin(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            ip = self.client_address[0]
            if ip not in probes:
                leak.set()
            if self.path == "/health":
                if ip == SECOND:
                    time.sleep(.2)  # make leastPing prefer the first path when both work
                if ip in probes:
                    probes[ip].set()
                self.send_response(204)
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(len(ip)))
                self.end_headers()
                self.wfile.write(ip.encode())

        do_HEAD = do_GET

    with ExitStack() as stack:
        target = stack.enter_context(ThreadingTCPServer((LOCAL, 0), Target))
        origin = stack.enter_context(ThreadingHTTPServer((LOCAL, 0), Origin))
        for server in (target, origin):
            Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
        with ExitStack() as ports:
            listeners = [ports.enter_context(socket.socket()) for _ in range(5)]
            for sock in listeners:
                sock.bind((LOCAL, 0))
            first, second, socks, api, exit_api = [sock.getsockname()[1] for sock in listeners]
        agent.API_ADDR = f"{LOCAL}:{exit_api}"

        def stop(proc):
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)

        def start(cfg, port, source):
            # Only the exits may open direct connections, and only to this origin.
            cfg.pop("dns", None)
            if source != LOCAL:
                direct = next(o for o in cfg["outbounds"] if o["tag"] == "direct")
                direct["sendThrough"] = source
                direct["settings"]["finalRules"] = [
                    {"action": "allow", "network": "tcp", "ip": [LOCAL + "/32"], "port": origin.server_port},
                    {"action": "block"},
                ]
                if one_exit:
                    # The origin can distinguish the transports by source address,
                    # even when both share one process and service credential.
                    cfg["outbounds"].append(dict(deepcopy(direct), tag="via-xhttp", sendThrough=SECOND))
                    cfg["routing"]["rules"].append({"type": "field", "inboundTag": [agent.TAG_XHTTP],
                                                    "outboundTag": "via-xhttp"})
            path = tmp_path / f"{port}.json"
            path.write_text(json.dumps(cfg))
            log = stack.enter_context(path.with_suffix(".log").open("w+"))
            proc = subprocess.Popen([xray, "run", "-c", path], cwd=tmp_path, stdout=log, stderr=log)
            stack.callback(stop, proc)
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

        def exit_node(port, source):
            state = agent.new_state(LOCAL, "localhost")
            state["options"]["block_private"] = False  # the test origin is on loopback
            state["inbounds"]["tcp"]["port"] = port
            state["inbounds"]["xhttp"].update(enabled=one_exit, port=second)
            reality = state["reality"]
            reality["target"] = f"{LOCAL}:{target.server_address[1]}"
            uid = str(uuid.uuid4())
            config = agent.build_config(state, {(tag, "test"): uid for tag in agent.enabled_tags(state)})
            for inbound in config["inbounds"]:
                inbound["listen"] = LOCAL
            if not one_exit:
                config["inbounds"] = [i for i in config["inbounds"] if i["tag"] != "api"]
            route = {
                "uuid": uid, "address": LOCAL, "port": port, "network": "tcp", "sni": reality["sni"],
                "public": reality["public"], "short_id": reality["short_ids"][1],
            }
            return start(config, port, source), route, state["inbounds"]["xhttp"]["path"]

        primary, route, path = exit_node(first, FIRST)
        if one_exit:
            backup = primary
            spare = dict(route, network="xhttp", port=second, path=path, mode="auto")
            # The panel lists XHTTP first. Here TCP is faster, so the active
            # route must be selected by measured response time, not list order.
            route, spare = spare, route
        else:
            backup, spare, _ = exit_node(second, SECOND)
        agent.API_ADDR = f"{LOCAL}:{api}"
        state = agent.new_state(LOCAL, "localhost")
        state["options"].update(block_private=False, ru_direct=False)
        url = f"http://{LOCAL}:{origin.server_port}"
        state["chain"] = dict(route, backup=spare, probe_url=url + "/health")
        cfg = agent.build_config(state)
        assert cfg["observatory"]["probeUrl"] == url + "/health"
        assert cfg["routing"]["balancers"][0]["strategy"]["type"] == "leastPing"
        assert not any(o["protocol"] == "freedom" for o in cfg["outbounds"])
        cfg["observatory"]["probeInterval"] = "1s"
        cfg["inbounds"] = [i for i in cfg["inbounds"] if i["tag"] == "api"]
        cfg["inbounds"].append({"tag": "test", "listen": LOCAL, "port": socks, "protocol": "socks",
                                "settings": {"auth": "noauth"}})
        bridge = start(cfg, socks, LOCAL)

        def request():
            assert bridge.poll() is None
            return subprocess.run(["curl", "-q", "--silent", "--fail", "--noproxy", "",
                                   "--socks5", f"{LOCAL}:{socks}", "--max-time", "2", url + "/data"],
                                  timeout=4, capture_output=True, text=True)

        def expect_exit(ip):
            end = time.monotonic() + 15
            while time.monotonic() < end:
                response = request()
                if response.returncode == 0 and response.stdout == ip:
                    return
                time.sleep(.2)
            pytest.fail(f"Expected exit {ip}, got {response.stdout!r} (curl {response.returncode})")

        for ip, seen in probes.items():
            assert seen.wait(10), f"missing Observatory probe via {ip}"
        expect_exit(FIRST)
        assert agent.selected_route() == ("backup" if one_exit else "primary")
        if one_exit:
            agent.xray("api", "rmi", f"--server={LOCAL}:{exit_api}", agent.TAG_TCP)
        else:
            stop(primary)
        expect_exit(SECOND)
        assert agent.selected_route() == ("primary" if one_exit else "backup")
        stop(backup)
        # Check both immediately and after another observation cycle.
        assert request().returncode != 0
        time.sleep(3)
        assert request().returncode != 0
        assert bridge.poll() is None and not leak.is_set()
