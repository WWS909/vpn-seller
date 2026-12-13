"""Network drilldown, selection, manual issuance and report recovery in the real admin page."""
import os

import pytest

from test_delivery_browser import mobile  # noqa: F401
from test_panel_browser import owner

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to run the mobile browser")


def test_manage_network_and_clients(client, db, mobile, monkeypatch):
    from playwright.sync_api import expect
    from app import access, monitor
    from app.models import DailyUsage, Server, User, now, GB

    stamp = now()
    s = Server(name="Finland", country="FI", url="https://shop.test", online=53,
               capacity=120, last_ok_at=stamp, online_at=stamp)
    u = User(tg_id=755318, first_name="София", traffic_used=88*GB, traffic_limit=100*GB,
             expires_at=stamp+86400, last_node_activity=stamp)
    db.add_all([s,u,User(tg_id=755319,first_name="Марк")])
    db.flush()
    from app import fleet
    fleet.sample(db, s, 53, stamp)
    db.add(DailyUsage(day=monitor.day(stamp),server_id=s.id,user_id=u.id,volume=7*GB))
    db.commit()
    monkeypatch.setattr(access,"push",lambda *a,**kw:dict(ok=1,failed=0))
    p = mobile
    p.set_default_timeout(4100)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    owner(p,"network")
    expect(p.locator("#netRows")).to_contain_text("Finland")
    expect(p.locator(".net-chart .volume-reading b")).to_have_text("7 GB")
    p.locator(".net-ranges [data-days='30']").click()
    expect(p.locator(".net-chart .volume-bars button")).to_have_count(30)
    p.locator("#netTarget").select_option(str(s.id))
    p.locator(".rank-list button").first.click()
    p.locator("[data-ct=usage]").click()
    expect(p.locator(".usage-panel")).to_contain_text("Finland")
    p.keyboard.press("Escape")
    p.locator("#netGroups").click()
    p.locator("#poolName").fill("North")
    p.locator(".pool-picks input").check()
    p.locator("#poolForm button").click()
    expect(p.locator(".pool-list")).to_contain_text("North")
    p.keyboard.press("Escape")
    p.locator(".net-trend").click()
    expect(p.locator("#samplePanel .volume-bars button")).to_have_count(24)
    expect(p.locator("#samplePanel .volume-reading b")).to_contain_text("53")
    with p.expect_download() as dl:
        p.locator("#downloadSamples").click()
    assert dl.value.suggested_filename.endswith(".csv")
    report = dl.value.path().read_text("utf-8-sig")
    assert len(report.splitlines()) == 2 and ";53;" in report and "755318" not in report
    p.keyboard.press("Escape")
    p.locator(".net-open a").click()
    expect(p.locator("#networkShort")).to_be_visible()
    p.evaluate("location.hash='users'")
    expect(p.locator("#ulist .click")).to_have_count(2)
    p.locator("#openUFilters").click()
    p.locator("#uf-activity").select_option("quota")
    expect(p.locator("#ulist .click")).to_have_count(1)
    p.locator(".pick-cell input").check()
    p.locator("#bulkBtn").click()
    p.locator("#bulkAction").select_option("pool")
    p.locator("#poolChoice option").nth(2).wait_for(state="attached")
    p.locator("#poolChoice").select_option(index=2)
    p.locator("#opPreview").click()
    expect(p.locator(".op-review")).to_contain_text("North")
    p.locator("#opApply").click()
    expect(p.locator(".op-review")).to_contain_text("Готово",timeout=7000)
    p.keyboard.press("Escape")
    expect(p.locator("#ulist .user-pool")).to_contain_text("North")
    p.locator("#lastOps").click()
    p.locator(".op-history").first.click()
    expect(p.locator(".op-total")).to_contain_text("Готово")
    p.keyboard.press("Escape")
    p.locator("#createCustomer").click()
    p.locator("#manualID").fill("755320")
    p.locator("#manualName").fill("Анна")
    p.locator("#newCustomer button").click()
    expect(p.locator("#drawer.show")).to_contain_text("Анна")
    p.locator(".subqr summary").click()
    expect(p.locator(".customer-qr svg")).to_be_visible()
    p.keyboard.press("Escape")
    for width in (320,390,768,1024,1366):
        p.set_viewport_size({"width":width,"height":850})
        for section in ("network","users"):
            p.evaluate("tab=>location.hash=tab",section)
            p.locator("#netRows" if section=="network" else "#ulist tr.click").first.wait_for()
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), (section,width)
    assert not errors
