"""Device-independent plan balances in the FURAI Mini App, with a real shop API."""
import os

import pytest

from conftest import tg
from test_delivery_browser import mobile  # noqa: F401
from test_mobile_account_browser import open_shop, shot
from test_mobile_auth import _active_user

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for Mini App tests")
GB = 1024**3


def open_usage(p, client, admin, db, lang="ru"):
    from app.models import now

    assert client.get("/api/app/me", headers=tg(7301, lang=lang)).is_success
    user = _active_user(db)
    user.expires_at = now() + 16 * 86400 - 200
    user.traffic_limit, user.traffic_used = 100 * GB, 36 * GB
    user.bypass_limit, user.bypass_used = 2 * GB, GB + GB // 2
    db.commit()
    p.set_viewport_size({"width": 320, "height": 640})
    open_shop(p, client, admin, section="home", scheme="dark" if lang == "ru" else "light", lang=lang)
    p.evaluate("""Object.assign(CFG,{bypass:true,traffic_packs:[{gb:25,price:99}],
                       bypass_packs:[{gb:7,price:25}]});drawFlow()""")
    return user


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_separate_balances_and_accessible_meters(client, admin, db, mobile, lang):
    from playwright.sync_api import expect

    p = mobile
    open_usage(p, client, admin, db, lang)
    ru = lang == "ru"
    card = p.locator("#flowUsage")
    expect(card).to_contain_text("36 из 100 ГБ" if ru else "36 of 100 GB")
    expect(card.locator("small")).to_have_text("Осталось 64 ГБ" if ru else "Left 64 GB")
    assert ("64 ГБ" if ru else "64 GB") in card.get_attribute("aria-label")
    card.click()
    meters = p.locator("#usageContent").get_by_role("meter")
    expect(meters).to_have_count(2)
    for meter, ratio, remaining in (
        (meters.first, "36", "64 ГБ" if ru else "64 GB"),
        (meters.last, "75", "512 МБ" if ru else "512 MB"),
    ):
        expect(meter).to_have_attribute("aria-valuemin", "0")
        expect(meter).to_have_attribute("aria-valuemax", "100")
        expect(meter).to_have_attribute("aria-valuenow", ratio)
        assert remaining in meter.get_attribute("aria-valuetext")
    expect(p.locator("#usageExtra b")).to_contain_text("512 МБ" if ru else "512 MB")
    expect(p.locator("#dailySummary")).to_contain_text("4 ГБ" if ru else "4 GB")
    expect(p.locator("#usageExtra")).to_contain_text("1,5 ГБ" if ru else "1.5 GB")
    jump = p.locator("#usageExtraJump")
    expect(jump).to_contain_text("512 МБ" if ru else "512 MB")
    shot(p, "mini-usage-overview-" + lang)
    jump.click()
    expect(p.locator("#usageExtra")).to_be_focused()
    expect(p.locator("#usageExtra")).to_be_in_viewport(ratio=1)
    shot(p, "mini-usage-extra-" + lang)
    for width in (320, 360, 430):
        p.set_viewport_size({"width": width, "height": 568})
        for selector in ("#sheet", "#usageContent", "#usageExtra", "#flowStats"):
            assert p.locator(selector).evaluate("e=>e.scrollWidth<=e.clientWidth")
    p.keyboard.press("Escape")
    expect(card).to_be_focused()


def test_tiny_remainders_and_usage_over_both_limits(client, admin, db, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_usage(p, client, admin, db)
    p.evaluate("ME.traffic_used=1;ME.bypass_used=0;drawFlow()")
    p.locator("#flowUsage").click()
    expect(p.locator(".usage-gauge b")).to_have_text("<1%")
    expect(p.locator(".flow-report")).to_contain_text("1 Б")
    expect(p.locator("#usageExtra .usage-track")).to_have_attribute("aria-valuenow", "0")
    p.evaluate("ME.traffic_used=ME.traffic_limit-1;ME.bypass_used=ME.bypass_limit-1;renderUsage()")
    expect(p.locator(".usage-gauge b")).to_have_text(">99%")
    expect(p.locator(".usage-total strong")).to_have_text("1 Б")
    expect(p.locator("#usageExtra b")).to_contain_text("1 Б")
    expect(p.locator(".flow-report")).to_contain_text("< 100 ГБ")
    p.evaluate("ME.traffic_used+=1;ME.bypass_used+=1;renderUsage()")
    expect(p.locator(".usage-total strong")).to_have_text("0 ГБ")
    expect(p.locator("#usageExtra b")).to_have_text("Пакет исчерпан")
    expect(p.locator(".flow-report")).not_to_contain_text("Сверх лимита")
    p.evaluate("ME.traffic_used+=GB;ME.bypass_used+=1024;renderUsage()")
    expect(p.locator(".flow-report div").last).to_contain_text("1 ГБ")
    expect(p.locator("#usageExtra")).to_contain_text("сверх лимита 1 КБ")
    expect(p.locator("#dailyPlan")).to_have_count(0)
    for meter in p.locator("#usageContent [role=meter]").all():
        expect(meter).to_have_attribute("aria-valuenow", "100")


def test_zero_is_unlimited_only_for_eligible_balances(client, admin, db, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_usage(p, client, admin, db, "en")
    p.evaluate("ME.traffic_limit=ME.bypass_limit=ME.bypass_used=0;drawFlow()")
    expect(p.locator("#flowUsage")).to_contain_text("Unlimited")
    expect(p.locator("#flowUsage small")).to_have_text("Used 36 GB")
    p.locator("#flowUsage").click()
    expect(p.locator("#usageContent [role=meter],#usagePacks,#dailyPlan")).to_have_count(0)
    expect(p.locator("#usageExtra b")).to_have_text("No pack")
    expect(p.locator("#usageBypassPacks")).to_be_visible()
    p.evaluate("ME.vip=true;ME.bypass_limit=GB;ME.bypass_used=5*GB;renderUsage()")
    expect(p.locator("#usageExtra b")).to_have_text("Unlimited")
    expect(p.locator("#usageExtra")).to_contain_text("Used 5 GB")
    expect(p.locator("#usageBypassPacks,#usageExtra [role=meter]")).to_have_count(0)
    p.evaluate("ME.vip=false;ME.bypass_used=ME.bypass_limit=0;CFG.bypass=false;renderUsage()")
    expect(p.locator("#usageExtra")).to_have_count(0)


def test_pack_buttons_open_choices_without_creating_an_order(client, admin, db, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_usage(p, client, admin, db)
    writes = []
    p.on("request", lambda r: writes.append(r.url) if r.method != "GET" else None)
    for selector, volume in (("#usagePacks", "25 ГБ"), ("#usageBypassPacks", "7 ГБ")):
        p.locator("#flowUsage").click()
        p.locator("#dailySummary").click()
        p.locator('[data-rate="150"]').click()
        p.locator(selector).click()
        expect(p.locator("#sheet .rows")).to_contain_text(volume)
        p.keyboard.press("Escape")
        expect(p.locator(selector)).to_be_focused()
        expect(p.locator("#dailyRate")).to_have_value("150")
        expect(p.locator("#dailyResult")).to_be_visible()
        p.keyboard.press("Escape")
    p.locator("#flowUsage").click()
    p.evaluate("CFG.emergency={stop_sales:true};renderUsage()")
    expect(p.locator("#usagePacks,#usageBypassPacks")).to_have_count(0)
    expect(p.locator("#usageDevices")).to_be_visible()
    assert not writes


def test_stale_profile_retry_preserves_scenario_and_reads_fresh_counters(client, admin, db, mobile):
    from playwright.sync_api import expect

    p = mobile
    user = open_usage(p, client, admin, db)
    p.locator("#flowUsage").click()
    p.locator("#dailySummary").click()
    p.locator("[data-rate='150']").click()
    p.route("**/api/app/me", lambda route: route.fulfill(status=503, json={}), times=1)
    p.evaluate("loadAll()")
    expect(p.locator("#usageRefresh")).to_be_visible()
    expect(p.locator("#usagePacks,#usageBypassPacks")).to_have_count(0)
    expect(p.locator("#dailyRate")).to_have_value("150")
    expect(p.locator(".usage-total strong")).to_have_text("64 ГБ")
    user.traffic_used, user.bypass_used = 52 * GB, 2 * GB
    db.commit()
    p.locator("#usageRefresh").click()
    expect(p.locator("#usageRefresh")).to_have_count(0)
    expect(p.locator(".usage-total strong")).to_have_text("48 ГБ")
    expect(p.locator("#usageExtra b")).to_have_text("Пакет исчерпан")
    expect(p.locator("#dailyRate")).to_be_visible()
    expect(p.locator("#dailyRate")).to_have_value("150")
    expect(p.locator("#dailyVolume")).to_have_text("≈ 4,5 ГБ")
    p.locator("#usageDevices").focus()
    p.evaluate("ME.bypass_used=GB;renderUsage()")
    expect(p.locator("#usageDevices")).to_be_focused()


def test_incomplete_counters_never_become_unlimited_or_create_offers(client, admin, db, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_usage(p, client, admin, db, "en")
    p.evaluate("ME.traffic_limit=null;drawFlow()")
    expect(p.locator("#flowUsage")).to_contain_text("No data")
    p.locator("#flowUsage").click()
    expect(p.locator("#usageContent")).not_to_contain_text("Unlimited")
    expect(p.locator("#usageExtra b")).to_contain_text("512 MB")
    expect(p.locator("#usagePacks,#dailyPlan,.usage-gauge")).to_have_count(0)
    p.evaluate("ME.traffic_limit=100*GB;ME.bypass_used=-1;renderUsage()")
    expect(p.locator(".usage-total strong")).to_have_text("64 GB")
    expect(p.locator("#usageExtra,#usageBypassPacks")).to_have_count(0)
    expect(p.locator("#usageContent .usage-warn")).to_contain_text("Separate pack")
    p.locator("#usageRefresh").click()
    expect(p.locator("#usageRefresh")).to_have_count(0)
    expect(p.locator("#usageExtra b")).to_contain_text("512 MB")
