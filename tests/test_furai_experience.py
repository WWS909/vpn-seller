"""End-to-end checks for the island and navigation to FURAI. Local shop and synthetic data only."""
import os

import pytest

from conftest import tg
from test_android_links import furai  # noqa: F401
from test_delivery_browser import mobile  # noqa: F401
from test_mobile_account_browser import open_shop, shot
from test_mobile_auth import _active_user, _bearer, mobile as android  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for Mini App tests")


def island(p, client, admin, **options):
    open_shop(p, client, admin, section="home", scheme="dark", **options)
    p.evaluate("""() => {
      ME=demoMe("active");
      const end=observationTime()+300;
      Object.assign(ME,{vip:false,traffic_limit:100*GB,traffic_used:36*GB,first_import_at:0,
        location_ids:[1,2,3,4,5],loyalty:null,has_subscription:true});
      CFG.servers=[
        {id:1,country:"JP",name:"Токио",load:{level:"low",share:.24},load_until:end,vpn_verified_until:end},
        {id:2,country:"NL",name:"Амстердам",load:{level:"mid",share:.55},load_until:end,vpn_verified_until:end},
        {id:3,country:"FI",name:"Хельсинки",down:true,incident:true,alternate:"Токио",load:{level:"low",share:0}},
        {id:4,country:"DE",name:"Берлин",load:{level:"high",share:.91},load_until:end,vpn_verified_until:end},
        {id:5,country:"US",name:"Нью-Йорк",load:{level:"low",share:.04},load_until:1},
        {id:6,country:"FR",name:"Hidden",load:{level:"low",share:0},vpn_verified_until:end},
      ];
      drawAll();
    }""")


def test_native_setup_is_explicit_and_token_free(client, admin, mobile, furai, db):
    from playwright.sync_api import expect
    assert client.get("/api/app/me", headers=tg(7301)).is_success
    user = _active_user(db)
    db.commit()
    p = mobile
    open_shop(p, client, admin, section="connect", scheme="dark")
    expect(p.locator("#furaiOpen")).to_be_visible()
    expect(p.locator("#importPrivacy")).to_be_hidden()
    assert user.sub_token not in p.locator("#sheet").inner_html()
    assert not p.evaluate("window.__opened.length")
    shot(p, "mini-furai")
    p.locator("#furaiOpen").click()
    assert p.evaluate("window.__opened.at(-1)") == "https://furai.cfd/android/open/home"
    p.locator("#connBody .app-pick").get_by_text("Happ", exact=True).click()
    expect(p.locator("#importPrivacy")).to_be_visible()
    expect(p.locator("#furaiOpen")).to_have_count(0)
    p.locator("#connBody .os-pick").get_by_text("iPhone").click()
    expect(p.locator("#connBody .app-pick")).not_to_contain_text("FURAI")
    p.locator("#cnTv").click()
    expect(p.locator("#qrBox svg")).to_be_visible()
    p.keyboard.press("Escape")
    assert user.sub_token not in p.locator("#sheet").inner_html()


def test_live_comparison_ignores_stale_and_hidden_servers(client, admin, mobile, furai):
    from playwright.sync_api import expect
    p = mobile
    errors = []
    p.on("pageerror", lambda exc: errors.append(str(exc)))
    island(p, client, admin)
    shot(p, "mini-overview")
    p.locator("#flowNetwork").click()
    expect(p.locator("#locList .loc")).to_have_count(5)
    p.locator("#locQ").fill("japan Ток")
    expect(p.locator("#locList .loc")).to_have_count(1)
    p.locator("#locClear").click()
    shot(p, "mini-atlas")
    p.locator("#geoToggle").click()
    expect(p.locator("#geoMap")).to_be_hidden()
    p.locator("#locList .loc-star").first.click()
    expect(p.locator("#locFilters [data-filter=fav]")).to_contain_text("1")
    expect(p.locator("#geoToggle")).to_have_attribute("aria-expanded", "false")
    shot(p, "mini-compact")
    p.locator("#locCompare").click()
    expect(p.locator(".net-row")).to_have_count(5)
    expect(p.locator(".net-row").first).to_contain_text("Токио")
    expect(p.locator(".net-row").first).to_contain_text("24%")
    expect(p.locator("#compare-5")).to_contain_text("—")
    expect(p.locator("#compare-3")).to_contain_text("Сбой")
    expect(p.locator("#locPanel")).not_to_contain_text("Hidden")
    shot(p, "mini-compare")
    p.locator("#compare-3").click()
    expect(p.locator(".replacement")).to_have_count(3)
    expect(p.locator("#altLocation")).to_contain_text("Рекомендован")
    expect(p.locator(".replacements")).not_to_contain_text("Нью-Йорк")
    shot(p, "mini-recovery")
    p.locator("#altLocation").click()
    expect(p.locator("#locPanelTitle")).to_have_text("Токио")
    expect(p.locator("#placeStar")).to_have_attribute("aria-pressed", "true")
    p.locator("#placeStar").click()
    expect(p.locator("#placeStar")).to_have_attribute("aria-pressed", "false")
    expect(p.locator("#locList [data-server='1']")).to_have_attribute("aria-pressed", "false")
    p.locator("#placeStar").click()
    expect(p.locator("#locFilters [data-filter=fav]")).to_contain_text("1")
    p.locator("#locationOpen").click()
    assert p.evaluate("window.__opened.at(-1)") == "https://furai.cfd/android/open/servers?country=JP"
    shot(p, "mini-location")
    p.evaluate("CFG.servers[0].vpn_verified_until=1; CFG.servers[0].load_until=1; gardenTick()")
    expect(p.locator("#locPanel")).to_contain_text("Нет данных")
    expect(p.locator("#locPanel")).not_to_contain_text("24%")
    p.keyboard.press("Escape")
    expect(p.locator(".net-row").first).to_contain_text("Амстердам")
    p.keyboard.press("Escape")
    p.evaluate("openFurai('servers','FR');openFurai('login');openFurai('home','JP')")
    assert p.evaluate("window.__opened.length") == 1
    assert not errors


def test_location_bounds_and_escape(client, admin, mobile):
    from playwright.sync_api import expect
    p = mobile
    island(p, client, admin, lang="en")
    p.evaluate("""CFG.servers[0].name='<img src=x>'+'X'.repeat(70);go('locs')""")
    for width in [320, 360, 430]:
        p.set_viewport_size({"width":width,"height":690})
        assert p.locator("#s-locs").evaluate("el=>el.scrollWidth<=el.clientWidth")
        p.locator("#locCompare").click()
        expect(p.locator("#locPanel img")).to_have_count(0)
        assert p.locator("#sheet").evaluate("el=>el.scrollWidth<=el.clientWidth")
        p.locator("#compare-1").click()
        expect(p.locator("#locationOpen")).to_have_count(0)
        expect(p.locator("#locPanelTitle")).to_contain_text("<img")
        assert p.locator("#sheet").evaluate("el=>el.scrollWidth<=el.clientWidth")
        p.keyboard.press("Escape")
        p.keyboard.press("Escape")


def test_traffic_and_native_history_are_distinct(client, admin, mobile, furai):
    from playwright.sync_api import expect
    p = mobile
    island(p, client, admin)
    p.evaluate("CFG.traffic_packs=[{gb:25,price:19}];drawAll()")
    p.locator("#flowStats button").last.click()
    expect(p.locator(".usage-total strong")).to_contain_text("64 ГБ")
    expect(p.locator(".usage-gauge b")).to_have_text("36%")
    expect(p.locator(".flow-report")).to_contain_text("36 ГБ")
    shot(p, "mini-traffic")
    p.locator("#usageAndroid").click()
    assert p.evaluate("window.__opened.at(-1)") == "https://furai.cfd/android/open/traffic"
    p.locator("#usagePacks").click()
    expect(p.locator("#sheet .rows")).to_contain_text("25")
    p.evaluate("ME.traffic_used=100*GB-512*1024;flowUsage()")
    expect(p.locator(".usage-gauge b")).to_have_text(">99%")
    expect(p.locator(".usage-total strong")).to_have_text("512 КБ")
    expect(p.locator(".usage-warn")).to_be_visible()
    p.evaluate("ME.traffic_used=101*GB;flowUsage()")
    expect(p.locator(".usage-total strong")).to_have_text("0 ГБ")
    expect(p.locator(".usage-gauge b")).to_have_text("100%")
    p.evaluate("ME.traffic_limit=0;flowUsage()")
    expect(p.locator("#usagePacks")).to_have_count(0)
    expect(p.locator(".usage-gauge b")).to_have_text("∞")
    p.set_viewport_size({"width":320,"height":580})
    assert p.locator("#sheet").evaluate("el=>el.scrollWidth<=el.clientWidth")


def test_refresh_joins_in_flight_and_expiry_clears_private_content(client, admin, mobile, db):
    from playwright.sync_api import expect
    p = mobile
    errors = []
    p.on("pageerror", lambda exc: errors.append(str(exc)))
    assert client.get("/api/app/me", headers=tg(7301)).is_success
    user = _active_user(db)
    open_shop(p, client, admin, section="connect")
    p.locator("#cnTv").click()
    expect(p.locator("#qrBox")).to_be_visible()
    p.evaluate("""() => {
      window.origCall = API.call.bind(API);
      window.profileCalls=0;
      API.call=async function(path,options){
        if(path==="/api/app/me"){
          ++profileCalls;
          if(profileCalls===1)await new Promise(done=>window.finish=done);
        }
        return origCall(path,options);
      };
      const running=loadAll();
      window.joined=loadAll()===running;
      window.both=Promise.all([reload(),reload()]);
    }""")
    assert p.evaluate("window.joined && profileCalls===1")
    p.evaluate("finish();both")
    assert p.evaluate("profileCalls===2 && API.live")
    p.evaluate("""() => {
        API.call=async path=>path==='/api/app/me'?{}:{...CFG,brand:'Broken'};
        return loadAll();
    }""")
    expect(p.locator("#banner")).to_contain_text("Не удалось обновить")
    assert p.evaluate("ME.has_subscription && CFG.brand!=='Broken' && !API.live")
    p.evaluate("API.call=origCall;window.dispatchEvent(new Event('online'))")
    p.wait_for_function("API.live && !loading")
    expect(p.locator("#banner")).to_be_hidden()
    p.evaluate("""() => {
      API.call=async path=>{
        if(path==="/api/app/me")throw Object.assign(Error('session expired'),{status:401});
        return origCall(path);
      };
      return loadAll();
    }""")
    expect(p.locator("#banner")).to_contain_text("Сеанс истёк")
    assert p.evaluate("!ME && !sheetOpen() && !API.live")
    assert user.sub_token not in p.locator("body").inner_html()
    assert not errors


@pytest.mark.parametrize("config_first", [True, False])
def test_expired_profile_wins_over_unavailable_config(client, admin, mobile, db, config_first):
    """The public configuration and the authenticated profile can fail in either order."""
    from playwright.sync_api import expect
    p = mobile
    assert client.get("/api/app/me", headers=tg(7301)).is_success
    user = _active_user(db)
    open_shop(p, client, admin, section="connect")
    p.locator("#cnTv").click()
    expect(p.locator("#qrBox")).to_be_visible()
    p.evaluate("""configFirst => {
        if(configFirst) {
          closeSheet();
          // A hidden payment or account sheet can still contain private details after closing.
          $("sheet").textContent="test-account-marker";
        }
        API.call=async path=>{
          const account=path==="/api/app/me";
          if(account===configFirst)await new Promise(resolve=>window.releaseResponse=resolve);
          throw Object.assign(Error("unavailable"),{status:account?403:503});
        };
        window.pendingLoad=loadAll();
    }""", config_first)
    if not config_first:
        expect(p.locator("#banner")).to_contain_text("Сеанс истёк", timeout=3000)
        assert p.evaluate("!ME && !sheetOpen()")
    p.evaluate("releaseResponse(); pendingLoad")
    expect(p.locator("#banner")).to_contain_text("Сеанс истёк")
    assert p.evaluate("!ME && !API.live && !sheetOpen()")
    expect(p.locator("#sheet")).to_be_empty()
    assert user.sub_token not in p.locator("body").inner_html()


def test_replacement_picks_the_right_country_when_names_collide(client, admin, mobile, furai):
    from playwright.sync_api import expect
    p = mobile
    island(p, client, admin)
    p.evaluate("""() => {
        CFG.servers[1].name="Токио";
        CFG.servers[2].alternate_id=2;
        go("locs");
    }""")
    p.locator("#locQ").fill("Хельсинки")
    p.locator("[data-info='3']").click()
    expect(p.locator("#altLocation")).to_have_attribute("data-replacement", "2")
    expect(p.locator("#altLocation")).to_contain_text("Нидерланды")
    p.locator("#altLocation").click()
    expect(p.locator(".place-card")).to_contain_text("Нидерланды")
    assert not p.evaluate("__opened.length")
    p.locator("#locationOpen").click()
    assert p.evaluate("__opened.at(-1)") == "https://furai.cfd/android/open/servers?country=NL"
    p.locator("#locToOptions").click()
    expect(p.locator("#altLocation")).to_be_focused()
    p.evaluate("delete CFG.servers[2].alternate_id; gardenTick()")
    expect(p.locator(".replacements")).not_to_contain_text("Рекомендован")
    expect(p.locator("#altLocation")).to_have_attribute("data-replacement", "1")
    expect(p.locator("[data-replacement='2']")).to_be_focused()
    p.evaluate("CFG.servers[2].alternate_id=6; CFG.servers[2].alternate='Hidden'; gardenTick()")
    expect(p.locator("#locList")).not_to_contain_text("Hidden")
    expect(p.locator("#locPanel")).not_to_contain_text("Hidden")
    p.locator("#altLocation").click()
    p.keyboard.press("Escape")
    expect(p.locator("#altLocation")).to_be_focused()
    p.keyboard.press("Escape")
    expect(p.locator("#locQ")).to_have_value("Хельсинки")
    expect(p.locator("#locList .loc")).to_have_count(1)


def test_alternatives_recheck_the_plan_and_availability_before_navigation(client, admin, mobile, furai):
    from playwright.sync_api import expect
    p = mobile
    island(p, client, admin, lang="en")
    p.evaluate("""() => {
      const [jp,nl,fi,de]=CFG.servers;
      Object.assign(fi,{incident:false,down:false,maintenance_from:1,maintenance_until:observationTime()+300});
      de.country="FI";
      nl.name="<img src=x>"+"X".repeat(80);
      nl.load_until=1;
      favourites.add(nl.id);
      go("locs");
    }""")
    p.locator("[data-info='3']").click()
    expect(p.locator("#altLocation")).to_contain_text("Same country")
    expect(p.locator(".replacement").nth(1)).to_contain_text("Favourite")
    expect(p.locator(".replacement").nth(1)).to_contain_text("—")
    expect(p.locator(".replacement img")).to_have_count(0)
    for width in (320, 390, 540):
        p.set_viewport_size({"width": width, "height": 740})
        assert p.locator("#sheet").evaluate("el=>el.scrollWidth<=el.clientWidth")
    p.evaluate("CFG.servers[3].vpn_verified_until=1; $('altLocation').click()")
    expect(p.locator("#locPanelTitle")).to_have_text("Хельсинки")
    expect(p.locator(".replacement")).to_have_count(2)
    p.evaluate("""() => {
        CFG.servers[1].bypass=true;
        ME.location_ids=[2,3,4,5];
        gardenTick();
    }""")
    expect(p.locator("#allLocations")).to_be_visible()
    expect(p.locator(".replacement")).to_have_count(0)
    p.evaluate("delete ME.location_ids; gardenTick()")
    expect(p.locator(".replacement")).to_have_count(0)
    p.evaluate("ME.location_ids='1,2,3'; gardenTick()")
    expect(p.locator("#altLocation")).to_have_count(0)
    p.evaluate("ME.location_ids=null; gardenTick()")
    expect(p.locator(".replacement")).to_have_count(2)
    for field in ("blocked", "traffic_blocked", "subscription_preparing", "tg_only_until"):
        p.evaluate("key=>{ ME[key]=1; gardenTick(); }", field)
        expect(p.locator(".replacement")).to_have_count(0)
        p.evaluate("key=>{ delete ME[key]; gardenTick(); }", field)
    p.evaluate("API.live=false;gardenTick()")
    expect(p.locator(".replacement")).to_have_count(0)
    p.evaluate("API.live=true;ME.traffic_used=ME.traffic_limit;gardenTick()")
    expect(p.locator(".replacement")).to_have_count(0)
    p.evaluate("ME.traffic_used=0;gardenTick()")
    p.locator("[data-replacement='1']").click()
    p.evaluate("ME.expires_at=1;$('locationOpen').click()")
    expect(p.locator("#locationOpen")).to_have_count(0)
    assert not p.evaluate("__opened.length")
    p.keyboard.press("Escape")
    expect(p.locator(".replacement")).to_have_count(0)


def test_diagnostics_can_clear_old_filters_and_find_verified_locations(client, admin, mobile):
    from playwright.sync_api import expect
    p = mobile
    island(p, client, admin)
    p.evaluate("geoSelection='FI';locFilter='fav';$('locQ').value='Хельсинки';connectionHelp()")
    expect(p.locator("#diagRecovery")).to_be_visible()
    expect(p.locator(".diag-list>div").last).to_have_attribute("data-state", "warn")
    p.evaluate("CFG.servers[2].incident=CFG.servers[2].down=false;gardenTick()")
    expect(p.locator("#diagRecovery")).to_have_count(0)
    expect(p.locator(".diag-list>div").last).to_have_attribute("data-state", "up")
    p.evaluate("CFG.servers[2].down=true;gardenTick()")
    p.locator("#diagRecovery").click()
    expect(p.locator("#locFilters [data-filter=verified]")).to_be_focused()
    expect(p.locator("#locQ")).to_have_value("")
    expect(p.locator("#locList .loc")).to_have_count(3)
    expect(p.locator("#locList")).not_to_contain_text("Hidden")
    assert not p.evaluate("__opened.length")


def test_diagnostics_report_can_be_reviewed_before_opening_support(client, admin, mobile, furai):
    from playwright.sync_api import expect
    p = mobile
    island(p, client, admin)
    p.evaluate("""Object.assign(ME,{first_import_at:1734259200,last_settings_at:1734262800,
                sub_url:'https://shop.test/sub/never-share',device_limit:2});drawAll()""")
    p.locator("#quickRows").get_by_text("Диагностика", exact=True).click()
    expect(p.locator(".diag-list")).to_contain_text("Проверено 3 / 5")
    expect(p.locator(".diag-list")).to_contain_text("Все места заняты")
    expect(p.locator("#sendConnectionReport")).to_be_visible()
    shot(p, "mini-diagnostics")
    p.locator(".diag-report summary").click()
    text = p.locator(".diag-report p").text_content()
    assert "never-share" not in text and "Hidden" not in text and "FURAI VPN" in text
    p.evaluate("CFG.servers[0].vpn_verified_until=0;gardenTick()")
    expect(p.locator(".diag-report p")).to_be_visible()
    expect(p.locator(".diag-list")).to_contain_text("Проверено 2 / 5")
    preview = p.locator(".diag-report p").text_content()
    p.locator("#sendConnectionReport").click()
    expect(p.locator("#chatIn")).to_have_value(preview)
    assert p.locator("#chatBox").text_content().find(preview) < 0


def test_small_remaining_quota_and_incorrect_phone_clock(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin)
    p.evaluate("""() => {
      const now=Date.now();
      serverClock={epoch:now/1000,mark:performance.now()};
      Date.now=()=>now+90*86400000;
      ME.traffic_used=ME.traffic_limit-512*1024;
      drawAll();
    }""")
    expect(p.locator(".flow-figure")).to_contain_text("24")
    expect(p.locator("#flowStats")).to_contain_text("Осталось 512 КБ")
    p.locator("#flowValue").click()
    expect(p.locator(".flow-figure")).to_contain_text("512 КБ")
    expect(p.locator(".flow-until")).to_contain_text("из 100 ГБ")
    p.set_viewport_size({"width": 320, "height": 640})
    for value, text in [(1, "1 Б"), (1048576, "1 МБ"), (1536, "1,5 КБ")]:
        p.evaluate("v=>{ME.traffic_used=ME.traffic_limit-v;drawFlow()}", value)
        expect(p.locator(".flow-figure")).to_contain_text(text)
        assert p.locator("#flowStats").evaluate("e=>e.scrollWidth<=e.clientWidth")


def test_device_order_details_rename_remove_and_restore(client, admin, mobile, db):
    from playwright.sync_api import expect
    from app.models import Device, now

    p = mobile
    errors = []
    p.on("pageerror", lambda exc: errors.append(str(exc)))
    assert client.get("/api/app/me", headers=tg(7301)).is_success
    user = _active_user(db, limit=4)
    for i, (model, os_name, client_name) in enumerate([
        ("Pixel 10", "Android", "FURAI"), ("Pixel 9", "Android", "FURAI"),
        ("MacBook Air", "macOS", "Happ"), ("TV", "Android", "Happ"),
    ]):
        db.add(Device(user_id=user.id, model=model, hwid=f"hidden-device-{i}", os=os_name,
                      first_seen=now()-86400*30, last_seen=now()-100-i*86400, last_import_at=now()-100-i*86400,
                      user_agent=client_name + "/3"))
    db.commit()
    open_shop(p, client, admin, scheme="dark")
    expect(p.locator("#devLead")).to_contain_text("Все места заняты")
    names = p.locator("#devList .device-name b:visible")
    expect(names.first).to_have_text("Pixel 10")
    p.locator("#devSort").select_option("oldest")
    expect(names.first).to_have_text("TV")
    p.locator("#devQ").fill("furai   PIXel")
    expect(p.locator("#devCount")).to_have_text("2 из 4")
    expect(names).to_have_text(["Pixel 9", "Pixel 10"])
    p.locator("#devClear").click()
    p.locator("#devSort").select_option("name")
    expect(names).to_have_text(["MacBook Air", "Pixel 9", "Pixel 10", "TV"])
    shot(p, "mini-device-order")
    names.nth(1).click()
    expect(p.locator("#deviceDetails")).to_contain_text("Настройки получены")
    expect(p.locator("#sheet")).not_to_contain_text("hidden-device")
    shot(p, "mini-device-details")
    text = "Мой 'телефон' <img src=x>"
    p.locator("#deviceNameInput").fill(text)
    p.locator("#deviceNameForm button[type=submit]").click()
    expect(p.locator("#devList")).to_contain_text(text)
    expect(p.locator("#devList img")).to_have_count(0)
    p.set_viewport_size({"width": 320, "height": 580})
    p.locator("#devSort").select_option("oldest")
    assert p.locator("#s-devs").evaluate("e=>e.scrollWidth<=e.clientWidth")
    p.locator("#devList .row").filter(has_text=text).locator(".x").click()
    expect(p.locator("#devRemoved")).to_contain_text(text)
    expect(p.locator("#devFilter")).to_be_hidden()
    expect(p.locator("#devLead")).not_to_contain_text("Все места заняты")
    p.locator("#devRemoved button.btn").click()
    expect(p.locator("#devList")).to_contain_text(text)
    expect(p.locator("#devSort")).to_have_value("oldest")
    p.locator("#devList .device-name").filter(has_text=text).click()
    p.locator("#defaultName").click()
    expect(p.locator("#deviceNameInput")).to_have_value("")
    p.locator("#deviceNameForm button[type=submit]").click()
    expect(p.locator("#devList")).to_contain_text("Pixel 9")
    db.expire_all()
    saved = db.query(Device).filter_by(hwid="hidden-device-1").one()
    assert not saved.nickname and not saved.blocked
    assert not errors


def test_home_favourites_compare_only_saved_available_locations(client, admin, mobile, furai):
    from playwright.sync_api import expect
    p = mobile
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    island(p, client, admin)
    expect(p.locator("#flowSaved")).to_be_hidden()
    p.locator("#flowNetwork").click()
    for sid in [3, 1, 2]:
        p.locator(f"#locList [data-server='{sid}']").click()
    p.locator("#locQ").fill("Хельсинки")
    p.locator("#nav [data-tab=home]").click()
    expect(p.locator("#savedAll")).to_contain_text("3")
    expect(p.locator(".saved-pick")).to_have_count(2)
    expect(p.locator(".saved-pick").first).to_contain_text("Амстердам")
    expect(p.locator("#saved-1")).to_have_attribute("data-health", "up")
    shot(p, "mini-saved")
    p.locator("#savedCompare").click()
    expect(p.locator("#locPanelTitle")).to_have_text("Сравнить избранные")
    expect(p.locator(".net-row")).to_have_count(3)
    expect(p.locator(".net-row").first).to_contain_text("Токио")
    expect(p.locator("#compare-3")).to_contain_text("Сбой")
    p.locator("#compare-3").click()
    p.locator("#altLocation").click()
    expect(p.locator("#locPanelTitle")).to_have_text("Токио")
    assert p.evaluate("__opened.length") == 0
    p.locator("#locationOpen").click()
    assert p.evaluate("__opened.at(-1)") == "https://furai.cfd/android/open/servers?country=JP"
    p.locator("#placeStar").click()
    p.keyboard.press("Escape")
    expect(p.locator(".net-row")).to_have_count(2)
    expect(p.locator("#compare-1")).to_have_count(0)
    p.keyboard.press("Escape")
    expect(p.locator("#savedCompare")).to_be_focused()
    p.locator("#savedAll").click()
    expect(p.locator("#locQ")).to_have_value("")
    expect(p.locator("#locFilters [data-filter=fav]")).to_have_attribute("aria-pressed", "true")
    expect(p.locator("#locList .loc")).to_have_count(2)
    p.locator("#nav [data-tab=home]").click()
    p.evaluate("ME.location_ids=[2,4,5];drawAll()")
    expect(p.locator("#savedCompare")).to_have_count(0)
    expect(p.locator("#saved-3")).to_have_count(0)
    p.locator("#saved-2").click()
    p.locator("#placeStar").click()
    p.keyboard.press("Escape")
    expect(p.locator("#flowSaved")).to_be_hidden()
    expect(p.locator("#flowNetwork")).to_be_focused()
    assert not errors


def test_home_favourites_respond_to_access_health_and_layout(client, admin, mobile):
    from playwright.sync_api import expect
    p = mobile
    island(p, client, admin, lang="en")
    p.evaluate("""() => {
      CFG.servers[0].name='<img src=x>'+'X'.repeat(80);
      CFG.servers[2].alternate='';
      favourites.add(6); favourites.add(1); favourites.add(3);
      drawAll();
    }""")
    expect(p.locator("#savedAll")).to_contain_text("2")
    expect(p.locator("#flowSaved img")).to_have_count(0)
    expect(p.locator("#flowSaved")).not_to_contain_text("Hidden")
    for width in (320, 390, 550):
        p.set_viewport_size({"width": width, "height": 700})
        assert p.locator("#s-home").evaluate("el=>el.scrollWidth<=el.clientWidth")
    p.locator("#saved-1").focus()
    p.evaluate("CFG.servers[0].vpn_verified_until=1;CFG.servers[0].load_until=1;gardenTick()")
    expect(p.locator("#saved-1")).to_be_focused()
    expect(p.locator("#saved-1")).to_contain_text("Unknown")
    assert "24%" not in p.locator("#saved-1").get_attribute("aria-label")
    p.locator("#saved-3").click()
    p.locator("#allLocations").click()
    expect(p.locator("#s-locs")).to_be_visible()
    expect(p.locator("#locList .loc")).to_have_count(5)
    p.evaluate("go('home')")
    for field in ("blocked", "traffic_blocked"):
        p.locator("#savedCompare").click()
        expect(p.locator("#locPanel")).to_be_visible()
        p.evaluate("field=>{ME[field]=true;drawAll()}", field)
        expect(p.locator("#locPanel")).to_have_count(0)
        assert p.evaluate("!sheetOpen()")
        expect(p.locator("#flowSaved")).to_be_hidden()
        p.evaluate("field=>{ME[field]=false;drawAll()}", field)
        expect(p.locator("#saved-3")).to_be_visible()
    p.evaluate("document.documentElement.dataset.homeLocations='0';drawAll()")
    expect(p.locator("#flowSaved")).to_be_hidden()


def test_location_favourites_stay_with_one_telegram_profile(client, admin, mobile):
    from playwright.sync_api import expect
    p = mobile
    p.add_init_script("""localStorage.setItem("kv_locations",'[1,"bad",0.2]')""")
    island(p, client, admin)
    # The island fixture shows a synthetic owner 1 after the signed session 7301.
    assert p.evaluate("localStorage.getItem('kv_locations')") is None
    assert p.evaluate("localStorage.getItem('kv_locations.7301')") == "[1]"
    expect(p.locator("#flowSaved")).to_be_hidden()
    p.evaluate("ME.tg_id=7301;drawAll()")
    expect(p.locator("#saved-1")).to_be_visible()
    p.locator("#saved-1").click()
    p.evaluate("ME.tg_id=7302;drawAll()")
    assert p.evaluate("!sheetOpen() && !$('locPanel') && favourites.size===0")
    expect(p.locator("#flowSaved")).to_be_hidden()
    p.locator("#flowNetwork").click()
    p.locator("#locList [data-server='2']").click()
    assert p.evaluate("localStorage.getItem('kv_locations.7302')") == "[2]"
    p.evaluate("ME.tg_id=7301;drawAll();go('home')")
    expect(p.locator("#saved-1")).to_be_visible()
    expect(p.locator("#saved-2")).to_have_count(0)
    p.evaluate("ME=null;drawAll()")
    assert p.evaluate("favourites.size===0 && !$('flowSaved').children.length")


def test_location_search_accepts_mixed_keyboard_layouts_without_changing_filters(client, admin, mobile):
    from playwright.sync_api import expect
    p = mobile
    island(p, client, admin)
    p.locator("#flowNetwork").click()
    search, rows = p.locator("#locQ"), p.locator("#locList .loc")
    for query in ("NJRBJ JP", "zgjybz Ток", "ОФЗФТ Токио", "japan njrbj", "япония"):
        search.fill(query)
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text("Токио")
        expect(search).to_have_value(query)
    search.fill("njrbj NL")
    expect(rows).to_have_count(0)
    search.fill("njr")
    expect(rows).to_have_count(0)
    search.fill("njrbj")
    p.locator("#locList [data-server='1']").click()
    p.locator("#locFilters [data-filter=fav]").click()
    search.fill("uthvfybz")
    expect(rows).to_have_count(0)
    search.fill("njrbj")
    expect(rows).to_have_count(1)
    expect(p.locator("#locFilters [data-filter=fav]")).to_have_attribute("aria-pressed", "true")


def test_returning_from_furai_checks_the_same_import_once(client, admin, mobile, furai, db, monkeypatch, android):
    from playwright.sync_api import expect
    from app import access
    from app.models import now

    assert client.get("/api/app/me", headers=tg(7301)).is_success
    user = _active_user(db)
    user.first_import_at = user.last_settings_at = now() - 3600
    db.commit()
    monkeypatch.setattr(access, "collect_links", lambda *args, **kw: ["vless://example"])
    p = mobile
    open_shop(p, client, admin, section="connect", scheme="dark")
    current = p.locator("#setupTrack [aria-current=step]")
    expect(current).to_have_text("Приложение")
    expect(p.locator("#importFollowup")).to_be_hidden()
    p.locator("#furaiOpen").click()
    expect(current).to_have_text("Настройки")
    p.evaluate("""() => {
        window.loads=0;
        const call=API.call.bind(API);
        API.call=(path,opts)=>{if(path==='/api/app/me')loads++;return call(path,opts)};
        lastSync=Date.now();
        window.dispatchEvent(new Event('focus'));
    }""")
    assert p.evaluate("loads") == 0
    p.evaluate("""() => {
        window.dispatchEvent(new Event('blur'));
    }""")
    # The clock on the phone is irrelevant. An actual response with keys advances the server stamp.
    pair, _ = android.login(device_name="FURAI Android · Pixel 9")
    assert client.get("/api/mobile/subscription", headers=_bearer(pair)).is_success
    p.evaluate("""() => {
        lastSync=Date.now();
        window.dispatchEvent(new Event('focus'));
        __emitTelegram("activated");
        window.dispatchEvent(new Event('focus'));
    }""")
    expect(current).to_have_text("Проверка")
    expect(p.locator("#importState")).to_contain_text("Pixel 9")
    expect(p.locator("#importState")).to_contain_text("нажмите «Подключить»")
    expect(p.locator(".furai-card .before-import")).to_be_hidden()
    expect(p.locator(".furai-card .after-import")).to_be_visible()
    assert p.evaluate("loads") == 1
    assert user.sub_token not in p.locator("#sheet").inner_html()
    for secret in [pair["access_token"], pair["refresh_token"], pair["session_id"]]:
        assert secret not in p.content()
    assert p.evaluate("importHandoff===null")
    p.locator("#sheet").evaluate("el=>el.scrollTop=0")
    shot(p, "mini-imported")
    p.locator("#importFollowup .native-check").click()
    assert p.evaluate("__opened") == ["https://furai.cfd/android/open/home", "https://furai.cfd/android/open/diagnostics"]
    p.locator("#furaiOpen").click()
    expect(current).to_have_text("Настройки")
    expect(p.locator(".furai-card .before-import")).to_be_visible()
    expect(p.locator("#importFollowup")).to_be_hidden()
    p.evaluate("__emitTelegram('activated')")
    expect(p.locator("#importState")).to_contain_text("Новых запросов пока нет")
    assert p.evaluate("loads") == 2
    p.locator("#cnTv").click()
    assert p.evaluate("importHandoff===null")
    expect(p.locator("#importFollowup")).to_be_hidden()
    p.keyboard.press("Escape")
    assert user.sub_token not in p.locator("#sheet").inner_html()


def test_setup_cancels_pending_return_and_ignores_ambiguous_device(client, admin, mobile, furai):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin, lang="en")
    p.evaluate("sheetConnect()")
    p.locator("#furaiOpen").click()
    p.locator("#connBody .app-pick").get_by_text("Happ", exact=True).click()
    assert p.evaluate("importHandoff===null")
    expect(p.locator("#setupTrack [aria-current=step]")).to_have_text("App")
    p.evaluate("""() => {
        const stamp=ME.last_settings_at=observationTime()+100;
        ME.devices=[{model:"First phone",last_import_at:stamp},{model:"Other phone",last_import_at:stamp}];
        updateImportState(true)
    }""")
    expect(p.locator("#importState")).to_contain_text("The shop supplied settings")
    expect(p.locator("#importState")).not_to_contain_text("phone")
    expect(p.locator("#importFollowup .native-check")).to_have_count(0)
    p.locator("#importFollowup button").click()
    expect(p.locator("#diagnosticContent")).to_be_visible()
    expect(p.locator(".native-check")).to_have_count(0)
    p.evaluate("""() => {
        setupApp='furai';
        sheetConnect();
        tg.openLink=()=>{throw Error("cannot launch")};
        importSub();
    }""")
    assert p.evaluate("importHandoff===null")
    expect(p.locator("#setupTrack [aria-current=step]")).to_have_text("App")
    p.evaluate("""() => {
        tg.openLink=u=>__opened.push(u);
        importSub();
        closeSheet();
        lastSync=Date.now();
        __emitTelegram("activated");
    }""")
    assert p.evaluate("importHandoff===null && !sheetOpen() && !loading")


@pytest.mark.parametrize("mode", ["ready", "denied", "missing"])
def test_connection_report_is_reviewable_and_copied_only_on_request(client, admin, mobile, furai, mode):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin, lang="en")
    p.evaluate("""mode=>{
        window.copied=[];
        Object.defineProperty(navigator,'clipboard',{value:mode==='missing'?undefined:{
            writeText:async str=>{if(mode==='denied')throw Error();copied.push(str)}
        }});
        Object.assign(ME,{first_import_at:1734259200,last_settings_at:1734262800,
            sub_url:'https://shop.test/sub/never-share',devices:[{model:'private-device'}]});
        CFG.support_chat=false; CFG.support='';
        connectionHelp();
    }""", mode)
    p.locator("#diagnosticContent .native-check").click()
    assert p.evaluate("__opened") == ["https://furai.cfd/android/open/diagnostics"]
    p.evaluate("openFurai('diagnostics','JP');openFurai('diagnostics?mode=test')")
    assert p.evaluate("__opened.length") == 1
    p.locator("#reportHeader").click()
    text = p.locator("#connectionReport").text_content()
    assert "FURAI VPN" in text and "Verified 3 / 5" in text
    assert all(x not in text for x in ["private-device", "7301", "never-share", "Tokyo", "Hidden", "https://"])
    assert p.evaluate("copied") == []
    p.locator("#copyReport").click()
    if mode == "ready":
        assert p.evaluate("copied") == [text]
    else:
        assert p.evaluate("copied") == []
        assert p.evaluate("getSelection().toString()") == text
    expect(p.locator("#copyReport")).to_be_enabled()
    expect(p.locator("#sendConnectionReport")).to_have_count(0)
    p.evaluate("""() => {
        CFG.furai_android=false;
        CFG.apps=[{id:'unknown',name:ME.sub_url}];
        renderDiagnostics();
    }""")
    expect(p.locator("#diagnosticContent .native-check")).to_have_count(0)
    expect(p.locator("#connectionReport")).not_to_contain_text("never-share")
    for w in (320, 360, 430):
        p.set_viewport_size({"width": w, "height": 640})
        assert p.locator("#sheet").evaluate("el => el.scrollWidth <= el.clientWidth")


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_daily_data_scenarios_follow_the_plan_and_never_create_a_purchase(client, admin, mobile, furai, lang):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin, lang=lang)
    p.evaluate("""() => {
        const now=Date.now();
        serverClock={epoch:now/1000,mark:performance.now()};
        Date.now=()=>now+90*86400000;
        Object.assign(ME,{expires_at:observationTime()+24*86400-1000,traffic_limit:100*GB,traffic_used:36*GB});
        CFG.traffic_packs=[{gb:25,price:19}];drawAll();
    }""")
    writes = []
    p.on("request", lambda r: writes.append(r.url) if r.method == "POST" else None)
    p.locator("#flowStats button").last.click()
    expect(p.locator("#dailySummary")).to_contain_text("2,67 ГБ" if lang == "ru" else "2.67 GB")
    p.locator("#dailySummary").click()
    expect(p.locator("#dailyResult")).to_contain_text("Хватит" if lang == "ru" else "Enough")
    expect(p.locator("#dailyRate")).to_have_value("100")
    p.locator("[data-rate='50']").click()
    expect(p.locator("#dailyResult")).to_contain_text("Останется около 32 ГБ" if lang == "ru" else "About 32 GB left")
    p.locator("[data-rate='150']").click()
    expect(p.locator("#dailyRate")).to_have_attribute("aria-valuetext", "4 ГБ в день" if lang == "ru" else "4 GB a day")
    expect(p.locator("#dailyResult")).to_contain_text("16 из 24" if lang == "ru" else "16 of 24")
    expect(p.locator("#dailyResult")).to_contain_text("32 ГБ" if lang == "ru" else "32 GB")
    if lang == "ru":
        p.locator("#sheet").evaluate("el=>el.scrollTop=0")
        shot(p, "mini-budget")
    slider = p.locator("#dailyRate")
    slider.focus()
    p.keyboard.press("ArrowRight")
    expect(slider).to_have_value("155")
    expect(p.locator(".usage-plan [aria-pressed=true]")).to_have_count(0)
    p.evaluate("ME.traffic_used=52*GB;renderUsage()")
    expect(slider).to_be_focused()
    expect(slider).to_have_value("155")
    expect(p.locator("#dailyVolume")).to_have_text("≈ 3,1 ГБ" if lang == "ru" else "≈ 3.1 GB")
    p.keyboard.press("End")
    expect(p.locator("#dailyResult")).to_contain_text("12 из 24" if lang == "ru" else "12 of 24")
    p.locator("[data-rate='100']").click()
    expect(p.locator("#dailyResult")).to_have_attribute("data-short", "false")
    for width in (320, 360, 430):
        p.set_viewport_size({"width": width, "height": 568})
        assert p.locator("#sheet").evaluate("el=>el.scrollWidth<=el.clientWidth")
    assert p.evaluate("ME.traffic_used/GB") == 52
    assert not writes and not p.evaluate("__opened.length")
    p.evaluate("ME.has_subscription=false;renderUsage()")
    assert not p.evaluate("sheetOpen()")


def test_daily_data_calculator_requires_a_finite_current_plan(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin)
    assert p.evaluate("""() => {
        const valid={traffic_limit:1048576,traffic_used:524288,has_subscription:true,expires_at:2000000000};
        const now=valid.expires_at-86401;
        return [{expires_at:now+86400},{expires_at:0},{expires_at:now-1},{expires_at:undefined},
          {vip:true},{blocked:true},{subscription_preparing:true},{tg_only_until:1},{grace_until:1},{traffic_limit:0},
          {traffic_blocked:true},{traffic_used:-1},{traffic_used:1048575},{traffic_used:1048576},{traffic_used:2345678}
        ].every(fields=>trafficBudget({...valid,...fields},now)===null) && trafficBudget(valid,now).days===2;
    }""")
    p.evaluate("ME.traffic_used=ME.traffic_limit-512*1024;flowUsage()")
    expect(p.locator("#dailySummary")).to_contain_text("КБ")
    p.evaluate("ME.traffic_blocked=true;renderUsage()")
    expect(p.locator("#dailySummary")).to_have_count(0)
    p.evaluate("ME.traffic_blocked=false;ME.traffic_limit=0;renderUsage()")
    expect(p.locator("#dailyPlan")).to_have_count(0)


def test_spelling_help_is_opt_in_scoped_and_keeps_the_other_search_terms(client, admin, mobile, furai):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin)
    p.locator("#flowNetwork").click()
    search = p.locator("#locQ")
    corrections = p.locator(".search-fixes button")
    rows = p.locator("#locList .loc")
    for query, expected in (("Jpaan", "Japan"), ("Япноия", "Япония"), ("Токиоо", "Токио"),
                            ("Ткио", "Токио"), ("Токко", "Токио"), ("njrbk", "Токио")):
        search.fill(query)
        expect(rows).to_have_count(0)
        expect(corrections).to_have_text(expected)
        expect(search).to_have_value(query)
    search.fill("JP Ткоио")
    expect(corrections).to_have_text("Токио")
    shot(p, "mini-suggestion")
    corrections.click()
    expect(search).to_have_value("JP Токио")
    expect(search).to_be_focused()
    expect(rows).to_have_count(1)
    p.locator("#locList [data-server='1']").click()
    p.locator("#locFilters [data-filter=fav]").click()
    search.fill("Берилн")
    expect(rows).to_have_count(0)
    expect(corrections).to_have_count(0)
    search.fill("Ткоио JP")
    corrections.click()
    expect(p.locator("#locFilters [data-filter=fav]")).to_have_attribute("aria-pressed", "true")
    expect(search).to_have_value("Токио JP")
    search.fill("Берлин")
    expect(rows).to_have_count(0)
    expect(corrections).to_have_text("Искать во всех локациях")
    shot(p, "mini-search-scope")
    corrections.click()
    expect(search).to_have_value("Берлин")
    expect(rows).to_have_count(1)
    expect(p.locator("#locFilters [data-filter=all]")).to_have_attribute("aria-pressed", "true")
    assert not p.evaluate("__opened.length")
    assert p.evaluate("[...favourites]") == [1]


def test_location_suggestions_exclude_private_values_and_disallowed_countries(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin, lang="en")
    p.evaluate("""() => {
        CFG.servers[4].name='https://private.example.invalid/sub/test';
        go('locs');
    }""")
    search = p.locator("#locQ")
    for query in ["Germnay Ткоио", "JP", "privaet", "hiddne", "Frnace", "Токио", "JPN", "Ткоио:", "a" * 256]:
        search.fill(query)
        expect(p.locator(".search-fixes")).to_have_count(0)
    assert p.evaluate("""() => {
        const jp={name:"Hidden",country:"JP"},ru={name:"Moscow",country:"RU"};
        return locationMatches(jp,locationTerms("JP")) && !locationMatches(jp,locationTerms("de")) &&
          !locationMatches(ru,locationTerms("US")) && locationMatches(ru,locationTerms("Russia"));
    }""")
    for w in (320, 390):
        p.set_viewport_size({"width": w, "height": 568})
        search.fill("Jpaan")
        expect(p.locator("#locList .empty")).to_contain_text("Did you mean")
        expect(p.locator(".search-fixes button")).to_have_text("Japan")
        assert p.locator("#locList").evaluate("el => el.scrollWidth <= el.clientWidth")
    assert p.evaluate("""() => {
        const nodes=['Токио','токио','Токиа','Токис','Токие','Токиу'].map(name=>({name,country:'JP'}));
        return locationCorrections(nodes,'Токим',locationTerms('Токим')).map(c=>c.label);
    }""") == ["Токио", "Токиа", "Токис"]


def test_return_to_changed_account_or_failed_network_cannot_report_success(client, admin, mobile, furai, db):
    from playwright.sync_api import expect

    assert client.get("/api/app/me", headers=tg(7301)).is_success
    user = _active_user(db)
    db.commit()
    p = mobile
    open_shop(p, client, admin, section="connect", scheme="dark")
    p.locator("#furaiOpen").click()
    p.evaluate("""async () => {
        const call=API.call.bind(API);
        window.fakeOffline=true;
        API.call=async (path, opts)=>{
          if(path!=='/api/app/me')return call(path,opts);
          if(fakeOffline)throw Error('offline');
          return {...await call(path,opts),tg_id:7302,last_settings_at:Date.now()/1000};
        };
        await __emitTelegram('activated');
    }""")
    expect(p.locator("#importState .setup-retry")).to_be_visible()
    expect(p.locator("#importState")).to_have_attribute("data-waiting", "1")
    expect(p.locator("#importFollowup")).to_be_hidden()
    expect(p.locator("#checkImport")).to_be_enabled()
    p.evaluate("fakeOffline=false")
    p.locator("#checkImport").click()
    p.wait_for_function("!loading && !sheetOpen()")
    assert p.evaluate("ME.tg_id===7302 && importHandoff===null")
    assert user.sub_token not in p.locator("#sheet").inner_html()
    expect(p.locator("#importState")).to_have_count(0)


def test_generic_client_return_preserves_privacy_and_does_not_need_furai(client, admin, mobile, db):
    from playwright.sync_api import expect
    from urllib.parse import urlsplit

    assert client.get("/api/app/me", headers=tg(7301)).is_success
    user = _active_user(db)
    db.commit()
    p = mobile
    open_shop(p, client, admin, section="connect", lang="en")
    p.locator("#connBody .steps .btn.pri").click()
    opened = urlsplit(p.evaluate("__opened.at(-1)"))
    assert opened.path == "/open" and opened.fragment == user.sub_token
    assert user.sub_token not in opened.query and user.sub_token not in p.locator("#sheet").inner_html()
    p.evaluate("__emitTelegram('activated')")
    expect(p.locator("#setupTrack [aria-current=step]")).to_have_text("Import")
    expect(p.locator("#importState")).to_contain_text("No new requests")
    p.evaluate("closeSheet()")
    assert p.evaluate("importHandoff===null")
    expect(p.locator("#importState")).to_be_empty()


@pytest.mark.parametrize("width,height", [(320, 568), (844, 390), (390, 844)])
def test_island_keeps_long_sheets_closable_but_leaves_room_for_content(client, admin, mobile, furai, width, height):
    from playwright.sync_api import expect

    p = mobile
    p.set_viewport_size({"width": width, "height": height})
    island(p, client, admin)
    for action in ["sheetConnect()", "flowUsage()", "connectionHelp()", "locationInfo(1)"]:
        p.evaluate(action)
        panel = p.locator("#sheet")
        header = panel.locator(".sheet-heading")
        expect(header).to_be_visible()
        close = header.locator(".sheet-x")
        if action == "flowUsage()":
            p.locator("#dailySummary").click()
        if action == "connectionHelp()":
            p.locator("#reportHeader").click()
        panel.evaluate("el=>el.scrollTop=el.scrollHeight")
        assert panel.evaluate("""el=>{
          const close=el.querySelector('.sheet-x').getBoundingClientRect();
          const box=el.getBoundingClientRect();
          const top=el.querySelector('.sheet-heading').getBoundingClientRect();
          const first=document.elementFromPoint(close.left+22, close.top+22);
          return close.width>=44 && close.height>=44 && close.bottom<=top.bottom+1 &&
            top.top>=box.top && top.top<=box.top+2 && !!first?.closest('.sheet-x') &&
            el.scrollWidth<=el.clientWidth+1;
        }""")
        if action == "locationInfo(1)":
            p.locator("#locPanelTitle").evaluate("title=>title.textContent='Long name '.repeat(80)")
            p.wait_for_function("document.querySelector('#sheet').classList.contains('long-title')")
            assert header.evaluate("h=>getComputedStyle(h).position") == "relative"
            p.locator("#locPanelTitle").evaluate("title=>title.textContent='Токио'")
            p.wait_for_function("!document.querySelector('#sheet').classList.contains('long-title')")
        close.click()
        expect(p.locator("#sheet.on")).to_have_count(0)
    p.evaluate("purchaseSuccess({order_id:701},true)")
    expect(p.locator("#sheet .receipt-success")).to_contain_text("701")
    expect(p.locator("#sheet .sheet-heading .receipt-success")).to_have_count(0)
    p.keyboard.press("Escape")
    p.evaluate("openSheet('<h3>Профиль</h3><button>OK</button>')")
    expect(p.locator("#sheet .sheet-heading")).to_have_count(0)
    assert p.locator("#sheet").evaluate("s=>!s.classList.contains('has-heading')")


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_legacy_manual_setup_detects_return_without_opening_a_link(client, admin, mobile, furai, db, monkeypatch, android, lang):
    from playwright.sync_api import expect
    from app import access

    assert client.get("/api/app/me", headers=tg(7301)).is_success
    user = _active_user(db)
    db.commit()
    monkeypatch.setattr(access, "collect_links", lambda *args, **kw: ["vless://example"])
    p = mobile
    p.set_viewport_size({"width": 320, "height": 620})
    open_shop(p, client, admin, section="connect", lang=lang, scheme="dark")
    guide = p.locator("#legacyFurai")
    summary = guide.locator("summary")
    expect(summary).to_contain_text("0.8.0")
    summary.click()
    expect(guide.locator(".legacy-steps")).to_be_visible()
    expect(guide.locator(".legacy-steps")).to_contain_text("@Furai_app")
    expect(guide.locator(".legacy-steps")).to_contain_text("Проверка связи" if lang == "ru" else "Connection check")
    expect(guide.locator(".legacy-check")).to_be_hidden()
    current = p.locator("#setupTrack [aria-current=step]")
    expect(current).to_have_text("Настройки" if lang == "ru" else "Import")
    assert not p.evaluate("__opened.length")
    assert user.sub_token not in p.locator("#sheet").inner_html()
    assert p.locator("#sheet").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    p.evaluate("__emitTelegram('deactivated')")
    pair, _ = android.login(device_name="FURAI 0.8.0")
    assert client.get("/api/mobile/subscription", headers=_bearer(pair)).is_success
    p.evaluate("__emitTelegram('activated')")
    expect(current).to_have_text("Проверка" if lang == "ru" else "Check")
    expect(guide.locator(".legacy-steps")).to_be_hidden()
    expect(guide.locator(".legacy-check")).to_contain_text("Проверка связи" if lang == "ru" else "Connection check")
    assert not p.evaluate("__opened.length")
    p.locator("#cnTv").click()
    expect(guide).to_have_count(0)
    assert p.evaluate("importHandoff===null")
    p.locator("#sheet .sheet-x").click()


@pytest.mark.parametrize("action", ["rename", "forget", "restore"])
def test_late_refresh_preserves_confirmed_device_changes(client, admin, mobile, db, action):
    """An in-flight refresh started before the device write finished."""
    from playwright.sync_api import expect
    from app.models import Device

    assert client.get("/api/app/me", headers=tg(7301)).is_success
    user = _active_user(db)
    db.add(Device(user_id=user.id, model="Pixel 9", hwid="private-phone", os="Android",
                  user_agent="FURAI/9", blocked=action == "restore"))
    db.commit()
    p = mobile
    open_shop(p, client, admin)
    p.evaluate("""configLate => {
        const send=API.call.bind(API);
        const barrier=new Promise(resolve=>window.releaseOld=resolve);
        window.profileReads=0;
        window.deviceWrites=0;
        API.call=async (path,opts)=>{
            if(path.startsWith('/api/app/devices/'))++deviceWrites;
            const result=await send(path,opts);
            if(path==='/api/app/me'){
                if(++profileReads===1){
                    window.oldProfileReady=true;
                    if(!configLate)await barrier;
                }
            }else if(configLate && path.startsWith('/api/app/config'))await barrier;
            return result;
        };
        window.refreshTask=loadAll();
    }""", action == "restore")
    p.wait_for_function("window.oldProfileReady")
    if action == "rename":
        p.locator("#devList .device-name").click()
        p.locator("#deviceNameInput").fill("Мой телефон")
        p.locator("#deviceNameForm button[type=submit]").click()
    else:
        p.locator("#devRemoved button.btn" if action == "restore" else "#devList .x").click()
    row = p.locator("#devRemoved" if action == "forget" else "#devList")
    expected = "Мой телефон" if action == "rename" else "Pixel 9"
    expect(row).to_contain_text(expected)
    expect(row).to_have_attribute("aria-busy", "false")
    p.evaluate("releaseOld();refreshTask")
    assert expected in row.inner_text()
    expect(p.locator("#devUsed")).to_have_text("0" if action == "forget" else "1")
    assert p.evaluate("API.live && !loading && profileReads===2 && deviceWrites===1")
    assert "private-phone" not in p.locator("#s-devs").inner_html()


def test_interrupted_device_counter_stays_current_after_loss_of_access(client, admin, mobile, db):
    from playwright.sync_api import expect

    assert client.get("/api/app/me", headers=tg(7301)).is_success
    _active_user(db)
    p = mobile
    open_shop(p, client, admin)
    p.evaluate("""() => {
        document.documentElement.dataset.motion="lively";
        const next={id:998,model:'Android',os:'Android'};
        ME.devices=[next];
        drawDevs();
        if(!document.querySelector('#devUsed.rolling'))throw Error('no transition');
        // Reverse before the first frame, then start a new count and lose access.
        ME.devices=[];
        drawDevs();
        if(document.querySelector('#devUsed.rolling'))throw Error('stale animation');
        ME.devices=[next];
        drawDevs();
        ME=null;
        drawDevs();
    }""")
    p.evaluate("() => new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve())))")
    expect(p.locator("#devUsed")).to_have_text("—")
    assert p.evaluate("!ROLLS.devUsed && !document.getElementById('devUsed').classList.contains('rolling')")
