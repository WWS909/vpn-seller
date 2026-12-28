"""Connection choices and progress in a real Mini App WebView-sized browser."""
import os

import pytest

from conftest import tg
from test_android_links import furai  # noqa: F401
from test_delivery_browser import mobile  # noqa: F401
from test_mobile_account_browser import open_shop, shot
from test_mobile_auth import _active_user

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for Mini App tests")


def _setup(page, client, admin, db, lang="en"):
    assert client.get("/api/app/me", headers=tg(7301)).is_success
    user = _active_user(db)
    page.set_viewport_size({"width": 320, "height": 620})
    open_shop(page, client, admin, section="connect", lang=lang, scheme="dark")
    page.locator("#cnPhone").wait_for()
    return user


@pytest.mark.parametrize("lang,back", [("ru", "Вернуться к Android"), ("en", "Switch back to Android")])
def test_clients_follow_platform_and_customer(client, admin, db, mobile, furai, lang, back):
    from playwright.sync_api import expect

    p = mobile
    user = _setup(p, client, admin, db, lang)
    platforms = p.locator("#connBody .os-pick")
    clients = p.locator("#connBody .app-pick")
    expect(p.locator("#furaiOpen")).to_be_visible()
    clients.get_by_text("Happ", exact=True).click()
    platforms.get_by_text("Windows", exact=True).click()
    expect(platforms.locator("[aria-pressed=true]")).to_be_focused()
    clients.get_by_text("v2RayTun", exact=True).click()
    expect(clients.locator("[aria-pressed=true]")).to_be_focused()
    expect(p.locator("#setupHere")).to_have_text(back)
    assert p.locator("#sheet").evaluate("s=>s.scrollWidth<=s.clientWidth")
    shot(p, "setup-windows-" + lang)
    assert p.evaluate("window.__opened.length") == 0
    assert user.sub_token not in p.evaluate("JSON.stringify([localStorage,sessionStorage])")
    p.keyboard.press("Escape")
    p.evaluate("sheetConnect()")
    expect(clients.locator(".on")).to_have_text("v2RayTun")
    p.reload()
    expect(platforms.locator(".on")).to_have_text("Windows")
    expect(clients.locator(".on")).to_have_text("v2RayTun")
    p.evaluate("()=>{ME.tg_id=7302;sheetConnect()}")
    expect(platforms.locator(".on")).to_have_text("Android")
    expect(p.locator("#furaiOpen")).to_be_visible()
    p.evaluate("()=>{ME.tg_id=7301;sheetConnect()}")
    expect(clients.locator(".on")).to_have_text("v2RayTun")
    p.locator("#setupHere").click()
    expect(p.locator("#setupHere")).to_have_count(0)
    expect(platforms.locator(".on")).to_have_text("Android")
    expect(clients.locator(".on")).to_have_text("Happ")
    assert p.evaluate("sessionStorage.getItem('vpn.setup.platform.7301')") is None
    assert p.evaluate("Object.fromEntries(Object.entries(localStorage).filter(([k])=>k.startsWith('kv_app')))") == {
        "kv_app.7301.android": "happ", "kv_app.7301.windows": "v2raytun",
    }
    assert p.evaluate("window.__opened.length") == 0


def test_invalid_target_legacy_client_and_disabled_app(client, admin, db, mobile, furai):
    from playwright.sync_api import expect

    p = mobile
    p.add_init_script("""sessionStorage.setItem('vpn.setup.platform.7301','__proto__');
        localStorage.setItem('kv_app','v2raytun');
        localStorage.setItem('kv_app.7301.windows','furai');""")
    _setup(p, client, admin, db)
    current = p.locator("#connBody .app-pick .on")
    expect(p.locator("#connBody .os-pick .on")).to_have_text("Android")
    expect(current).to_have_text("v2RayTun")
    assert p.evaluate("localStorage.getItem('kv_app')") is None
    p.locator(".os-pick").get_by_text("Windows", exact=True).click()
    expect(current).to_have_text("Happ")
    p.locator("#setupHere").click()
    expect(current).to_have_text("v2RayTun")
    p.evaluate("()=>{CFG.apps=CFG.apps.filter(a=>a.id!=='v2raytun');updateImportState()}")
    expect(p.locator("#furaiOpen")).to_be_visible()
    p.evaluate("()=>{CFG.furai_android=false;updateImportState()}")
    expect(p.locator("#furaiOpen")).to_have_count(0)
    expect(p.locator("#connBody .steps")).to_contain_text("Happ")
    assert p.evaluate("window.__opened.length") == 0
    p.evaluate("()=>{CFG.apps.reverse();updateImportState()}")
    expect(current).to_have_text("Happ")
    p.locator("#connBody .steps .pri").click()
    assert p.evaluate("window.__opened.at(-1).split('#')[0]") == "http://shop.test/open?client=happ"
    p.evaluate("()=>{CFG.apps=CFG.apps.filter(a=>a.id==='happ');updateImportState()}")
    expect(p.locator(".app-pick")).to_be_hidden()
    expect(p.locator("#setupTrack [aria-current=step]")).to_have_text("Import")


def test_setup_keeps_choices_in_memory_when_storage_is_blocked(client, admin, db, mobile, furai):
    from playwright.sync_api import expect

    p = mobile
    p.add_init_script("""for(const method of ['getItem','setItem','removeItem']){
        const fn=Storage.prototype[method];
        Storage.prototype[method]=function(key,...args){
            if(key.startsWith('kv_app')||key.startsWith('vpn.setup.'))throw Error('blocked');
            return fn.call(this,key,...args);
        };
    }""")
    _setup(p, client, admin, db)
    p.locator(".app-pick").get_by_text("Happ", exact=True).click()
    p.locator(".os-pick").get_by_text("Windows", exact=True).click()
    p.locator(".app-pick").get_by_text("v2RayTun", exact=True).click()
    p.locator("#setupHere").click()
    expect(p.locator(".app-pick .on")).to_have_text("Happ")
    p.locator(".os-pick").get_by_text("Windows", exact=True).click()
    expect(p.locator(".app-pick .on")).to_have_text("v2RayTun")


def test_reselecting_active_controls_preserves_live_attempt_and_receipt(client, admin, db, mobile, furai):
    from playwright.sync_api import expect

    p = mobile
    _setup(p, client, admin, db)
    current = p.locator("#setupTrack [aria-current=step]")
    p.locator("#furaiOpen").click()
    p.evaluate("window.originalAttempt=importHandoff")
    for selector in ("#cnPhone", ".os-pick .on", ".app-pick .on"):
        p.locator(selector).click()
        expect(current).to_have_text("Import")
    assert p.evaluate("originalAttempt && originalAttempt===importHandoff")
    p.evaluate("()=>{ME.last_settings_at=observationTime();updateImportState(true)}")
    expect(current).to_have_text("Check")
    for selector in ("#cnPhone", ".os-pick .on", ".app-pick .on"):
        p.locator(selector).click()
        expect(current).to_have_text("Check")
    p.locator("#cnTv").click()
    expect(current).to_have_text("Import")
    p.locator("#connBody summary").click()
    p.locator("#cnTv").click()
    expect(p.locator("#connBody details")).to_have_attribute("open", "")
    p.locator("#cnPhone").click()
    expect(current).to_have_text("App")
    expect(p.locator("#importFollowup")).to_be_hidden()
    assert p.evaluate("window.__opened.length") == 1


def test_previous_check_cannot_confirm_new_target(client, admin, db, mobile, furai):
    from playwright.sync_api import expect

    p = mobile
    _setup(p, client, admin, db)
    p.evaluate("""() => {
        const call=API.call.bind(API);
        API.call=(path,opts)=>path!=='/api/app/me' ? call(path,opts) :
            new Promise(resolve=>{window.finishOld=()=>resolve({...ME,last_settings_at:observationTime()-1});});
    }""")
    p.locator("#checkImport").click()
    p.wait_for_function("typeof finishOld==='function'")
    p.locator(".os-pick").get_by_text("Windows", exact=True).click()
    p.evaluate("finishOld()")
    p.wait_for_function("!loading && !$('checkImport').disabled")
    current = p.locator("#setupTrack [aria-current=step]")
    expect(current).to_have_text("App")
    expect(p.locator("#importFollowup")).to_be_hidden()
    p.evaluate("()=>{ME.last_settings_at++;updateImportState(true)}")
    expect(current).to_have_text("Check")
