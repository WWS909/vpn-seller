"""Route changes via pinned HTTPS agents and the shop's real admin API."""
import base64
import json
import os
from contextlib import ExitStack
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from conftest import tg
from test_delivery_browser import mobile  # noqa: F401
from test_node import Agent, _panel, _server
from test_panel_browser import owner


@pytest.fixture
def network(client, admin, tmp_path):
    with ExitStack() as stack:
        nodes = []
        for name in ("Entry", "West", "North"):
            agent = Agent(tmp_path / name)
            stack.callback(agent.stop)
            response = client.post("/api/admin/servers", headers=admin,
                                   json={"name": name, "kind": "node", "url": agent.line})
            assert response.status_code == 200, response.text
            nodes.append((response.json()["id"], agent))
        # Agents share loopback in this fixture. Give the second exit unique VPN ports.
        _panel(nodes[2][1], nodes[2][0]).settings({"tcp_port": 2443, "xhttp_port": 9443})
        yield nodes


def test_routes_idempotent_cleanup_rollback_and_auth(client, admin, network):
    (bid, bridge), (eid, west), (nid, north) = network
    path = f"/api/admin/servers/{bid}/node/chain"
    def change(a, b=None):
        return client.post(path, headers=admin, json={"exit_id": a, "backup_id": b})

    assert client.post(path, json={"exit_id": eid}).status_code in (401, 403)
    assert client.post(path, headers=admin, json={}).status_code == 422
    assert change(None, eid).status_code == 400
    assert change(eid, bid).status_code == 404
    assert change(eid, 999999).status_code == 404
    assert bridge.config()["outbounds"][0]["tag"] == "direct"

    email = f"chain-{bid}"
    res = change(eid, eid)
    assert res.status_code == 200, res.text
    routes = res.json()["info"]["chain"]
    assert routes["server_id"] == routes["backup"]["server_id"] == eid
    from app.providers import PanelError
    for invalid in ({}, {"off": "false"}):
        with pytest.raises(PanelError):
            _panel(bridge, bid).set_chain(invalid)
    assert routes["network"] == "xhttp" and routes["backup"]["network"] == "tcp"
    assert routes["selected"] == "unknown"  # the fake does not report observations
    cfg = bridge.config()
    assert cfg["observatory"] == {"subjectSelector": ["chain"], "probeUrl": "https://shop.example.com/health",
                                  "probeInterval": "30s", "enableConcurrency": True}
    assert cfg["routing"]["rules"][-1]["balancerTag"] == "chain-auto"
    assert cfg["routing"]["balancers"][0]["fallbackTag"] == "chain"
    assert cfg["routing"]["domainStrategy"] == "IPOnDemand"
    assert all(resolver.startswith("https://") for resolver in cfg["dns"]["servers"])
    assert all(o["protocol"] != "freedom" for o in cfg["outbounds"])
    assert not any(rule.get("outboundTag") == "direct" for rule in cfg["routing"]["rules"])
    one, two = cfg["outbounds"][:2]
    assert all(o["streamSettings"]["security"] == "reality" for o in (one, two))
    assert "flow" not in one["settings"] and two["settings"]["flow"] == "xtls-rprx-vision"
    uid = one["settings"]["id"]
    assert two["settings"]["id"] == uid
    assert all(users[email] == uid for users in west.xray()["users"].values())
    assert uid not in res.text and "privateKey" not in res.text
    before = bridge.xray()["restarts"]
    assert change(eid, eid).status_code == 200
    assert bridge.xray()["restarts"] == before
    assert change(eid, nid).status_code == 200
    backup = bridge.config()["outbounds"][1]["settings"]
    assert backup["port"] == 9443 and backup["id"] != uid
    assert email not in west.xray()["users"]["vless-tcp"]
    assert north.xray()["users"]["vless-xhttp"][email] == backup["id"]
    assert change(eid).status_code == 200
    assert email not in north.xray()["users"]["vless-xhttp"]
    assert "observatory" not in bridge.config()

    bridge.poke(reject_config=True)
    old = bridge.conf.read_bytes()
    assert change(eid, nid).status_code == 400
    bridge.poke(reject_config=True)
    assert change(eid, eid).status_code == 400
    assert bridge.conf.read_bytes() == old
    assert west.xray()["users"]["vless-xhttp"][email] == uid
    assert email not in west.xray()["users"]["vless-tcp"]
    assert email not in north.xray()["users"]["vless-xhttp"]
    bridge.poke(reject_config=False)
    assert change(None).status_code == 200
    assert email not in west.xray()["users"]["vless-xhttp"]


def test_no_duplicate_or_unprotected_route(client, admin, network, monkeypatch):
    from app.providers import PanelError, node
    (bid, a), (eid, b), _ = network
    first, second = _server(a, bid), _server(b, eid)
    with pytest.raises(PanelError, match="without credentials"):
        node.parse_connect("https://user:token@host.example:4443/")
    with pytest.raises(PanelError, match="TLS verification"):
        _panel(a, bid, url=first.url.split("#")[0], verify_tls=False).test()
    with pytest.raises(PanelError, match="PUBLIC_URL"):
        node.link_chain(first, second, backup=second, shop_url="http://shop.test")
    with pytest.raises(PanelError, match="distinct"):
        node.link_chain(first, _server(a, eid))
    _panel(b, eid).settings({"xhttp_enabled": False})
    with pytest.raises(PanelError, match="both XHTTP and TCP"):
        node.link_chain(first, second, backup=second, shop_url="https://shop.test")
    old_info = node.NodePanel.info
    def old_agent(self, *args, **kwargs):
        return {k:v for k,v in old_info(self,*args,**kwargs).items() if k != "dual_route"}
    monkeypatch.setattr(node.NodePanel, "info", old_agent)
    with pytest.raises(PanelError, match="update the bridge"):
        node.link_chain(first, second, backup=second, shop_url="https://shop.test")
    assert not any(b.xray()["users"].values())
    assert node.link_chain(first, second)["role"] == "bridge"
    assert a.config()["outbounds"][0]["streamSettings"]["network"] == "raw"


def test_unlimited_plan_and_pack_are_distinct(client, admin, db, env, monkeypatch, network):
    from app import access, probe
    from app.models import Plan, ProbeResult, Server, User, now
    (bid, a), (eid, b), (nid, _) = network
    monkeypatch.setenv("PAYMENTS_TEST_MODE", "1")
    env.__init__()
    plan = db.query(Plan).filter_by(is_trial=False).first()
    plan.traffic_gb, plan.bypass_gb = 0, 0
    db.get(Server, nid).bypass = True
    db.commit()
    assert client.post(f"/api/admin/servers/{bid}/node/chain", headers=admin,
                       json={"exit_id": eid, "backup_id": eid}).status_code == 200
    user_id = 909010
    assert client.post("/api/app/order", headers=tg(user_id), json={"plan_id": plan.id}).json()["status"] == "success"
    me = client.get("/api/app/me", headers=tg(user_id)).json()
    response = client.get(urlsplit(me["sub_url"]).path, headers={"X-HWID":"pilot","User-Agent":"FURAI/0.8.0 (Android)"})
    links = base64.b64decode(response.text).decode()
    assert "Entry" in links and "North" not in links
    service = json.loads((b.dir / "state" / "state.json").read_text())["clients"][f"chain-{bid}"]["uuid"]
    assert service not in links
    email = f"tg{user_id}"
    a.poke(stats={email: {"downlink": 10**13}})
    _panel(a, bid)._call("POST", "/api/poll", {})
    assert email in a.xray()["users"]["vless-tcp"]
    assert access.has_bypass(SimpleNamespace(tg_id=999, bypass_used=0, bypass_limit=0))
    assert not access.has_bypass(db.query(User).filter_by(tg_id=user_id).one())
    vip = User(tg_id=999, expires_at=now()+3600)
    db.add(vip)
    db.commit()
    assert any("North" in link for link in access.collect_links(db, vip))
    # Do not publish positive signals from stale or retired ports.
    db.expire_all()
    s = db.get(Server,bid)
    assert "127.0.0.1:443" in s.endpoints
    for name, port, age, ok in [("works",443,1,True),("miss",443,1,False),("old",8443,probe.STALE+1,True),
                                 ("retired",7777,1,True)]:
        db.add(ProbeResult(server_id=bid, probe=name, endpoint=f"127.0.0.1:{port}",
                           tcp_ok=ok, tls_ok=ok, at=now()-age))
    db.commit()
    reports = client.get(f"/api/admin/servers/{bid}/node", headers=admin).json()["reachability"]
    assert [(r["port"], r["ok"], r["total"]) for r in reports] == [(443, 1, 2), (8443, 0, 0)]
    assert client.post(f"/api/admin/servers/{bid}/node/settings", headers=admin,
                       json={"sni": "entry.example.org"}).status_code == 200
    db.expire_all()
    assert db.query(ProbeResult).filter_by(server_id=bid).count() == 0
    assert "entry.example.org" in db.get(Server, bid).vpn_sni
    assert client.delete(f"/api/admin/servers/{bid}", headers=admin).json()["cleanup_pending"] is False
    assert "chain-" + str(bid) not in b.xray()["users"]["vless-tcp"]


@pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to test the admin page")
def test_owner_picks_two_transports_on_mobile(network, mobile):
    from playwright.sync_api import expect
    (bid, _), (eid, _), _ = network
    p = mobile
    p.set_default_timeout(7000)
    p.on("dialog", lambda dialog: dialog.accept())
    errors = []
    p.on("pageerror", lambda exc: errors.append(str(exc)))
    owner(p, "servers")
    p.locator(f'button[onclick="nodeModal({bid})"]').click()
    p.locator("#nExit").select_option(str(eid))
    p.locator("#nSecond").select_option("same")
    expect(p.locator("#nRouteHint")).to_contain_text("30")
    p.locator("#nApply").click()
    expect(p.locator(".node-choice")).to_be_visible()
    expect(p.locator("#nSecond")).to_have_value("same")
    expect(p.locator("#nRu")).to_be_disabled()
    p.locator("section.node-route .node-checks summary").click()
    expect(p.locator("#nBudget")).to_contain_text("14 ")
    p.locator("#nMbps").fill("200")
    expect(p.locator("#nBudget")).to_contain_text("28 ")
    assert p.locator("#modal").evaluate("el=>el.scrollWidth<=el.clientWidth")
    if os.getenv("ROUTE_PREVIEW"):
        p.locator("section.node-route").screenshot(path=os.environ["ROUTE_PREVIEW"])
    assert not errors
