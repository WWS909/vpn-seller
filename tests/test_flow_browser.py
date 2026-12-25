"""Flow shares the store's actual subscription, checkout and location logic."""
import os

import pytest
from test_delivery_browser import mobile  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to run the mobile browser")


def test_flow_editor_can_restore_and_publish(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    errors = []
    page.on("pageerror", lambda event: errors.append(str(event)))
    page.goto("http://shop.test/admin#look")
    page.locator("#loginPass").fill("correct-horse-battery")
    page.locator(".lcard button").click()
    preset = page.locator('#lookPresets button[data-layout="flow"]')
    preset.click(timeout=8000)
    expect(preset).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#artCard")).to_be_hidden()
    page.locator("#lookToggle").click()
    preview = page.frame_locator("#lkFrame")
    expect(preview.locator("#flowValue")).to_be_visible()
    expect(preview.locator("#flowValue")).to_be_enabled()
    preview.locator("#flowValue").press("Enter")
    expect(preview.locator(".flow-figure")).to_contain_text("64")
    page.locator('#pvState [data-v="new"]').click()
    expect(preview.locator("#flowStats")).to_be_hidden()
    page.locator('#pvScheme [data-v="dark"]').click()
    expect(preview.locator("html")).to_have_attribute("data-theme", "dark")
    page.locator('#pvScheme [data-v="light"]').click()
    expect(preview.locator("html")).to_have_attribute("data-theme", "light")
    page.locator("#lookToggle").click()
    page.locator("#undoStyle").click()
    expect(preview.locator("html")).to_have_attribute("data-layout", "classic")
    expect(preview.locator("#flowHome")).to_be_hidden()
    assert client.get("/api/admin/theme", headers=admin).json()["look"]["layout"] == "classic"
    preset.click()
    with page.expect_response(lambda r: r.url.endswith("/settings") and r.request.method == "POST") as saved:
        page.locator("#tbRight button[onclick^='saveLook']").click()
    assert saved.value.ok
    look = client.get("/api/admin/theme", headers=admin).json()["look"]
    assert (look["layout"], look["art"], look["motion"]) == ("flow", "none", "lively")
    assert 'data-layout="flow"' in client.get("/app").text.split("<head>")[0]
    assert not errors


def test_flow_usage_map_and_plans(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    assert client.post("/api/admin/settings", headers=admin, json={
        "layout": "flow", "font": "golos", "theme_preset": "sunset", "motion": "lively", "splash": "0",
    }).is_success
    page.emulate_media(reduced_motion="reduce")
    page.goto("http://shop.test/app?preview=1&lang=ru")
    expect(page.locator("#flowValue")).to_be_visible()
    expect(page.locator("#homeArt")).to_be_hidden()
    assert page.locator("#flowDial").evaluate("el => el.getAnimations({subtree:true}).length") == 0
    page.evaluate("""CFG.servers = [{id:1, country:'NL', name:'Amsterdam'}, {id:2, country:'JP', name:'Tokyo'}];
                     ME.location_ids=[1]; ME.traffic_limit=100*GB; ME.traffic_used=36*GB; drawAll()""")
    expect(page.locator("#flowStats button").first).to_contain_text("2 из 3")
    expect(page.locator("#flowStats button").last).to_contain_text("36 из 100 ГБ")
    expect(page.locator("#flowDial #windOpen")).to_be_visible()
    expect(page.locator(".flow-figure")).to_contain_text("24")
    page.locator("#flowValue").click()
    expect(page.locator(".flow-figure")).to_contain_text("64")
    page.locator("#flowValue").click()
    expect(page.locator(".flow-figure")).to_contain_text("24")
    page.locator("#flowActions .pri").click()
    expect(page.locator("#sheet")).to_be_visible()
    page.evaluate("closeSheet()")
    page.locator("#flowActions .gho").click()
    expect(page.locator("#s-sub .plan-grid .plan.on")).to_be_visible()
    page.locator('button[data-tab="locs"]').click()
    expect(page.locator("#s-locs #regionMap")).to_be_visible()
    expect(page.locator("#regionMap .geo-point")).to_have_count(1)
    page.locator("#geoZoom").click()
    expect(page.locator("#geoZoom")).to_have_attribute("aria-pressed", "true")
    page.locator("#locQ").fill("Tokyo")
    expect(page.locator("#regionMap")).to_be_hidden()
    page.locator("#locQ").fill("")
    page.locator('button[data-tab="home"]').click()
    expect(page.locator("#regionMap")).to_be_hidden()
    page.locator("#flowStats button").first.click()
    expect(page.locator("#flowCapacity .used")).to_have_count(2)


def test_flow_account_states(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    assert client.post("/api/admin/settings", headers=admin, json={
        "layout": "flow", "motion": "off", "splash": "0",
    }).is_success
    page.goto("http://shop.test/app?preview=1&lang=ru")
    expect(page.locator("#flowActions .pri")).to_be_visible()
    for width, lang in [(320, "ru"), (360, "en"), (430, "ru")]:
        page.set_viewport_size({"width": width, "height": 740})
        page.evaluate("l => {LANG=l; applyStaticTexts(); drawAll()}", lang)
        for state in ("new", "soon", "ended", "active"):
            page.evaluate("s => { ME=demoMe(s); drawAll() }", state)
            expect(page.locator("#flowActions .pri")).to_be_visible()
            assert page.locator("#s-home").evaluate("el => el.scrollWidth <= el.clientWidth")
    page.evaluate("ME.expires_at=Date.now()/1000+364.5*86400; drawAll()")
    expect(page.locator(".flow-figure")).to_contain_text("365")
    page.evaluate("ME.traffic_limit=0; drawAll()")
    expect(page.locator("#flowValue")).to_be_disabled()
    page.evaluate("ME.vip=true; drawAll()")
    expect(page.locator(".flow-figure")).to_contain_text("∞")
    expect(page.locator("#flowActions .gho")).to_have_count(0)
    page.evaluate("ME.vip=false; CFG.emergency={stop_sales:true}; drawAll()")
    expect(page.locator("#flowActions .pri")).to_be_visible()
    expect(page.locator("#flowActions .gho")).to_have_count(0)
    page.evaluate("ME.blocked=true; drawAll()")
    expect(page.locator("#flowActions button")).to_have_count(0)
    expect(page.locator("#flowStats")).to_be_hidden()
    page.evaluate("ME=demoMe('ended'); ME.subscription_preparing=true; drawAll()")
    expect(page.locator("#flowHome")).to_be_hidden()
    expect(page.locator("#homePurchaseStatus")).to_be_visible()


def _with_island(client, admin, page, motion="lively"):
    import json

    from conftest import init_data
    from e2e.e2e import STUB

    assert client.post("/api/admin/settings", headers=admin, json={
        "layout": "flow", "splash_kind": "island", "splash": "1", "motion": motion,
        "brand_name": "Island VPN", "theme_mode": "light",
    }).is_success
    page.add_init_script(STUB % {
        "init": json.dumps(init_data(714021)), "user": json.dumps({"id": 714021, "language_code": "ru"}),
        "scheme": '"light"',
    })


def test_island_first_visit_drag_routes_and_back(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _with_island(client, admin, page)
    page.goto("http://shop.test/app")
    dialog = page.locator("#windScreen")
    expect(dialog).to_be_visible(timeout=8000)
    star = page.locator('[data-route="locs"]')
    expect(star).to_be_visible(timeout=12000)
    page.locator("#wLight").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator("#wLight")).to_have_attribute("aria-pressed", "true")
    box = star.bounding_box()
    page.mouse.move(box["x"]+20, box["y"]+20)
    page.mouse.down()
    page.mouse.move(box["x"]+100, box["y"]+18, steps=5)
    page.mouse.up()
    expect(dialog).to_be_visible()
    assert not star.is_visible() or abs(star.bounding_box()["x"] - box["x"]) > 12
    page.locator("#wReplay").click()
    expect(star).to_be_visible(timeout=11000)
    star.click(force=True)
    expect(page.locator("#s-locs")).to_be_visible()
    expect(dialog).to_be_hidden()
    page.locator('[data-tab="home"]').click()
    page.set_viewport_size({"width": 812, "height": 375})
    page.locator("#windOpen").click()
    expect(dialog).to_be_visible()
    expect(dialog.locator("[data-route]:visible")).to_have_count(3)
    # Telegram's collapsed sheet can be short without having room for side controls.
    page.set_viewport_size({"width": 320, "height": 420})
    expect(page.locator("#wEnter")).to_be_in_viewport()
    page.wait_for_function("""() => {
        const box = selector => document.querySelector('#windScreen ' + selector).getBoundingClientRect();
        const top = Math.min(box('.w-orb').top, box('[data-route="sub"]').top);
        return box('.w-title').bottom < top && box('#wEnter').top > innerHeight*.75;
    }""")
    page.evaluate("tg.BackButton.cb()")
    expect(dialog).to_be_hidden()
    page.reload()
    expect(page.locator("#flowActions .pri")).to_be_visible()
    expect(dialog).to_be_hidden()
    assert page.evaluate('sessionStorage.getItem("wind.intro")') == "1"
    assert not errors


def test_island_deep_link_and_reduced_motion(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    urls = []
    page.on("request", lambda req: urls.append(req.url))
    _with_island(client, admin, page)
    page.goto("http://shop.test/app?go=sub")
    expect(page.locator("#s-sub")).to_be_visible()
    expect(page.locator("#windScreen")).to_be_hidden()
    page.evaluate("forgetCheckout()")
    page.emulate_media(reduced_motion="reduce")
    page.goto("http://shop.test/app")
    expect(page.locator("#flowActions .pri")).to_be_visible()
    expect(page.locator("#windScreen")).to_be_hidden()
    assert not any("/assets/island.js" in url for url in urls)
    page.locator("#windOpen").click()
    expect(page.locator('[data-route="sub"]')).to_be_visible()
    page.locator('[data-route="sub"]').click()
    expect(page.locator("#s-sub")).to_be_visible()
    page.locator('[data-tab="home"]').click()
    page.locator("#windOpen").click()
    page.locator('[data-route="devs"]').press("Enter")
    expect(page.locator("#s-devs")).to_be_visible()


def test_island_unavailable_keeps_shop_usable(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    _with_island(client, admin, page)
    page.add_init_script("""const original = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function (type, ...args) {
          return type === "webgl" ? null : original.call(this, type, ...args);
        };""")
    page.goto("http://shop.test/app")
    page.wait_for_function("typeof window.createWindIsland === 'function'")
    expect(page.locator("#windScreen")).to_be_hidden()
    page.locator('[data-tab="locs"]').click()
    expect(page.locator("#s-locs")).to_be_visible()


def test_island_touch_opens_one_destination_only(client, admin, mobile):
    """A touch must not also click the device row underneath the dialog."""
    from playwright.sync_api import expect

    page = mobile
    _with_island(client, admin, page, motion="off")
    page.goto("http://shop.test/app?preview=1&lang=ru")
    page.locator("#windOpen").click()
    expect(page.locator('[data-route="devs"]')).to_be_visible()
    session = page.context.new_cdp_session(page)
    session.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
    session.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 195, "y": 458}]})
    session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    expect(page.locator("#s-devs")).to_be_visible()
    expect(page.locator("#windScreen")).to_be_hidden()
    assert not page.evaluate("sheetOpen()")


def test_island_regular_menu_without_intro(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    _with_island(client, admin, page)
    assert client.post("/api/admin/settings", headers=admin, json={"splash": "0"}).is_success
    assert client.get("/assets/island-views.webp").headers["content-type"] == "image/webp"
    page.goto("http://shop.test/app")
    expect(page.locator("#flowActions .pri")).to_be_visible()
    expect(page.locator("#windScreen")).to_be_hidden()
    assert page.evaluate("typeof window.createWindIsland") == "undefined"
    expect(page.locator("#nav button")).to_have_count(4)
    page.locator("#shoreTheme").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    for tab in ("locs", "devs", "sub", "home"):
        page.locator(f'#nav [data-tab="{tab}"]').click()
        expect(page.locator(f"#s-{tab}")).to_be_visible()
        expect(page.locator(f"#s-{tab} .shore-view")).to_be_visible()
        expect(page.locator("#nav [aria-current=page]")).to_have_attribute("data-tab", tab)
        expect(page.locator("#windScreen")).to_be_hidden()
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator("#flowActions .pri")).to_be_visible()
    page.locator("button[data-aria=profile]").click()
    expect(page.locator("#sheet .me")).to_be_visible()
    page.keyboard.press("Escape")
    page.locator("#flowActions .pri").click()
    expect(page.locator("#sheet")).to_be_visible()
    assert not errors


def test_island_loyalty_preview_does_not_change_account(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    _with_island(client, admin, page, motion="off")
    page.goto("http://shop.test/app?preview=1&lang=ru")
    expect(page.locator("#flowActions .pri")).to_be_visible()
    page.evaluate("""() => {
        const levels=["Start","Bronze","Silver","Gold","Platinum","Diamond"].map(
            (name,i)=>({name,threshold:500*i,percent:i*2}));
        ME.loyalty={level:2,spent:1200,current:levels[2],next:levels[3],levels,currency:CFG.currency};
        drawAll();
    }""")
    for width in (320, 390, 480):
        page.set_viewport_size({"width": width, "height": 764})
        expect(page.locator("#windOpen")).to_have_attribute("data-stage", "2")
        page.locator(".flow-level").click()
        expect(page.locator("#stageTabs button")).to_have_count(6)
        scene = page.locator("#stageScene")
        area = scene.bounding_box()
        x, y = area["x"] + area["width"] * 0.7, area["y"] + area["height"] * 0.5
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x - 92, y, steps=5)
        page.mouse.up()
        expect(scene).to_have_attribute("data-stage", "3")
        expect(page.locator("#windScreen")).to_be_hidden()
        scene.press("ArrowLeft")
        expect(scene).to_have_attribute("data-stage", "2")
        for index in (0, 1, 2, 3, 4, 5):
            page.locator("#stageTabs button").nth(index).click()
            expect(page.locator("#stageScene")).to_have_attribute("data-stage", str(index))
        assert page.locator("#stageTabs").evaluate("el => el.scrollWidth <= el.clientWidth")
        assert page.evaluate("ME.loyalty.current.name") == "Silver"
        assert page.evaluate("ME.loyalty.current.percent") == 4
        page.keyboard.press("Escape")
    assert page.evaluate("gardenStage(1,{levels:[{name:'A'},{name:'B'}]})") == 5
    expect(page.locator(".flow-level")).to_contain_text("Silver")
    page.evaluate("ME.vip = true; drawAll()")
    expect(page.locator("#homeTier .flow-level")).to_contain_text("Silver")
    assert page.locator("#homeTier .s-levelbar i").evaluate("bar => bar.style.width") == "40%"
    page.locator("#homeTier .flow-level").click()
    expect(page.locator("#stageTabs button[aria-pressed=true]")).to_contain_text("Silver")
    page.keyboard.press("Escape")
    page.evaluate("ME.loyalty = null; drawAll()")
    expect(page.locator("#homeTier")).to_be_empty()


def test_island_profile_seasons_and_clock(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    _with_island(client, admin, page, motion="off")
    assert client.post("/api/admin/settings", headers=admin, json={"splash": "0"}).is_success
    for name in ("winter", "spring", "summer", "autumn"):
        assert client.get(f"/assets/garden-{name}.webp").headers["content-type"] == "image/webp"
    assert client.get("/assets/garden-missing.webp").status_code == 404
    page.goto("http://shop.test/app")
    expect(page.locator("#flowActions .pri")).to_be_visible()
    assert page.evaluate("[0,6,13,18,23].map(skyAt)") == ["night", "dawn", "day", "dusk", "night"]
    assert page.evaluate("[11,0,3,6,9].map(seasonAt)") == ["winter", "winter", "spring", "summer", "autumn"]
    assert not page.evaluate("tg.initDataUnsafe.user.photo_url='https://example.com/pic.jpg';gardenAvatar()")
    page.locator("button[data-aria=profile]").click()
    page.locator(".s-settings").click()
    page.locator("[data-scene=autumn]").click()
    page.locator("[data-scene=night]").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.reload()
    expect(page.locator("#flowActions .pri")).to_be_visible()
    expect(page.locator("html")).to_have_attribute("data-season", "autumn")
    expect(page.locator("html")).to_have_attribute("data-sky", "night")
    page.locator("#shoreTheme").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    assert not page.evaluate("localStorage.getItem('kv_island_time')")


def test_island_only_displays_fresh_observations(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    _with_island(client, admin, page, motion="off")
    page.goto("http://shop.test/app?preview=1&lang=ru")
    expect(page.locator("#flowActions .pri")).to_be_visible()
    page.evaluate("""() => {
        const until=Date.now()/1000+200;
        CFG.servers=[
            {id:1,name:"Amsterdam",country:"NL",vpn_verified_until:until,
              load_until:until,load:{share:.61, level:"mid"}},
            {id:2,name:"Tokyo",country:"JP",down:true,vpn_verified_until:until},
            {id:3,name:"Paris",country:"FR",load_until:1,load:{share:.85,level:"high"}}
        ];
        ME.location_ids=[1,2,3];drawAll();go("locs");
    }""")
    expect(page.locator("#locList .s-status[data-health=up]")).to_have_count(1)
    expect(page.locator("#locList .s-status[data-health=down]")).to_have_count(1)
    expect(page.locator("#locList .s-usage")).to_have_text("61%")
    expect(page.locator(".geo-point[data-region=NL]")).to_have_attribute("data-health", "up")
    page.evaluate("CFG.servers[0].vpn_verified_until=1;CFG.servers[0].load_until=1;gardenTick()")
    expect(page.locator(".geo-point[data-region=NL]")).to_have_attribute("data-health", "unknown")
    expect(page.locator("#locList .s-usage")).to_have_count(0)
    page.locator("#nav [data-tab=sub]").click()
    page.locator("#subBody .plan").last.click()
    expect(page.locator(".s-checkout #payBtn")).to_be_visible()
    assert page.locator(".s-checkout .total b").inner_text() == page.evaluate("money(shownTerms.amount)")
    assert page.evaluate("$('payBtn').getBoundingClientRect().bottom <= $('nav').getBoundingClientRect().top")
    page.evaluate("CFG.servers=[];drawAll()")
    expect(page.locator("#payBtn")).to_be_disabled()


def test_island_tilt_requires_permission_and_resets(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    _with_island(client, admin, page)
    page.add_init_script("""window.DeviceOrientationEvent=class extends Event {
        static async requestPermission(){ return window.tiltPermission || "denied"; }
    }""")
    assert client.post("/api/admin/settings", headers=admin, json={"splash": "0"}).is_success
    page.goto("http://shop.test/app")
    expect(page.locator("#flowActions .pri")).to_be_visible()
    page.locator("button[data-aria=profile]").click()
    page.locator(".s-settings").click()
    switch = page.locator("#gardenTilt")
    switch.click()
    expect(switch).to_have_attribute("aria-pressed", "false")
    page.evaluate("window.tiltPermission='granted'")
    switch.click()
    expect(switch).to_have_attribute("aria-pressed", "true")
    page.keyboard.press("Escape")
    page.evaluate("window.dispatchEvent(Object.assign(new Event('deviceorientation'),{gamma:29,beta:30}))")
    assert page.locator("#windOpen").evaluate("el => el.style.getPropertyValue('--tx')") == "8.0px"
    page.reload()
    expect(page.locator("#flowActions .pri")).to_be_visible()
    assert not page.evaluate("gardenTilt")


def test_island_pinch_to_drag_stays_in_scene(client, admin, mobile):
    from playwright.sync_api import expect

    page=mobile
    errors=[]
    page.on("pageerror", lambda e: errors.append(str(e)))
    _with_island(client, admin, page)
    page.goto("http://shop.test/app?preview=1&lang=ru")
    page.locator("#windOpen").click()
    expect(page.locator("#windScreen")).to_be_visible()
    expect(page.locator("#wEnter")).to_be_visible()
    session=page.context.new_cdp_session(page)
    session.send("Emulation.setTouchEmulationEnabled", {"enabled":True})
    def touch(kind, points):
        session.send("Input.dispatchTouchEvent", {"type":kind, "touchPoints":[
            {"id":i,"x":x,"y":y} for i,x,y in points]})
    touch("touchStart",[(1,145,410),(2,240,410)])
    touch("touchMove",[(1,100,410),(2,288,410)])
    touch("touchEnd",[(1,100,410)])
    touch("touchMove",[(1,127,418)])
    touch("touchEnd",[])
    expect(page.locator("#windScreen")).to_be_visible()
    page.locator("#wReplay").click()
    expect(page.locator('[data-route="locs"]')).to_be_visible()
    page.locator('[data-route="locs"]').press("Enter")
    expect(page.locator("#s-locs")).to_be_visible()
    expect(page.locator("#windScreen")).to_be_hidden()
    assert not errors
