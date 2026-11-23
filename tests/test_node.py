"""
VPN Seller Node: the shop's own VPN server.

The real agent (scripts/vpn-seller-node.py) runs here as a process, over real
HTTPS with its own certificate; only the xray binary is replaced by
tests/fake_xray.py, which answers the same command lines and keeps the
"running" Xray in a JSON file the tests can read and poke.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from conftest import tg

ROOT = Path(__file__).resolve().parent.parent
AGENT = ROOT / "scripts" / "vpn-seller-node.py"
FAKE = ROOT / "tests" / "fake_xray.py"


def _agent_version() -> str:
    import re
    return re.search(r'^VERSION = "([^"]+)"', AGENT.read_text(), re.M).group(1)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Agent:
    def __init__(self, folder: Path):
        self.dir = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.port = _free_port()
        # its own copy: the agent can replace itself (the update test)
        self.agent = folder / "agent.py"
        self.agent.write_text(AGENT.read_text())
        self.fake_state = folder / "xray-state.json"
        self.conf = folder / "xray" / "config.json"
        wrapper = folder / "xray-bin"
        wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} \"$@\"\n")
        wrapper.chmod(0o755)
        self.env = {**os.environ,
                    "BN_STATE_DIR": str(folder / "state"), "BN_XRAY_BIN": str(wrapper),
                    "BN_XRAY_CONF": str(self.conf), "BN_XRAY_ASSETS": str(folder / "assets"),
                    "BN_RESTART_CMD": f"{wrapper} restart", "BN_POLL": "3600",
                    "BN_API_ADDR": "127.0.0.1:10085", "FAKE_XRAY_STATE": str(self.fake_state)}
        (folder / "state").mkdir(mode=0o700, exist_ok=True)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                        "ec_paramgen_curve:prime256v1", "-nodes", "-days", "30", "-subj", "/CN=vpn-seller-node",
                        "-keyout", str(folder / "state" / "key.pem"), "-out", str(folder / "state" / "cert.pem")],
                       check=True, capture_output=True)
        self.run("init", "--host", "127.0.0.1", "--listen", f"127.0.0.1:{self.port}")
        self.start()
        self.line = self.run("connect").strip()

    def start(self):
        """What systemd does: (re)start the agent and wait for its port."""
        self.proc = subprocess.Popen([sys.executable, str(self.agent), "serve"], env=self.env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.05)

    def run(self, *args) -> str:
        r = subprocess.run([sys.executable, str(self.agent), *args], env=self.env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout

    def xray(self) -> dict:
        return json.loads(self.fake_state.read_text())

    def poke(self, **kw) -> None:
        s = self.xray()
        s.update(kw)
        self.fake_state.write_text(json.dumps(s))

    def config(self) -> dict:
        return json.loads(self.conf.read_text())

    def stop(self):
        self.proc.terminate()
        self.proc.wait(5)


@pytest.fixture(scope="module")
def agents(tmp_path_factory):
    base = tmp_path_factory.mktemp("nodes")
    a, b = Agent(base / "a"), Agent(base / "b")
    yield a, b
    a.stop()
    b.stop()


def _server(agent: Agent, sid: int = 7001, **kw):
    from app.providers.node import parse_connect
    url, token = parse_connect(agent.line)
    return SimpleNamespace(**{"id": sid, "name": "Latvia", "country": "LV", "url": url, "username": "",
                              "password": "", "api_token": token, "inbound_ids": "", "sub_url": "",
                              "verify_tls": True, "api_version": "", "kind": "node", **kw})


def _panel(agent, sid=7001, **kw):
    from app.providers import panel_for
    return panel_for(_server(agent, sid, **kw))


def _spec(email, **kw):
    from app.providers import ClientSpec
    return ClientSpec(**{"email": email, "uuid": str(uuid.uuid4()), "sub_id": "s", "tg_id": 1,
                         "expiry_ms": 0, "total_bytes": 0, "limit_ip": 0, "enable": True, **kw})


# ---------------------------------------------------------------------------
def test_connection_line_is_parsed_and_checked():
    from app.providers import PanelError, normalize_url
    from app.providers.node import parse_connect
    fp = "ab" * 32
    url, token = parse_connect(f"vsnode://tok123@1.2.3.4:23456#{fp}")
    assert url == f"https://1.2.3.4:23456/#{fp}" and token == "tok123"
    assert parse_connect(url) == (url, None)              # an edit keeps the stored token
    assert normalize_url(f"vsnode://t@[2001:db8::1]:9000#{fp}", "node") == f"https://[2001:db8::1]:9000/#{fp}"
    for bad in ("vsnode://1.2.3.4:23456#" + fp, "vsnode://t@1.2.3.4#" + fp, "vsnode://t@1.2.3.4:1#zz", ""):
        with pytest.raises(PanelError):
            parse_connect(bad)


def test_install_gives_a_working_reality_server(agents):
    a, _ = agents
    cfg = a.config()
    tags = {i["tag"]: i for i in cfg["inbounds"]}
    assert set(tags) == {"api", "vless-tcp", "vless-xhttp"}
    tcp, xh = tags["vless-tcp"], tags["vless-xhttp"]
    assert tcp["port"] == 443 and xh["port"] == 8443
    assert tcp["streamSettings"]["network"] == "raw" and xh["streamSettings"]["network"] == "xhttp"
    rs = tcp["streamSettings"]["realitySettings"]
    assert rs["target"] == "dl.google.com:443" and rs["serverNames"] == ["dl.google.com"]
    assert len(rs["privateKey"]) == 43 and "" in rs["shortIds"]
    assert cfg["outbounds"][0]["tag"] == "direct"          # a plain exit server
    assert {"HandlerService", "StatsService"} <= set(cfg["api"]["services"])
    assert cfg["policy"]["levels"]["0"]["statsUserUplink"] is True
    # no geo files here: no geoip rules that would stop Xray from starting
    assert "geoip" not in json.dumps(cfg["routing"])
    assert a.xray()["running"] and a.xray()["restarts"] == 1
    st = json.loads((a.dir / "state" / "state.json").read_text())
    assert oct((a.dir / "state" / "state.json").stat().st_mode & 0o777) == "0o600"
    assert st["token"] not in a.conf.read_text()


def test_shop_talks_to_node_with_pinned_certificate(agents):
    a, b = agents
    from app.providers import PanelError
    p = _panel(a)
    res = p.test()
    assert res["version"] == "n" + _agent_version() and {i["id"] for i in res["inbounds"]} == {"vless-tcp", "vless-xhttp"}
    # the certificate of another node under this address → refused
    from app.providers.node import parse_connect
    burl, _t = parse_connect(b.line)
    fp_b = urlsplit(burl).fragment
    with pytest.raises(PanelError, match="certificate"):
        _panel(a, 7002, url=_server(a).url.split("#")[0] + "#" + fp_b).test()
    with pytest.raises(PanelError, match="token"):
        _panel(a, 7003, api_token="wrong").test()


def test_customer_added_live_counted_limited_and_removed(agents):
    a, _ = agents
    p = _panel(a)
    restarts = a.xray()["restarts"]
    spec = _spec("tg555", total_bytes=1000)
    p.ensure(spec)
    x = a.xray()
    assert x["users"]["vless-tcp"]["tg555"] == spec.uuid and x["users"]["vless-xhttp"]["tg555"] == spec.uuid
    assert x["restarts"] == restarts                    # nobody else was cut off
    tcp_users = {c["email"]: c for c in next(i for i in a.config()["inbounds"]
                                               if i["tag"] == "vless-tcp")["settings"]["clients"]}
    assert tcp_users["tg555"]["flow"] == "xtls-rprx-vision"

    # traffic: counted, kept across Xray's own zeroing
    a.poke(stats={"tg555": {"uplink": 300, "downlink": 200}})
    p._call("POST", "/api/poll", {})
    assert p.traffic_by_email()["tg555"] == 500 and p.usage(spec) == 500
    a.poke(stats={"tg555": {"downlink": 600}})          # over the 1000-byte limit
    p._call("POST", "/api/poll", {})
    assert p.usage(spec) == 1100
    x = a.xray()
    assert "tg555" not in x["users"]["vless-tcp"] and "tg555" not in x["users"]["vless-xhttp"]
    # a new period: counter to zero, the customer is back
    p.reset_traffic(spec)
    assert p.usage(spec) == 0 and "tg555" in a.xray()["users"]["vless-tcp"]

    # expired → out; renewed → in
    spec.expiry_ms = int((time.time() - 60) * 1000)
    p.ensure(spec)
    assert "tg555" not in a.xray()["users"]["vless-tcp"]
    spec.expiry_ms = int((time.time() + 86400) * 1000)
    p.ensure(spec)
    assert "tg555" in a.xray()["users"]["vless-tcp"]

    # reissued key: the old uuid stops working at once
    old = spec.uuid
    spec.uuid = str(uuid.uuid4())
    p.ensure(spec)
    assert a.xray()["users"]["vless-tcp"]["tg555"] == spec.uuid != old

    p.disable(spec)
    assert "tg555" not in a.xray()["users"]["vless-xhttp"]
    p.delete(spec)
    assert "tg555" not in p.traffic_by_email()


def test_only_picked_inbounds_and_links(agents):
    a, _ = agents
    p = _panel(a, inbound_ids="vless-xhttp")
    spec = _spec("tg556")
    p.ensure(spec)
    x = a.xray()
    assert "tg556" in x["users"]["vless-xhttp"] and "tg556" not in x["users"]["vless-tcp"]
    links = p.links(spec)
    assert len(links) == 1
    u = urlsplit(links[0])
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert u.scheme == "vless" and u.username == spec.uuid and u.hostname == "127.0.0.1" and u.port == 8443
    assert q["type"] == "xhttp" and q["security"] == "reality" and q["sni"] == "dl.google.com"
    assert len(q["pbk"]) == 43 and q["path"].startswith("/") and "flow" not in q
    assert unquote(u.fragment) == "🇱🇻 Latvia · XHTTP"
    both = _panel(a).links(spec)
    assert [parse_qs(urlsplit(x).query)["type"][0] for x in both] == ["xhttp", "tcp"]
    assert parse_qs(urlsplit(both[1]).query)["flow"][0] == "xtls-rprx-vision"
    p.delete(spec)


def test_live_api_failure_falls_back_to_restart(agents):
    a, _ = agents
    p = _panel(a)
    before = a.xray()["restarts"]
    a.poke(fail_api=True)
    spec = _spec("tg557")
    p.ensure(spec)
    a.poke(fail_api=False)
    x = a.xray()
    assert x["restarts"] == before + 1 and x["users"]["vless-tcp"]["tg557"] == spec.uuid
    p.delete(spec)


def test_settings_change_sni_ports_and_keys(agents):
    a, _ = agents
    from app.providers import PanelError
    p = _panel(a)
    old_pbk = p.info(fresh=True)["inbounds"][0]["pbk"]
    info = p.settings({"sni": "www.microsoft.com", "xhttp_port": 2083, "new_keys": True})
    xh = next(i for i in info["inbounds"] if i["id"] == "vless-xhttp")
    assert xh["sni"] == "www.microsoft.com" and xh["port"] == 2083 and xh["pbk"] != old_pbk
    rs = next(i for i in a.config()["inbounds"] if i["tag"] == "vless-tcp")["streamSettings"]["realitySettings"]
    assert rs["target"] == "www.microsoft.com:443"
    with pytest.raises(PanelError, match="different ports"):
        p.settings({"tcp_port": 2083})
    with pytest.raises(PanelError, match="at least one"):
        p.settings({"tcp_enabled": False, "xhttp_enabled": False})
    with pytest.raises(PanelError, match="SNI"):
        p.settings({"sni": "bad sni; rm -rf /"})
    # a refused change leaves everything as it was
    assert next(i for i in p.info(fresh=True)["inbounds"] if i["id"] == "vless-tcp")["port"] == 443


def test_cdn_way_in_keys_and_settings(agents):
    """The way in through a Russian CDN: plain-HTTP XHTTP on the node, a
    TLS key to the CDN's name for the customer, framing per provider."""
    a, b = agents
    from app.providers import PanelError
    from app.providers.node import link_chain, unlink_chain
    p = _panel(a)
    cdn = next(i for i in p.info(fresh=True)["inbounds"] if i["id"] == "vless-cdn")
    assert cdn["enable"] is False and cdn["provider"] == "timeweb"
    assert not any(i["tag"] == "vless-cdn" for i in a.config()["inbounds"])
    with pytest.raises(PanelError, match="CDN domain first"):
        p.settings({"cdn_enabled": True})
    with pytest.raises(PanelError, match="bad CDN domain"):
        p.settings({"cdn_enabled": True, "cdn_host": "bad host;"})
    port = _free_port()
    info = p.settings({"cdn_enabled": True, "cdn_host": "https://Abc123.cdn.twcstorage.ru/", "cdn_port": port})
    cdn = next(i for i in info["inbounds"] if i["id"] == "vless-cdn")
    assert cdn["enable"] and cdn["address"] == "abc123.cdn.twcstorage.ru" and cdn["origin"]["port"] == port
    # Timeweb: the client asks for a file-like URL under the server path
    assert cdn["origin"]["path"].endswith("/api/v2/sync/stream")
    assert cdn["path"] == cdn["origin"]["path"] + "/index.json"
    ib = next(i for i in a.config()["inbounds"] if i["tag"] == "vless-cdn")
    assert ib["port"] == port and ib["listen"] == "0.0.0.0" and ib["streamSettings"]["security"] == "none"
    xs = ib["streamSettings"]["xhttpSettings"]
    assert xs["path"] == cdn["origin"]["path"] and xs["sessionIDPlacement"] == "query"

    spec = _spec("tg558")
    p.ensure(spec)
    assert a.xray()["users"]["vless-cdn"]["tg558"] == spec.uuid
    links = p.links(spec)
    assert len(links) == 3
    u = urlsplit(links[2])
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert u.hostname == "abc123.cdn.twcstorage.ru" and u.port == 443 and u.username == spec.uuid
    assert q["type"] == "xhttp" and q["security"] == "tls" and q["alpn"] == "h2"
    assert q["sni"] == q["host"] == "abc123.cdn.twcstorage.ru" and "pbk" not in q
    assert q["path"] == cdn["path"] and q["mode"] == "packet-up"
    extra = json.loads(q["extra"])
    assert extra == cdn["extra"] and extra["uplinkHTTPMethod"] == "GET"
    assert unquote(u.fragment) == "🇱🇻 Latvia · CDN"

    # a CDN node picked by hand: the app connects to its IP, TLS name and Host stay the CDN's
    with pytest.raises(PanelError, match="bad CDN address"):
        p.settings({"cdn_connect": "1.2.3.4; rm"})
    cdn = next(i for i in p.settings({"cdn_connect": "188.72.103.9"})["inbounds"] if i["id"] == "vless-cdn")
    assert cdn["address"] == "188.72.103.9" and cdn["host"] == cdn["sni"] == "abc123.cdn.twcstorage.ru"
    u = urlsplit(p.links(spec)[2])
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert u.hostname == "188.72.103.9" and q["sni"] == q["host"] == "abc123.cdn.twcstorage.ru"
    cdn = next(i for i in p.settings({"cdn_connect": ""})["inbounds"] if i["id"] == "vless-cdn")
    assert cdn["address"] == "abc123.cdn.twcstorage.ru"

    with pytest.raises(PanelError, match="different ports"):
        p.settings({"cdn_port": 443})
    # another CDN, another framing; the server takes both upload styles
    info = p.settings({"cdn_provider": "selectel"})
    cdn = next(i for i in info["inbounds"] if i["id"] == "vless-cdn")
    assert cdn["path"].endswith("/upload.m3u8") and cdn["extra"]["uplinkHTTPMethod"] == "POST"
    xs = next(i for i in a.config()["inbounds"] if i["tag"] == "vless-cdn")["streamSettings"]["xhttpSettings"]
    assert xs["mode"] == "auto" and "uplinkHTTPMethod" not in xs
    old_root = cdn["origin"]["path"].rsplit("/", 1)[0]
    cdn = next(i for i in p.settings({"cdn_new_path": True})["inbounds"] if i["id"] == "vless-cdn")
    assert not cdn["origin"]["path"].startswith(old_root)

    # a bridge reaches its exit over Reality, never over the exit's CDN way in
    link_chain(_server(b, 7201), _server(a, 7202))
    assert b.config()["outbounds"][0]["streamSettings"]["security"] == "reality"
    unlink_chain(_server(b, 7201), [_server(a, 7202)])

    p.delete(spec)
    p.settings({"cdn_enabled": False})
    assert not any(i["tag"] == "vless-cdn" for i in a.config()["inbounds"])


def test_cdn_check_walks_the_way_and_names_each_problem(agents, monkeypatch):
    a, _ = agents
    from app.providers import PanelError
    from app.providers import node as nodes
    p = _panel(a)
    p.settings({"cdn_enabled": True, "cdn_host": "abc.selcdn.net", "cdn_port": _free_port(),
                "cdn_provider": "selectel"})
    real = nodes.socket.getaddrinfo
    monkeypatch.setattr(nodes.socket, "getaddrinfo", lambda host, *x, **k: [
        (nodes.socket.AF_INET, nodes.socket.SOCK_STREAM, 6, "", ("92.223.1.1", 443))]
        if host == "abc.selcdn.net" else real(host, *x, **k))
    answers, seen = {}, []
    try:
        _cdn_check_cases(a, nodes, answers, seen, monkeypatch)
    finally:
        p.settings({"cdn_enabled": False})
    with pytest.raises(PanelError, match="turn the CDN way in on"):
        nodes.cdn_check(_server(a))


def _cdn_check_cases(a, nodes, answers, seen, monkeypatch):
    def fake(method, url, timeout, name=""):
        seen.append((method, url))
        return answers["origin"] if url.startswith("http://") else answers[method]
    monkeypatch.setattr(nodes, "_probe", fake)

    answers.update(origin=(400, {}, ""), GET=(400, {"x-cache": "MISS"}, ""), POST=(400, {}, ""))
    r = nodes.cdn_check(_server(a))
    assert r["ok"] and [s["step"] for s in r["steps"]] == ["origin", "dns", "cdn", "cache", "post"]
    assert seen[0][1].startswith("http://127.0.0.1:") and "/upload.m3u8?_=" in seen[0][1]
    assert seen[1][1].startswith("https://abc.selcdn.net/assets/")
    assert seen[1][1] != seen[2][1]                      # a fresh query each time: no cache hit by chance

    answers.update(GET=(502, {}, ""))
    r = nodes.cdn_check(_server(a))
    assert not r["ok"] and next(s for s in r["steps"] if s["step"] == "cdn")["code"] == 502
    answers.update(GET=(400, {"x-cache": "HIT from edge"}, ""))
    assert not next(s for s in nodes.cdn_check(_server(a))["steps"] if s["step"] == "cache")["ok"]
    answers.update(GET=(400, {}, ""), POST=(405, {}, ""))
    assert not next(s for s in nodes.cdn_check(_server(a))["steps"] if s["step"] == "post")["ok"]
    answers.update(origin=(None, {}, "ConnectTimeout"), POST=(400, {}, ""))
    assert not next(s for s in nodes.cdn_check(_server(a))["steps"] if s["step"] == "origin")["ok"]
    # The white list: a soft step, there only when the shop has the list,
    # never failing the check on its own.
    from app import whitelist
    monkeypatch.setattr(whitelist, "check_ip", lambda ip: {"ip": ip, "listed": ip == "92.223.1.1", "net": "92.223.1.0/24"})
    monkeypatch.setattr(whitelist, "check_domain", lambda d: {"domain": d, "listed": False, "near": []})
    answers.update(origin=(400, {}, ""))
    r = nodes.cdn_check(_server(a))
    wl = r["steps"][-1]
    assert r["ok"] and wl["step"] == "wl" and wl["soft"] and wl["ip_ok"] and not wl["sni_ok"] and not wl["ok"]
    assert wl["nets"] == ["92.223.1.0/24"] and wl["ips"] == ["92.223.1.1"]
    monkeypatch.setattr(whitelist, "check_ip", lambda ip: {"ip": ip, "listed": None, "net": None})
    assert "wl" not in [s["step"] for s in nodes.cdn_check(_server(a))["steps"]]

    # through a CDN node picked by hand: the request goes to its IP with the CDN name
    names = []
    monkeypatch.setattr(nodes, "_probe", lambda method, url, timeout, name="": names.append((url, name)) or
                        ((400, {}, "") if url.startswith("http://") else answers[method]))
    _panel(a).settings({"cdn_connect": "92.223.9.9"})
    try:
        r = nodes.cdn_check(_server(a))
    finally:
        _panel(a).settings({"cdn_connect": ""})
    assert r["ok"] and r["host"] == "abc.selcdn.net"
    assert next(s for s in r["steps"] if s["step"] == "dns")["ips"] == ["92.223.9.9"]
    assert names[1][0].startswith("https://92.223.9.9/assets/") and names[1][1] == "abc.selcdn.net"
    # the Yandex preset's random padding lives in X-Cache: not a cache verdict
    assert not nodes._cached({"x-cache": "?_rupl=2o13htZN7LzS4EML"}) and nodes._cached({"age": "12"})


def test_old_node_state_gets_the_cdn_part():
    import importlib.util
    spec = importlib.util.spec_from_file_location("bn_agent_upgrade", AGENT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    old = {"inbounds": {"tcp": {"enabled": True, "port": 443},
                        "xhttp": {"enabled": True, "port": 8443, "path": "/x", "mode": "auto"}}}
    st = mod.upgrade_state(old)
    assert st["inbounds"]["cdn"]["enabled"] is False and mod.CDN_ROOT_RE.match(st["inbounds"]["cdn"]["root"])
    assert mod.enabled_tags(st) == ["vless-tcp", "vless-xhttp"]


def test_chain_bridge_to_exit(agents):
    a, b = agents
    from app.providers import PanelError
    from app.providers.node import link_chain, unlink_chain
    bridge, exit_ = _server(a, 7101), _server(b, 7102)
    info = link_chain(bridge, exit_)
    assert info["role"] == "bridge" and info["chain"]["address"] == "127.0.0.1"
    cfg = a.config()
    chain = cfg["outbounds"][0]
    assert chain["tag"] == "chain" and chain["protocol"] == "vless"
    xinfo = _panel(b, 7102).info(fresh=True)
    xh = next(i for i in xinfo["inbounds"] if i["id"] == "vless-xhttp")
    assert chain["streamSettings"]["network"] == "xhttp"
    assert chain["streamSettings"]["realitySettings"]["publicKey"] == xh["pbk"]
    assert chain["streamSettings"]["xhttpSettings"]["path"] == xh["path"]
    user = chain["settings"]["vnext"][0]
    assert user["port"] == xh["port"]
    # the exit lets the bridge in with the key the bridge was given
    assert b.xray()["users"]["vless-xhttp"]["chain-7101"] == user["users"][0]["id"]
    # Russian sites go straight from the bridge
    assert any(r.get("outboundTag") == "direct" and "regexp:\\.ru$" in r.get("domain", [])
               for r in cfg["routing"]["rules"])
    # the service client is not a customer: not in the shop's traffic
    b.poke(stats={"chain-7101": {"uplink": 10_000}})
    _panel(b, 7102)._call("POST", "/api/poll", {})
    assert "chain-7101" not in _panel(b, 7102).traffic_by_email()
    # a bridge cannot be an exit for a third server
    with pytest.raises(PanelError, match="itself a bridge"):
        link_chain(exit_, bridge)
    info = unlink_chain(bridge, [exit_])
    assert info["role"] == "exit" and a.config()["outbounds"][0]["tag"] == "direct"
    assert "chain-7101" not in b.xray()["users"].get("vless-xhttp", {})


def test_agent_survives_restart_of_itself(agents, tmp_path):
    """The agent restarted (update, reboot): customers and counters are kept,
    Xray is not restarted for nothing."""
    a, _ = agents
    p = _panel(a)
    spec = _spec("tg558")
    p.ensure(spec)
    a.poke(stats={"tg558": {"uplink": 42}})
    p._call("POST", "/api/poll", {})
    restarts = a.xray()["restarts"]
    a.stop()
    a.start()
    assert p.usage(spec) == 42 and a.xray()["restarts"] == restarts
    # init again (the installer run twice) keeps keys and customers
    pbk = p.info(fresh=True)["inbounds"][0]["pbk"]
    a.run("init", "--host", "127.0.0.1")
    from app.providers import node
    node.drop(7001)
    assert p.info(fresh=True)["inbounds"][0]["pbk"] == pbk and p.usage(spec) == 42
    p.delete(spec)


# ---------------------------------------------------------------------------
#  Through the shop: add by the pasted line, sell, subscription, chain
# ---------------------------------------------------------------------------
def test_shop_adds_node_sells_and_builds_chain(client, admin, env, monkeypatch, agents):
    a, b = agents
    monkeypatch.setenv("PAYMENTS_TEST_MODE", "1")
    env.__init__()
    t = client.post("/api/admin/servers/test", headers=admin,
                    json={"name": "x", "kind": "node", "url": b.line}).json()
    assert t["ok"] and t["version"] == "n" + _agent_version(), t
    ids = {}
    for name, country, ag in (("Exit", "LV", b), ("Bridge", "RU", a)):
        r = client.post("/api/admin/servers", headers=admin, json={
            "name": name, "country": country, "kind": "node", "url": ag.line})
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["has_token"] and out["url"].startswith("https://127.0.0.1:")
        assert "@" not in out["url"]                       # the token is not shown in the list
        ids[name] = out["id"]
    # the same node twice is refused
    assert client.post("/api/admin/servers", headers=admin, json={
        "name": "dup", "kind": "node", "url": a.line}).status_code == 409
    # editing without pasting the line again keeps the token
    srv = next(s for s in client.get("/api/admin/servers", headers=admin).json() if s["id"] == ids["Exit"])
    r = client.put(f"/api/admin/servers/{ids['Exit']}", headers=admin, json={
        "name": "Exit", "country": "LV", "kind": "node", "url": srv["url"], "inbound_ids": ""})
    assert r.status_code == 200 and r.json()["has_token"]
    assert client.post(f"/api/admin/servers/{ids['Exit']}/check", headers=admin).json()["ok"]

    uid = 7_700_001
    plan = client.get("/api/app/config").json()["plans"][0]
    r = client.post("/api/app/order", json={"plan_id": plan["id"]}, headers=tg(uid))
    assert r.json()["status"] == "success", r.text
    from app.config import settings
    email = f"{settings.xui_email_prefix}{uid}"
    assert email in a.xray()["users"]["vless-tcp"] and email in b.xray()["users"]["vless-xhttp"]
    me = client.get("/api/app/me", headers=tg(uid)).json()
    body = client.get(me["sub_url"].replace("https://shop.example.com", ""),
                      headers={"User-Agent": "Happ/3", "X-HWID": "n1"}).text
    links = base64.b64decode(body).decode().splitlines()
    names = sorted(unquote(x.rsplit("#", 1)[1]) for x in links)
    assert names == ["🇱🇻 Exit · TCP", "🇱🇻 Exit · XHTTP", "🇷🇺 Bridge · TCP", "🇷🇺 Bridge · XHTTP"]

    # node settings and chain from the panel
    n = client.get(f"/api/admin/servers/{ids['Bridge']}/node", headers=admin).json()
    assert n["latest"] and n["outdated"] is False
    assert n["ok"] and n["info"]["role"] == "exit" and n["others"][0]["id"] == ids["Exit"]
    r = client.post(f"/api/admin/servers/{ids['Bridge']}/node/chain", headers=admin,
                    json={"exit_id": ids["Exit"]})
    assert r.status_code == 200 and r.json()["info"]["role"] == "bridge", r.text
    assert a.config()["outbounds"][0]["tag"] == "chain"
    r = client.post(f"/api/admin/servers/{ids['Bridge']}/node/settings", headers=admin,
                    json={"sni": "ya.ru", "token": "ignored"})
    assert r.status_code == 200 and r.json()["info"]["inbounds"][0]["sni"] == "ya.ru"
    body = client.get(me["sub_url"].replace("https://shop.example.com", ""),
                      headers={"User-Agent": "Happ/3", "X-HWID": "n1"}).text
    bridge_links = [x for x in base64.b64decode(body).decode().splitlines() if "Bridge" in unquote(x)]
    assert all("sni=ya.ru" in x for x in bridge_links)   # new keys at once, not after the cache
    # the same from the chat with the bot
    from app import botadmin
    from app.db import SessionLocal
    db = SessionLocal()
    try:
        text, rows = botadmin.screen_node(db, "ru", ids["Bridge"])
        assert "мост → Exit" in text and "Онлайн" in text
        flat = [cb for row in rows for _l, cb in row]
        assert f"a:nr:{ids['Bridge']}" in flat and f"a:nc:{ids['Bridge']}:0" in flat
        assert any(f"a:nd:{ids['Bridge']}" == cb for row in botadmin.screen_servers(db, "ru")[1] for _l, cb in row)
    finally:
        db.close()
    r = client.post(f"/api/admin/servers/{ids['Bridge']}/node/chain", headers=admin, json={"exit_id": None})
    assert r.json()["info"]["role"] == "exit"
    assert client.post(f"/api/admin/servers/{ids['Bridge']}/node/restart", headers=admin).json()["ok"]
    # put the agent back the way other tests expect it
    client.post(f"/api/admin/servers/{ids['Bridge']}/node/settings", headers=admin, json={"sni": "dl.google.com"})


def test_watchdog_restarts_a_silent_xray_and_reports_the_machine(agents):
    a, _ = agents
    p = _panel(a)
    info = p.info(fresh=True)
    m = info["system"]
    assert m["mem_total"] > 0 and m["disk_total"] > 0 and m["cpus"] >= 1 and "uptime" in m
    before = a.xray()["restarts"]
    a.poke(running=False)                       # Xray died
    for _ in range(3):
        p._call("POST", "/api/poll", {})
    x = a.xray()
    assert x["running"] and x["restarts"] == before + 1
    assert p.info(fresh=True)["watchdog_restarts"] == 1


def test_agent_updates_itself_from_the_shop(tmp_path):
    """The shop hands out a newer agent: the node checks its hash, replaces
    itself and comes back as the new version with everything kept."""
    import hashlib
    import threading
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    from app.providers import PanelError
    ag = Agent(tmp_path / "n")
    try:
        p = _panel(ag, 7301)
        spec = _spec("tg901")
        p.ensure(spec)
        web = tmp_path / "web" / "scripts"
        web.mkdir(parents=True)
        new = AGENT.read_text().replace('VERSION = "', 'VERSION = "9.', 1)
        (web / "vpn-seller-node.py").write_text(new)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(tmp_path / "web")))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{httpd.server_address[1]}/scripts/vpn-seller-node.py"
        with pytest.raises(PanelError, match="checksum"):
            p._call("POST", "/api/update", {"url": url, "sha256": "0" * 64})
        res = p._call("POST", "/api/update", {"url": url, "sha256": hashlib.sha256(new.encode()).hexdigest()})
        assert res["version"].startswith("9.")
        ag.proc.wait(5)                         # it exits; systemd starts the new one
        ag.start()
        from app.providers import node
        node.drop(7301)
        assert p.info(fresh=True)["agent"].startswith("9.")
        assert "tg901" in ag.xray()["users"]["vless-tcp"]
        httpd.shutdown()
    finally:
        ag.stop()


def test_shop_keeps_xray_for_servers_without_github(client, env, monkeypatch):
    """node.sh asks the shop for Xray when GitHub does not answer: the shop
    fetches the release once, checks it against its .dgst and hands it out;
    with GitHub gone later, the kept copy is still given."""
    import hashlib

    import httpx

    from app import nodefiles
    zip_body = b"PK-fake-xray-zip"
    dgst = f"MD5= x\nSHA2-256= {hashlib.sha256(zip_body).hexdigest()}\n".encode()
    calls = []

    def fake_get(url, limit):
        calls.append(url)
        if not fake_get.up:
            raise httpx.HTTPError("down")
        return dgst if url.endswith(".dgst") else zip_body
    fake_get.up = True
    monkeypatch.setattr(nodefiles, "_get", fake_get)
    r = client.get("/node-files/Xray-linux-64.zip")
    assert r.status_code == 200 and r.content == zip_body
    assert client.get("/node-files/Xray-linux-64.zip.dgst").content == dgst
    assert len(calls) == 2                        # fetched once, then kept
    fake_get.up = False
    import os
    old = time.time() - 8 * 86400
    os.utime(nodefiles.folder() / "Xray-linux-64.zip", (old, old))
    assert client.get("/node-files/Xray-linux-64.zip").content == zip_body   # stale but given
    assert client.get("/node-files/Xray-linux-arm64-v8a.zip").status_code == 503
    assert client.get("/node-files/evil.sh").status_code == 404
    assert client.get("/node-files/..%2Fsecret").status_code == 404
    # a release whose file does not match its checksum is not kept
    fake_get.up = True
    monkeypatch.setattr(nodefiles, "_get", lambda url, limit: dgst if url.endswith(".dgst") else b"tampered")
    assert client.get("/node-files/Xray-linux-arm64-v8a.zip").status_code == 503


def test_customer_networks_become_operators(client, admin, agents):
    """The node keeps customers' networks (/24) in memory only; the shop
    shows operators: the real test of a bridge under the white lists."""
    a, _ = agents
    p = _panel(a)
    a.poke(online_ips={"tg9": ["2.59.80.5", "176.59.0.9", "10.1.2.3", "127.0.0.1"],
                       "tg8": ["2.59.80.77"], "tg7": ["8.8.8.8", "2a00:1fa0:4:5::1"]})
    p._call("POST", "/api/poll", {})
    a.poke(online_ips={})
    info = p.info(fresh=True)
    nets = info["networks"]
    assert nets["hour"] == {"2.59.80.0/24": 2, "176.59.0.0/24": 1, "8.8.8.0/24": 1, "2a00:1fa0:4::/48": 1}
    assert nets["day"] == nets["hour"]
    text = json.dumps(info)
    assert "2.59.80.5" not in text and "10.1.2" not in text           # no full or private addresses
    assert "2.59.80" not in (a.dir / "state" / "state.json").read_text()   # and nothing on disk

    from app import operators
    r = operators.summary(nets)
    assert r["hour"] == {"mts": 2, "t2": 1, "other": 2} and r["credit"]["url"] == "https://db-ip.com"
    assert operators.summary(None) is None and operators.summary({"hour": {"x": "y"}})["hour"] == {}

    # in the shop: operators reach the Node window, the networks stay behind
    sid = client.post("/api/admin/servers", headers=admin, json={
        "name": "Bridge", "country": "RU", "kind": "node", "url": a.line}).json()["id"]
    d = client.get(f"/api/admin/servers/{sid}/node", headers=admin).json()
    assert d["ok"] and d["info"]["reach"]["day"]["mts"] == 2 and "networks" not in d["info"]
    assert "2.59.80" not in json.dumps(d)


@pytest.mark.parametrize("ip,op", [("2.59.80.5", "mts"), ("213.87.0.1", "mts"), ("83.149.0.1", "megafon"),
                                   ("176.59.0.1", "t2"), ("95.167.10.7", "rostelecom"), ("8.8.8.8", "other"),
                                   ("2a00::/48", "other"), ("junk", "other")])
def test_operator_table(ip, op):
    from app import operators
    assert operators.operator(ip) == op


def test_keys_can_point_to_a_domain(agents):
    """A bridge's keys may lead to a domain: a new white address for the
    server is then one DNS change, not new keys for everybody."""
    from app.providers import PanelError
    from urllib.parse import urlsplit
    a, _ = agents
    p = _panel(a)
    spec = _spec("tg4242")
    p.ensure(spec)
    try:
        with pytest.raises(PanelError, match="bad key address"):
            p.settings({"link_host": "bridge example.ru"})
        assert p.settings({"link_host": "Bridge.Example.RU."})["link_host"] == "bridge.example.ru"
        hosts = {urlsplit(x).hostname for x in p.links(spec) if "security=reality" in x}
        assert hosts == {"bridge.example.ru"}
    finally:
        assert p.settings({"link_host": ""})["link_host"] == ""
        p.delete(spec)
    assert {urlsplit(x).hostname for x in p.links(spec)} == {"127.0.0.1"}
