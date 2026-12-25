"""FURAI visual integration uses the normal shop and Telegram API stub."""
import json
import os

import pytest

from conftest import init_data
from e2e.e2e import STUB
from test_delivery_browser import mobile  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for mobile browser")


def _settings(client, admin, name="FURAI VPN"):
    assert client.post("/api/admin/settings", headers=admin, json={
        "layout": "flow", "brand_name": name, "theme_mode": "dark",
        "motion": "lively", "splash": "0", "buttons": "auto",
    }).is_success


def _stub(page, *, version="8.0", fail=False):
    page.add_init_script(STUB % {
        "init": json.dumps(init_data(714031)),
        "user": json.dumps({"id": 714031, "language_code": "ru"}),
        "scheme": '"dark"',
    } + """
        const web = window.Telegram.WebApp;
        web.version = %s;
        web.isFullscreen = false;
        window.__fullscreenCalls = 0;
        web.safeAreaInset = {top: 26, bottom: 8, left: 3, right: 4};
        web.contentSafeAreaInset = {top: 34, bottom: 7, left: 2, right: 1};
        web.requestFullscreen = function() {
          ++window.__fullscreenCalls;
          if (%s) { __emitTelegram("fullscreenFailed", {error:"UNSUPPORTED"}); return; }
          this.isFullscreen = true; __emitTelegram("fullscreenChanged");
        };
        web.exitFullscreen = function() {
          this.isFullscreen = false; __emitTelegram("fullscreenChanged");
        };
    """ % (json.dumps(version), json.dumps(fail)))


def test_native_fullscreen_optout_and_safe_areas(client, admin, mobile):
    from playwright.sync_api import expect

    _settings(client, admin)
    page = mobile
    _stub(page)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto("http://shop.test/app?lang=ru")
    expect(page.locator("html")).to_have_attribute("data-furai-fullscreen", "")
    expect(page.locator("#screenMode")).to_have_attribute("aria-pressed", "true")
    assert page.evaluate("window.__fullscreenCalls") == 1
    assert page.evaluate("document.documentElement.style.getPropertyValue('--sa-top')") == "60px"
    assert page.evaluate("document.documentElement.style.getPropertyValue('--sa-bot')") == "15px"
    assert page.evaluate("document.documentElement.style.getPropertyValue('--sa-left')") == "5px"
    page.locator("#screenMode").click()
    expect(page.locator("#screenMode")).to_have_attribute("aria-pressed", "false")
    page.reload()
    expect(page.locator("#screenMode")).to_have_attribute("aria-pressed", "false")
    assert page.evaluate("window.__fullscreenCalls") == 0
    page.locator("#screenMode").click()
    expect(page.locator("#screenMode")).to_have_attribute("aria-pressed", "true")
    assert not errors


@pytest.mark.parametrize("name,version,fail,visible,calls", [
    ("Another VPN", "8.0", False, False, 0),
    ("FURAI VPN", "7.10", False, False, 0),
    ("FURAI VPN", "8.0", True, True, 1),
])
def test_fullscreen_fallback(client, admin, mobile, name, version, fail, visible, calls):
    from playwright.sync_api import expect

    _settings(client, admin, name)
    _stub(mobile, version=version, fail=fail)
    mobile.goto("http://shop.test/app")
    assert mobile.evaluate("window.__fullscreenCalls") == calls
    assert mobile.locator("html").get_attribute("data-furai-fullscreen") is None
    if visible:
        expect(mobile.locator("#screenMode")).to_have_attribute("aria-pressed", "false")
    else:
        expect(mobile.locator("#screenMode")).to_be_hidden()


def test_furai_original_theme_loyalty_motion_and_devices(client, admin, mobile):
    from playwright.sync_api import expect

    _settings(client, admin)
    page = mobile
    page.goto("http://shop.test/app?preview=1&lang=ru")
    expect(page.locator("html")).to_have_attribute("data-furai-ui", "")
    expect(page.locator("#screenMode")).to_be_hidden()
    page.evaluate("""() => {
      const levels=[{name:"Start",threshold:0,percent:0},{name:"Bronze",threshold:500,percent:1},
                    {name:"Silver",threshold:1000,percent:3},{name:"Gold",threshold:3000,percent:5},
                    {name:"Platinum",threshold:7500,percent:10},{name:"Diamond",threshold:15000,percent:15}];
      ME.loyalty={level:2,spent:1597,current:levels[2],next:levels[3],levels,currency:CFG.currency};
      ME.vip=true;
      THEME_PREF="dark"; gardenTime="night"; gardenAuto="on"; applyTheme(); drawAll();
    }""")
    expect(page.locator("#homeTier .flow-level")).to_contain_text("Лояльность")
    expect(page.locator("#homeTier .flow-level")).to_contain_text("Silver")
    expect(page.locator("#homeTier .flow-level")).to_contain_text("−3%")
    page.wait_for_function("() => document.documentElement.hasAttribute('data-garden-ready')")
    assert page.locator("#windOpen > span").evaluate("el=>el.getAnimations().some(a=>a.animationName==='island-float')")
    for width in (320,390,430):
        page.set_viewport_size({"width":width,"height":844})
        assert page.locator("#s-home").evaluate("el=>el.scrollWidth<=el.clientWidth")
    page.set_viewport_size({"width":390,"height":844})
    assert page.locator("html").evaluate("e => getComputedStyle(e).getPropertyValue('--ground').trim()") == "#111e2c"
    if os.getenv("FURAI_SCREENSHOT_DIR"):
        page.screenshot(path=os.path.join(os.environ["FURAI_SCREENSHOT_DIR"],"home.png"),animations="disabled")
    page.locator("#homeTier .flow-level").click()
    expect(page.locator("#stageTabs button[aria-pressed=true]")).to_contain_text("Silver")
    if os.getenv("FURAI_SCREENSHOT_DIR"):
        page.screenshot(path=os.path.join(os.environ["FURAI_SCREENSHOT_DIR"],"loyalty.png"),animations="disabled")
    page.evaluate("closeSheet(); ME.vip=false; drawAll(); go('devs')")
    expect(page.locator("#s-devs > .card")).to_be_visible()
    assert page.locator(".flow-device-art").count() == 0
    assert page.evaluate("""() => {
      const root=document.documentElement;
      const style=()=>[...["--ground","--card","--ink","--accent"].map(k=>getComputedStyle(root).getPropertyValue(k)),
        ...["#flowActions .pri","#nav .on .ni svg","#s-devs > .card"].map(sel=>{
          const cs=getComputedStyle(document.querySelector(sel));return [cs.background,cs.color,cs.gridTemplateColumns];
        })];
      const branded=JSON.stringify(style());root.removeAttribute("data-furai-ui");
      const original=JSON.stringify(style());root.setAttribute("data-furai-ui","");
      return branded===original;
    }""")
    expect(page.locator("#flowCapacity .used")).to_have_count(2)
    if os.getenv("FURAI_SCREENSHOT_DIR"):
        page.screenshot(path=os.path.join(os.environ["FURAI_SCREENSHOT_DIR"],"devices.png"),animations="disabled")
    page.evaluate("go('home'); gardenAuto='off'; gardenScene()")
    assert not page.locator("#windOpen > span").evaluate("el=>el.getAnimations().some(a=>a.animationName==='island-float')")
    page.evaluate("gardenAuto='on'; gardenScene()")
    page.emulate_media(reduced_motion="reduce")
    assert not page.locator("#windOpen > span").evaluate("el=>el.getAnimations().some(a=>a.animationName==='island-float')")
    page.emulate_media(reduced_motion="no-preference")
    page.evaluate("gardenTime='day'; THEME_PREF='light'; applyTheme(); drawAll()")
    expect(page.locator("html")).to_have_attribute("data-theme","light")
    if os.getenv("FURAI_SCREENSHOT_DIR"):
        page.screenshot(path=os.path.join(os.environ["FURAI_SCREENSHOT_DIR"],"home-light.png"),animations="disabled")
    page.evaluate("ME.loyalty=null; drawAll()")
    expect(page.locator("#homeTier")).to_be_empty()
