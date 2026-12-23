"""VLESS over WebSocket at a TLS terminator, using the real node HTTPS API."""
import re
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest

from test_node import Agent, _panel, _server, _spec


HOST = "vpn.example.org"
PATH = "/Ab_1-234"
WS = "vless-ws"
LIVE = {"ws_mode": "live", "ws_host": HOST, "ws_path": PATH, "tcp_port": 2443}


@pytest.fixture
def agent(tmp_path):
    a = Agent(tmp_path / "node")
    try:
        yield a
    finally:
        a.stop()


def _listener(agent):
    return next(ib for ib in agent.config()["inbounds"] if ib["tag"] == WS)


def test_ws_preview_stays_local_and_keeps_its_generated_path(agent):
    from app.providers import PanelError

    p = _panel(agent)
    spec = _spec("tg205")
    p.ensure(spec)
    assert p.info()["ws"]["mode"] == "off"
    assert WS not in agent.xray()["users"]
    before = p.links(spec)

    info = p.settings({"ws_mode": "test", "ws_host": HOST, "ws_path": "", "tcp_port": 2443})
    ws = info["ws"]
    assert ws["mode"] == "test" and ws["host"] == HOST and ws["local_port"] == 10086
    assert re.fullmatch(r"/[A-Za-z0-9_-]{8,64}", ws["path"])
    assert WS not in {i["id"] for i in info["inbounds"]}
    assert _panel(agent, inbound_ids=WS).links(spec) == []
    assert len(p.links(spec)) == len(before) == 2
    listener = _listener(agent)
    assert (listener["listen"], listener["port"]) == ("127.0.0.1", 10086)
    assert listener["streamSettings"]["network"] == "ws"
    local_ws = listener["streamSettings"]["wsSettings"]
    assert local_ws["path"] == ws["path"] and local_ws["host"] == HOST
    assert not listener["settings"]["clients"]
    assert all(agent.xray()["users"][tag][spec.email] == spec.uuid for tag in ("vless-tcp", "vless-xhttp"))

    agent.stop()
    agent.start()
    assert p.info(fresh=True)["ws"] == ws
    agent.poke(reject_config=True)
    with pytest.raises(PanelError):
        p.settings({"ws_mode": "live"})
    assert p.info(fresh=True)["ws"] == ws
    assert not agent.xray()["users"][WS]
    assert p.settings({"ws_mode": "live", "ws_path": ""})["ws"]["path"] == ws["path"]


def test_invalid_ws_options_do_not_change_a_working_node(agent):
    from app.providers import PanelError

    p = _panel(agent)
    with pytest.raises(PanelError):
        p.settings({"ws_mode": "test", "ws_host": HOST})  # TCP already occupies 443
    saved = p.settings(LIVE)["ws"]
    before = agent.conf.read_bytes()
    for bad in ({"tcp_port": 443}, {"xhttp_port": 10086}, {"ws_mode": "on"},
                {"ws_host": ""}, {"ws_host": "127.0.0.1"},
                {"ws_host": "::1"}, {"ws_host": "пример.рф"}, {"ws_host": "vpn..example.org"},
                {"ws_host": "vpn.example.org:443"}, {"ws_host": "https://vpn.example.org"},
                {"ws_path": "/1234567"}, {"ws_path": "/" + "a" * 65},
                {"ws_path": "/invalid/path"}, {"ws_path": "/12345678?x=1"}):
        with pytest.raises(PanelError):
            p.settings(bad)
    assert p.info(fresh=True)["ws"] == saved and agent.conf.read_bytes() == before


def test_preview_keys_are_bounded_and_isolated_from_reality(agent):
    from app.providers import PanelError

    p = _panel(agent)
    p.settings({**LIVE, "ws_mode": "test"})
    now = int(time.time() * 1000)
    for expiry, limit in ((0, 1000), (now - 1000, 1000), (now + 16 * 60_000, 1000),
                          (now + 60_000, 0), (now + 60_000, 100 * 1024**2 + 1)):
        with pytest.raises(PanelError):
            p.ensure(_spec("ws-test-invalid", expiry_ms=expiry, total_bytes=limit))
    pilot = _spec("ws-test-abc12345", expiry_ms=now + 14 * 60_000, total_bytes=1024)
    p.ensure(pilot)
    users = agent.xray()["users"]
    assert set(users[WS]) == {pilot.email}
    assert not users["vless-tcp"] and not users["vless-xhttp"]
    agent.poke(stats={pilot.email: {"uplink": 24, "downlink": 1000}})
    p._call("POST", "/api/poll", {})
    assert not agent.xray()["users"][WS]
    assert p.usage(pilot) == 1024
    p.ensure(pilot)
    assert p.usage(pilot) == 0 and pilot.email in agent.xray()["users"][WS]
    p.settings({"ws_mode": "live"})
    assert p._call("GET", "/api/client?email=" + pilot.email, ok404=True) is None
    assert all(pilot.email not in entries for entries in agent.xray()["users"].values())


def test_provider_issues_and_revokes_a_single_private_preview_key(agent):
    from app.providers import PanelError

    p = _panel(agent, 8301)
    with pytest.raises(PanelError):
        p.ws_test("issue")
    p.settings({**LIVE, "ws_mode": "test"})
    ticket = p.ws_test("issue")
    key = urlsplit(ticket["link"])
    assert key.hostname == HOST and key.port == 443
    assert parse_qs(key.query)["path"] == [PATH]
    assert agent.xray()["users"][WS] == {"ws-test-8301": key.username}
    agent.poke(stats={"ws-test-8301": {"downlink": 80}}, online=["ws-test-8301"])
    p._call("POST", "/api/poll", {})
    assert p.ws_test("status") == {"active": True, "used": 80, "expiry_ms": ticket["expiry_ms"]}
    assert p.traffic_by_email() == {} and p.traffic_snapshot() == ({}, set())
    assert p.info(fresh=True)["clients"] == p.online() == 0
    new = urlsplit(p.ws_test("issue")["link"])
    assert new.username != key.username
    assert agent.xray()["users"][WS] == {"ws-test-8301": new.username}
    p.ws_test("revoke")
    assert not p.ws_test("status")["active"] and not agent.xray()["users"][WS]


def test_live_ws_link_matches_local_credential_and_public_tls_endpoint(agent):
    from app.providers.node import ws_uuid

    p = _panel(agent)
    only = _panel(agent, inbound_ids=WS)
    spec = _spec("tg207")
    p.ensure(spec)
    info = p.settings(LIVE)
    row = next(i for i in info["inbounds"] if i["id"] == WS)
    assert row["enable"] and row["protocol"] == "vless"
    assert (row["network"], row["security"], row["port"]) == ("ws", "tls", 443)
    assert row["host"] == row["sni"] == HOST and row["path"] == PATH and not row.get("flow")
    listener = _listener(agent)
    assert (listener["listen"], listener["port"]) == ("127.0.0.1", 10086)
    client, = listener["settings"]["clients"]
    assert client["email"] == spec.email and "flow" not in client
    link, = only.links(spec)
    public = urlsplit(link)
    assert (public.scheme, public.hostname, public.port) == ("vless", HOST, 443)
    assert str(uuid.UUID(public.username)) == client["id"] != spec.uuid
    assert public.username == ws_uuid(spec.uuid, HOST, PATH)
    assert public.username == agent.xray()["users"][WS][spec.email]
    params = parse_qs(public.query, keep_blank_values=True)
    assert params["type"] == ["ws"] and params["security"] == ["tls"]
    assert params["sni"] == params["host"] == [HOST] and params["path"] == [PATH]
    assert not {"pbk", "sid", "spx", "flow", "allowInsecure"} & params.keys()
    assert len(p.links(spec)) == 3 and link in p.links(spec)
    assert agent.xray()["users"]["vless-tcp"][spec.email] == spec.uuid

    p.settings({"ws_path": "/new_1234"})
    rotated = urlsplit(only.links(spec)[0])
    assert rotated.username == agent.xray()["users"][WS][spec.email] != public.username
    assert parse_qs(rotated.query)["path"] == ["/new_1234"]
    spec.uuid = str(uuid.uuid4())
    only.ensure(spec)
    users = agent.xray()["users"]
    assert not users["vless-tcp"] and not users["vless-xhttp"]
    assert users[WS][spec.email] == urlsplit(only.links(spec)[0]).username != rotated.username
    only.disable(spec)
    assert not agent.xray()["users"][WS]
    p.settings({"ws_mode": "off"})
    assert only.links(spec) == [] and WS not in agent.xray()["users"]


def test_chain_never_selects_ws_and_keeps_its_reality_exit(agent, tmp_path):
    from app.providers import PanelError
    from app.providers.node import link_chain, unlink_chain

    bridge_agent = Agent(tmp_path / "bridge")
    try:
        bridge, exit_server = _server(bridge_agent, 8201), _server(agent, 8202)
        p = _panel(agent, 8202)
        p.settings(LIVE)
        link_chain(bridge, exit_server, backup=exit_server, shop_url="https://shop.example.org")
        users = agent.xray()["users"]
        assert users["vless-tcp"]["chain-8201"] == users["vless-xhttp"]["chain-8201"]
        assert not users[WS]
        ws_only = {"xhttp_enabled": False, "tcp_enabled": False}
        with pytest.raises(PanelError):
            p.settings(ws_only)
        unlink_chain(bridge, [exit_server])
        p.settings(ws_only)
        spec = _spec("tg208")
        p.ensure(spec)
        assert set(agent.xray()["users"]) == {WS}
        link, = p.links(spec)
        assert urlsplit(link).hostname == HOST
        with pytest.raises(PanelError):
            link_chain(bridge, exit_server)
        assert set(agent.xray()["users"][WS]) == {spec.email}
    finally:
        bridge_agent.stop()
