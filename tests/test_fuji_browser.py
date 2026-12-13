"""The appearance editor and the customer view share the same Mini App."""
import os

import pytest

from test_delivery_browser import mobile  # noqa: F401


pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to run the mobile browser")


def test_fuji_preview_undo_and_save(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto("http://shop.test/admin#look")
    page.locator("#loginPass").fill("correct-horse-battery")
    page.locator(".lcard button").click()
    preset = page.locator('#lookPresets button[data-layout="fuji"]')
    preset.click(timeout=8000)
    expect(preset).to_have_attribute("aria-pressed", "true")
    editor_y = page.evaluate("scrollY")
    toggle = page.locator("#lookToggle")
    toggle.click()
    preview = page.frame_locator("#lkFrame")
    expect(preview.locator("html")).to_have_attribute("data-layout", "fuji")
    expect(preview.locator(".fj-actions")).to_be_visible()
    page.locator('#pvState [data-v="new"]').click()
    expect(preview.locator("#heroBody h2")).to_have_text("Подписка на VPN")
    page.locator('#pvScheme [data-v="light"]').click()
    expect(preview.locator("html")).to_have_attribute("data-theme", "light")
    toggle.click()
    assert abs(page.evaluate("scrollY") - editor_y) <= 2
    page.locator("#undoStyle").click()
    expect(preset).to_have_attribute("aria-pressed", "false")
    expect(preview.locator("html")).to_have_attribute("data-layout", "classic")
    assert client.get("/api/admin/theme", headers=admin).json()["look"]["layout"] == "classic"
    preset.click()
    with page.expect_response(lambda r: r.url.endswith("/settings") and r.request.method == "POST") as saved:
        page.locator("#tbRight button[onclick^='saveLook']").click()
    assert saved.value.ok
    page.set_viewport_size({"width": 320, "height": 790})
    expect(page.locator("#iconOpts .on")).to_contain_text("Пульс")
    assert page.locator("#iconOpts").evaluate("el => el.getBoundingClientRect().right <= innerWidth")
    assert 'data-layout="fuji"' in client.get("/app").text.split("<head>")[0]
    assert not errors


def test_fuji_actions_and_layout(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    assert client.post("/api/admin/settings", headers=admin, json={
        "layout": "fuji", "font": "golos", "theme_preset": "sunset", "motion": "off",
    }).is_success
    page.goto("http://shop.test/app?preview=1&lang=ru")
    expect(page.locator(".fj-actions")).to_be_visible()
    expect(page.locator(".fj-slots .used")).to_have_count(2)
    page.locator(".fj-actions .pri").click()
    expect(page.locator("#sheet")).to_be_visible()
    page.evaluate("closeSheet()")
    page.locator(".fj-actions .gho").click()
    expect(page.locator("#s-sub .plan.on")).to_be_visible()
    page.locator('button[data-tab="home"]').click()
    for width, lang in [(320, "ru"), (360, "en"), (430, "ru")]:
        page.set_viewport_size({"width": width, "height": 760})
        page.evaluate("l => {LANG=l; applyStaticTexts(); drawAll()}", lang)
        assert page.locator("#s-home").evaluate("e => e.scrollWidth <= e.clientWidth")
        assert page.locator(".fj-actions").evaluate("e => e.scrollWidth <= e.clientWidth")
    page.evaluate("CFG.emergency = {stop_sales:true}; drawAll()")
    expect(page.locator(".fj-actions .gho")).to_have_count(0)
    page.evaluate("ME.vip = true; drawAll()")
    expect(page.locator(".fj-actions")).to_have_count(0)
    page.evaluate("ME = null; drawAll()")
    expect(page.locator("#heroBody h2")).to_be_visible()
