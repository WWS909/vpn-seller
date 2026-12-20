"""End-to-end checks for the island and navigation to FURAI. Local shop and synthetic data only."""
import os

import pytest

from conftest import tg
from test_android_links import furai  # noqa: F401
from test_delivery_browser import mobile  # noqa: F401
from test_mobile_account_browser import open_shop, shot
from test_mobile_auth import _active_user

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
