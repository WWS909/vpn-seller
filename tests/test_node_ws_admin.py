"""Publish an optional WSS ingress only after an administrator tests it."""
import base64
import os
from urllib.parse import urlsplit

import pytest

from conftest import tg
from test_delivery_browser import mobile  # noqa: F401
from test_node import Agent, _panel
from test_panel_browser import owner


@pytest.fixture
def entry(tmp_path, client, admin):
    agent = Agent(tmp_path / "entry")
    try:
        r = client.post("/api/admin/servers", headers=admin,
                        json={"name": "WssTest", "kind": "node", "url": agent.line})
        assert r.status_code == 200, r.text
        yield r.json()["id"], agent
    finally:
        agent.stop()


def test_preview_is_admin_only_and_published_keys_reach_an_unlimited_plan(
        client, admin, db, env, monkeypatch, entry):
    from app.models import Log, Plan, ProbeResult, Server, now

    sid, agent = entry
    node = f"/api/admin/servers/{sid}/node"
    path = node + "/ws-test/"

    def change(**kwargs):
        return client.post(node + "/settings", headers=admin, json=kwargs)

    assert client.post(path+"issue", headers=admin).status_code == 400
    assert client.post(path+"unknown", headers=admin).status_code == 404
    assert change(ws_mode="test", ws_host="vpn.example.org", tcp_port=2443).status_code == 200
    for action in ("issue", "status", "revoke"):
        assert client.post(path+action).status_code in (401, 403)
    result = client.post(path+"issue", headers=admin)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    private = urlsplit(result.json()["link"])
    assert private.hostname == "vpn.example.org" and "vless-ws" in agent.xray()["users"]
    status = client.post(path+"status", headers=admin).json()
    assert status["active"] and status["used"] == 0 and not {"uuid","link"} & status.keys()
    assert all(private.username not in log.details for log in db.query(Log).all())
    assert client.post(path+"revoke", headers=admin).json()["deleted"]
    assert client.post(path+"issue", headers=admin).status_code == 200

    monkeypatch.setenv("PAYMENTS_TEST_MODE", "1")
    env.__init__()
    plan = db.query(Plan).filter_by(is_trial=False).first()
    plan.traffic_gb, plan.bypass_gb = 0, 0
    db.commit()
    user = tg(7010721)
    order = client.post("/api/app/order", headers=user, json={"plan_id": plan.id}).json()
    assert order["status"] == "success"
    sub = urlsplit(client.get("/api/app/me", headers=user).json()["sub_url"]).path

    def links():
        response = client.get(sub, headers={"X-HWID":"wss", "User-Agent":"FURAI/0.8.0 (Android)"})
        return base64.b64decode(response.text).decode()

    assert "vpn.example.org" not in links()
    assert change(ws_mode="live", xhttp_enabled=False, tcp_enabled=False).status_code == 200
    published = links()
    assert "vpn.example.org:443?" in published and "127.0.0.1" not in published
    assert "security=tls" in published and private.username not in published
    assert set(agent.xray()["users"]["vless-ws"]) == {"tg7010721"}
    assert not client.post(path+"status", headers=admin).json()["active"]
    agent.poke(stats={"tg7010721":{"downlink":10**13}})
    _panel(agent, sid)._call("POST", "/api/poll", {})
    assert "tg7010721" in agent.xray()["users"]["vless-ws"]
    db.expire_all()
    s = db.get(Server, sid)
    assert s.endpoints == "vpn.example.org:443" and s.vpn_sni == "vpn.example.org:443=vpn.example.org"
    db.add(ProbeResult(server_id=sid, probe="sim", endpoint=s.endpoints, tcp_ok=True, tls_ok=True, at=now()))
    db.commit()
    report, = client.get(node, headers=admin).json()["reachability"]
    assert report["network"] == "ws" and report["ok"] == report["total"] == 1
    assert change(ws_path="/abcdefghi").status_code == 200
    assert not db.query(ProbeResult).filter_by(server_id=sid).count()
    assert links() != published
    s.inbound_ids = "vless-ws"
    db.commit()
    assert change(ws_mode="off", xhttp_enabled=True).status_code == 400


@pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to test the admin page")
def test_owner_tests_wss_on_mobile(entry, mobile):
    from playwright.sync_api import expect

    sid, _ = entry
    p = mobile
    p.set_default_timeout(7000)
    p.on("dialog", lambda dialog: dialog.accept())
    errors = []
    p.on("pageerror", lambda exc: errors.append(str(exc)))
    owner(p, "servers")
    p.locator(f'button[onclick="nodeModal({sid})"]').click()
    p.locator("#nWsPanel > summary").click()
    p.locator("#nWsMode").select_option("test")
    p.locator("#nWsHost").fill("vpn.example.org")
    p.locator("#nTcpPort").fill("2443")
    p.locator("#nWsSave").click()
    p.locator("#nWsSetup summary").click()
    expect(p.locator("#nWsCaddy")).to_contain_text("reverse_proxy 127.0.0.1:10086")
    p.locator("#nWsIssue").click()
    expect(p.locator("#nWsKey")).to_contain_text("@vpn.example.org:443")
    p.locator("#nWsStatus").click()
    expect(p.locator("#nWsResult")).to_contain_text("0 ")
    assert p.locator("#modal").evaluate("el=>el.scrollWidth<=el.clientWidth")
    p.locator("#nWsRevoke").click()
    expect(p.locator("#nWsKey")).to_have_text("")
    p.locator("#nFee summary").click()
    for name,val in (("Base","300"),("Rate","0.5"),("Included","150"),("Volume","1000")):
        p.locator("#nFee"+name).fill(val)
    expect(p.locator("#nFeeTotal")).to_contain_text("725")
    p.locator("#nFeeRate").fill("0")
    expect(p.locator("#nFeeTotal")).to_contain_text("300")
    if os.getenv("WS_PREVIEW"):
        p.set_viewport_size({"width": 390, "height": 2400})
        p.locator("#nWsPanel").screenshot(path=os.environ["WS_PREVIEW"])
    p.locator("#nWsMode").select_option("live")
    p.locator("#nWsSave").click()
    expect(p.locator("#nWsIssue")).to_have_count(0)
    expect(p.locator("#nWsMode")).to_have_value("live")
    assert not errors
