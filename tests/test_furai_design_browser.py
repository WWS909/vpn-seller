"""FURAI visual integration uses the normal shop and Telegram API stub."""
import json
import os

import re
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
    expect(page.locator(".fr-device-illustration")).to_be_visible()
    assert page.locator(".flow-device-art").count() == 0
    assert page.evaluate("""() => {
      const root=document.documentElement;
      const style=()=>[...["--ground","--card","--ink","--accent"].map(k=>getComputedStyle(root).getPropertyValue(k)),
        ...["#flowActions .pri","#nav .on .ni svg","#s-devs > .card"].map(sel=>{
          const cs=getComputedStyle(document.querySelector(sel));return [cs.background,cs.color];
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


def test_furai_custom_icons_animation_scope_and_stable_dashboard(client, admin, mobile):
    from playwright.sync_api import expect

    _settings(client, admin)
    page = mobile
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto("http://shop.test/app?preview=1&lang=ru")
    page.evaluate("""() => {
      CFG.support_chat=true; CFG.reviews=true; CFG.gifts=true;
      const until=Date.now()/1000+1200;
      CFG.servers=[
        {id:101,name:"Токио",country:"JP",vpn_verified_until:until,load_until:until,load:{share:.12,level:"low"}},
        {id:102,name:"Амстердам",country:"NL",vpn_verified_until:until,load_until:until,load:{share:.55,level:"mid"}},
        {id:103,name:"Вена",country:"AT",vpn_verified_until:until,load_until:until,load:{share:.27,level:"low"}},
        {id:104,name:"Лондон",country:"GB",vpn_verified_until:until,load_until:until,load:{share:.18,level:"low"}},
        {id:105,name:"Берлин",country:"DE",vpn_verified_until:until,load_until:until,load:{share:.39,level:"mid"}}];
      ME.location_ids=CFG.servers.map(s=>s.id);
      ME.vip=true; gardenTime="night"; gardenAuto="on";
      applyTheme(); drawAll();
    }""")
    page.wait_for_function("() => document.documentElement.hasAttribute('data-garden-ready')")
    review = page.locator("#quickRows button[onclick='sheetReviews()']")
    support = page.locator("#quickRows button[onclick='sheetSupport()']")
    expect(support.locator("use").first).to_have_attribute("href", "#fr-chat")
    expect(review.locator("use").first).to_have_attribute("href", "#fr-star")
    expect(page.locator("#btnSync use")).to_have_attribute("href", "#fr-ref")
    expect(page.locator("#nav button[data-tab='home'] use")).to_have_attribute("href", "#flow-home")
    assert page.evaluate("() => ['GB','AT','CH','SE'].every(x=>landmark(x).includes('s-landmark'))")

    # A refresh of identical data must not replace the focused button or
    # restart the island/metric animation.
    assert page.evaluate("""() => {
      const row=document.querySelector("#quickRows button[onclick='sheetReviews()']");
      const ribbon=document.querySelector("#flowValue .vip-loop");
      const action=document.querySelector("#flowActions button");
      row.focus({preventScroll:true}); drawHome();
      return row===document.querySelector("#quickRows button[onclick='sheetReviews()']")
        && document.activeElement===row && ribbon===document.querySelector("#flowValue .vip-loop")
        && action===document.querySelector("#flowActions button");
    }""")
    expect(page.locator("#flowValue .vip-loop")).to_be_visible()
    page.evaluate("document.activeElement.blur();window.scrollTo(0,0)")
    page.wait_for_timeout(350)
    if os.getenv("FURAI_SCREENSHOT_DIR"):
        page.screenshot(path=os.path.join(os.environ["FURAI_SCREENSHOT_DIR"], "polished-home.png"), animations="disabled")
        review.scroll_into_view_if_needed()
        page.screenshot(path=os.path.join(os.environ["FURAI_SCREENSHOT_DIR"], "polished-actions.png"), animations="disabled")
    review.click()
    expect(page.locator("#rvPanel")).to_be_visible()
    expect(page.locator("#windOpen > span")).to_have_css("animation-name", "island-float")
    expect(page.locator("#windOpen > span")).to_have_css("animation-play-state", "paused")
    page.locator("#sheet .sheet-x").click()
    expect(page.locator("#sheet.on")).to_have_count(0)
    page.locator("#nav button[data-tab='locs']").click()
    expect(page.locator("#s-locs")).to_be_visible()
    expect(page.locator("#locList .s-landmark")).to_have_count(5)
    assert page.locator("#s-locs").evaluate("el=>getComputedStyle(el).animationName") == "furai-page-in"
    page.wait_for_timeout(350)
    if os.getenv("FURAI_SCREENSHOT_DIR"):
        page.screenshot(path=os.path.join(os.environ["FURAI_SCREENSHOT_DIR"], "polished-locations.png"), animations="disabled")
    # Repeat selection keeps existing tab and does not replay its animation.
    page.evaluate("window.__samePage = document.querySelector('#s-locs'); window.__sameAnim = __samePage.getAnimations()[0]; go('locs')")
    assert page.evaluate("() => __samePage===document.querySelector('#s-locs') && __samePage.getAnimations()[0]===__sameAnim")
    page.locator("#nav button[data-tab='devs']").click()
    expect(page.locator("#s-devs")).to_be_visible()
    expect(page.locator("#devList .row .ic use").first).to_have_attribute("href", "#fr-phone")
    expect(page.locator(".fr-device-illustration")).to_be_visible()
    for width in (320,390,430):
        page.set_viewport_size({"width":width,"height":844})
        assert page.locator("#s-devs > .card").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    page.set_viewport_size({"width":390,"height":844})
    page.wait_for_timeout(350)
    if os.getenv("FURAI_SCREENSHOT_DIR"):
        page.screenshot(path=os.path.join(os.environ["FURAI_SCREENSHOT_DIR"], "polished-devices.png"), animations="disabled")
    page.locator("#nav button[data-tab='sub']").click()
    expect(page.locator("#s-sub")).to_be_visible()
    page.wait_for_timeout(350)
    if os.getenv("FURAI_SCREENSHOT_DIR"):
        page.screenshot(path=os.path.join(os.environ["FURAI_SCREENSHOT_DIR"], "polished-subscription.png"), animations="disabled")
    page.evaluate("go('home'); document.documentElement.dataset.icons='thin'")
    expect(review.locator("use").first).to_have_attribute("href", "#i-star")
    page.evaluate("document.documentElement.dataset.icons='regular'")
    expect(review.locator("use").first).to_have_attribute("href", "#fr-star")
    page.evaluate("document.documentElement.removeAttribute('data-furai-ui')")
    expect(review.locator("use").first).to_have_attribute("href", "#i-star")
    expect(page.locator(".fr-device-illustration")).to_be_hidden()
    assert page.evaluate("() => landmark('GB') === ''")
    page.evaluate("document.documentElement.setAttribute('data-furai-ui','')")
    expect(review.locator("use").first).to_have_attribute("href", "#fr-star")
    page.emulate_media(reduced_motion="reduce")
    assert page.locator("#windOpen > span").evaluate("e=>!e.getAnimations().some(a=>a.animationName==='island-float')")
    page.emulate_media(reduced_motion="no-preference")
    page.evaluate("document.documentElement.dataset.motion='off'")
    assert page.locator("#s-home").evaluate("e=>getComputedStyle(e).animationName")=="none"
    page.evaluate("document.documentElement.dataset.motion='lively'; gardenTime='day'; THEME_PREF='light'; applyTheme(); drawAll()")
    expect(page.locator("html")).to_have_attribute("data-theme","light")
    page.evaluate("window.scrollTo(0,0)")
    page.wait_for_timeout(300)
    if os.getenv("FURAI_SCREENSHOT_DIR"):
        page.screenshot(path=os.path.join(os.environ["FURAI_SCREENSHOT_DIR"], "polished-light.png"), animations="disabled")
    assert not errors


def test_telegram_minimize_and_browser_visibility_are_independent(client, admin, mobile):
    from playwright.sync_api import expect

    _settings(client, admin)
    page=mobile
    _stub(page)
    page.add_init_script("""(() => {
      window.__draws=0; window.__fxDraws=0; window.__fakeHidden=false;
      const draw=WebGLRenderingContext.prototype.drawArrays;
      WebGLRenderingContext.prototype.drawArrays=function(...args){
        if(this.canvas.id==="windCanvas")window.__draws++;
        return draw.apply(this,args);
      };
      const clear=CanvasRenderingContext2D.prototype.clearRect;
      CanvasRenderingContext2D.prototype.clearRect=function(...args){
        if(this.canvas.id==="fx")window.__fxDraws++;
        return clear.apply(this,args);
      };
      Object.defineProperty(document,"hidden",{configurable:true,get:()=>window.__fakeHidden});
      Object.defineProperty(document,"visibilityState",{configurable:true,get:()=>window.__fakeHidden?"hidden":"visible"});
      window.__setHidden=value=>{window.__fakeHidden=value;document.dispatchEvent(new Event("visibilitychange"));};
    })()""")
    errors=[]
    page.on("pageerror",lambda e: errors.append(str(e)))
    page.goto("http://shop.test/app?preview=1&lang=ru")
    page.wait_for_function("() => document.documentElement.hasAttribute('data-garden-ready')")
    page.evaluate("""() => {
      gardenAuto="on";gardenTime="night";applyTheme();
      document.documentElement.dataset.effect="snow";startFx();
    }""")
    page.locator("#windOpen").click()
    expect(page.locator("#windScreen")).to_be_visible(timeout=8000)
    page.wait_for_function("() => window.__draws>4 && window.__fxDraws>4")
    page.evaluate("window.__oldScene=windScene")
    # Telegram minimized but document remains visible.
    page.evaluate("__emitTelegram('deactivated')")
    expect(page.locator("body")).to_have_class(re.compile("garden-paused"))
    assert page.evaluate("document.hidden===false")
    expect(page.locator("#windScreen .w-cloud").first).to_have_css("animation-play-state","paused")
    paused=page.evaluate("() => [window.__draws,window.__fxDraws]")
    page.wait_for_timeout(250)
    assert page.evaluate("() => [window.__draws,window.__fxDraws]")==paused
    # Visibility changes while Telegram is still minimized must not resume.
    page.evaluate("__setHidden(true);__setHidden(false)")
    page.wait_for_timeout(200)
    assert page.evaluate("() => [window.__draws,window.__fxDraws]")==paused
    # Activating while an OS switch still hides the page must also not resume.
    page.evaluate("__setHidden(true)")
    page.evaluate("__emitTelegram('activated')")
    page.wait_for_timeout(200)
    assert page.evaluate("() => [window.__draws,window.__fxDraws]")==paused
    page.evaluate("__setHidden(false)")
    page.wait_for_function("n=>window.__draws>n[0] && window.__fxDraws>n[1]",arg=paused)
    expect(page.locator("body")).not_to_have_class(re.compile("garden-paused"))
    assert page.evaluate("__oldScene===windScene")
    expect(page.locator("#windScreen")).to_be_visible()
    # Repeated style updates leave only one seasonal resize listener and loop.
    page.evaluate("startFx();startFx();startFx()")
    page.emulate_media(reduced_motion="reduce")
    page.wait_for_function("() => fxPaint===null")
    before=page.evaluate("window.__draws")
    page.wait_for_timeout(250)
    after=page.evaluate("window.__draws")
    assert after-before<=2
    page.emulate_media(reduced_motion="no-preference")
    page.wait_for_function("n=>window.__draws>n+4",arg=after)
    page.locator("#wEnter").click()
    expect(page.locator("#windScreen")).to_be_hidden()
    assert not errors


def test_furai_long_reviews_keep_close_visible(client, admin, db, mobile):
    from playwright.sync_api import expect
    from app.models import Review, User, now

    _settings(client, admin)
    user=User(tg_id=714031, first_name="Тест", expires_at=now()+86400)
    db.add(user);db.flush()
    db.add_all([Review(user_id=user.id, text=f"Отзыв {i}: тестовая запись.", stars=5,status="published")
                for i in range(18)])
    db.commit()
    _stub(mobile)
    mobile.set_viewport_size({"width":320,"height":620})
    mobile.goto("http://shop.test/app?lang=ru")
    mobile.wait_for_function("() => ME?.tg_id === 714031")
    mobile.locator("#quickRows button[onclick='sheetReviews()']").click()
    expect(mobile.locator("#rvList .review")).to_have_count(12)
    expect(mobile.locator("#sheet .sheet-heading")).to_be_visible()
    mobile.locator("#sheet").evaluate("el=>el.scrollTop=el.scrollHeight")
    expect(mobile.locator("#sheet .sheet-x")).to_be_in_viewport()
    assert mobile.locator("#sheet").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    mobile.locator("#rvMore").click()
    expect(mobile.locator("#rvList .review")).to_have_count(18)
    mobile.locator("#sheet .sheet-x").click()
    expect(mobile.locator("#sheet.on")).to_have_count(0)
