"""Real frontend and API, using a private shop on a 390 px phone."""
import json
import os
from pathlib import Path

import pytest

from test_delivery_browser import mobile  # noqa: F401
from test_panel_browser import owner

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to run the mobile browser")


def test_theme_roundtrip_preview_and_undo(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    p.set_default_timeout(4500)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    owner(p, "look")
    p.locator("#aiTheme").click()
    prompt = p.locator("#themeCode").input_value()
    assert "vpn-seller-theme" in prompt and "layout" in prompt and "https://" not in prompt
    p.keyboard.press("Escape")
    p.locator("#exportTheme").click()
    before = p.evaluate("currentStyleParts()")
    with p.expect_download() as dl:
        p.locator("#downloadTheme").click()
    theme = json.loads(Path(dl.value.path()).read_text())
    assert theme["parts"] == before and "brand_name" not in before
    p.keyboard.press("Escape")
    p.locator("#importTheme").click()
    code = p.locator("#themeCode")
    button = p.locator("#tryTheme")
    for bad in ({"brand_name": "test"}, {"icons": "<svg>"}, {"layout": ["classic"]}, {"accent": "url(a)"}):
        code.fill(json.dumps(dict(theme, parts=bad)))
        expect(button).to_be_disabled()
        expect(p.locator("#themeFeedback")).to_have_class("file-error")
    raw = json.dumps(theme)
    code.fill(raw.replace('"parts":', '"name":"dup","parts":'))
    expect(button).to_be_disabled()
    code.fill("```json\n" + raw + "\n```")
    expect(button).to_be_enabled()
    assert p.evaluate("checkTheme(document.querySelector('#themeCode').value).changed") == []
    code.fill("x"*32769)
    expect(button).to_be_disabled()
    theme["parts"] = {"layout": "fuji", "icons": "pulse", "accent": "#16BB99"}
    theme["name"] = "Океан"
    p.locator("#themeFile").set_input_files({
        "name": "theme.json", "mimeType": "application/json", "buffer": json.dumps(theme).encode()})
    expect(button).to_be_enabled()
    button.click()
    expect(p.frame_locator("#lkFrame").locator("html")).to_have_attribute("data-layout", "fuji")
    assert client.get("/api/admin/theme", headers=admin).json()["look"]["layout"] == before["layout"]
    p.locator("#importBack").click()
    assert p.evaluate("currentStyleParts()") == before
    p.locator("#importTheme").click()
    code.fill(json.dumps(theme))
    button.click()
    with p.expect_response("**/api/admin/settings") as saved:
        p.locator('button[onclick="saveLook(this)"]').click()
    assert saved.value.ok
    final = client.get("/api/admin/theme", headers=admin).json()
    assert final["look"]["layout"] == "fuji" and final["current"]["accent"].upper() == "#16BB99"
    assert not errors


def test_owner_workflows(mobile, db):
    from playwright.sync_api import expect
    from app.models import Server, User, now

    db.add_all([Server(name="Ocean", url="https://shop.test", capacity=150, online_at=now(), online=17),
                User(tg_id=730006, first_name="Анна", expires_at=now()+86400)])
    db.commit()
    p = mobile
    p.set_default_timeout(4200)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    owner(p, "plans")
    p.locator("#loyaltyButton").click()
    p.locator("#rewardOn").click()
    p.locator("#tierRows .tier-row input").first.fill("Старт")
    p.locator("#rewardForm button[type=submit]").click()
    expect(p.locator("#modal.show")).to_have_count(0)
    p.locator("#loyaltyButton").click()
    expect(p.locator("#tierRows .tier-row input").first).to_have_value("Старт")
    expect(p.locator("#rewardOn")).to_have_class("tg on")
    p.keyboard.press("Escape")
    p.evaluate("location.hash='users'")
    p.locator("#ulist .click").click()
    p.locator("[data-ct=note]").click()
    p.locator("#customerNote").fill("Заинтересована в годовом тарифе")
    p.locator("#saveNote").click()
    expect(p.locator("[data-ct=note]")).to_contain_text("•")
    p.locator("[data-ct=events]").click()
    expect(p.locator(".history-feed")).to_contain_text("Регистрация")
    p.locator("[data-ct=offers]").click()
    p.locator("#vipStyle").click()
    expect(p.locator("#vipStyle")).to_have_attribute("aria-pressed", "true")
    p.locator("#privatePlan").select_option(index=1)
    p.locator("#privatePrice").fill("10")
    p.locator("#privateForm button").click()
    expect(p.locator("[data-ct=summary]")).to_have_attribute("aria-pressed", "true")
    p.keyboard.press("Escape")
    p.evaluate("location.hash='servers'")
    p.locator("[data-period='7']").click()
    plot = p.locator(".sample-bars").first
    expect(plot).to_have_attribute("aria-valuemax", "28")
    plot.press("Home")
    expect(plot).to_have_attribute("aria-valuenow", "1")
    p.locator("#balanceNew").click()
    expect(p.locator("#balanceNew")).to_have_attribute("aria-pressed", "true")
    p.locator("[onclick^='maintenanceEditor']").first.click()
    p.locator("#windowForm button[type=submit]").click()
    expect(p.locator(".window-label")).to_be_visible()
    assert not errors


def test_map_membership_and_vip(client, mobile):
    from playwright.sync_api import expect

    p = mobile
    p.set_default_timeout(4300)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    cfg = client.get("/api/app/config").json()
    cfg["servers"] = [{"id": 9, "name": "Berlin", "country": "DE"},
                      {"id": 10, "name": "Osaka", "country": "JP"}]
    p.route("**/api/app/config*", lambda r: r.fulfill(json=cfg))
    p.goto("http://shop.test/app?preview=1&lang=ru")
    p.locator(".nav [data-tab=locs]").click()
    p.locator(".geo-legend [data-region=DE]").click()
    expect(p.locator("#locList .loc")).to_have_count(1)
    expect(p.locator("#locList")).to_contain_text("Berlin")
    p.locator("#geoZoom").click()
    expect(p.locator("#geoZoom")).to_have_attribute("aria-pressed", "true")
    p.locator(".geo-legend [data-region=JP]").click()
    expect(p.locator("#locList")).to_contain_text("Osaka")
    p.evaluate("""() => {
        const levels=[{name:'Start',threshold:0,percent:0},{name:'Plus',threshold:400,percent:5}];
        ME=demoMe('active');
        ME.loyalty={level:1,levels,current:levels[1],spent:450,currency:CFG.currency};
        ME.personal_plan={id:paidPlans()[0].id, price:2, currency:CFG.currency};
        go('home'); drawAll();
    }""")
    assert p.evaluate("paidPlans()[0].price===2 && paidPlans(true)[0].price>2")
    expect(p.locator(".term-meter").first).to_be_visible()
    p.locator("#homeTier .member").click()
    expect(p.locator(".member-level.current")).to_contain_text("Plus")
    p.evaluate("closeSheet();purchaseSuccess({order_id:701},true)")
    expect(p.locator(".receipt-success")).to_contain_text("701")
    p.evaluate("closeSheet();purchaseSuccess({order_id:702},false)")
    expect(p.locator("#done")).to_contain_text("702")
    p.evaluate("doneHide();ME.vip_style=true;drawAll()")
    expect(p.locator(".vip-customer").first).to_be_visible()
    expect(p.locator(".vip-customer .term-meter").first).to_be_visible()
    expect(p.locator(".vip-actions").first).to_contain_text("Продлить")
    p.evaluate("ME.vip=true;drawAll()")
    expect(p.locator(".vip-pass").first).to_be_visible()
    expect(p.locator(".term-meter")).to_have_count(0)
    assert not errors
