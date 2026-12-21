"""Mini App → FURAI country comparison. All profiles and ages are synthetic."""
import os

import pytest

from test_android_links import furai  # noqa: F401
from test_delivery_browser import mobile  # noqa: F401
from test_furai_experience import island
from test_mobile_account_browser import shot

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for Mini App tests")


def open_countries(p):
    p.locator("#flowNetwork").click()
    p.locator("#locCompare").click()
    p.locator("#compareCountries").click()


@pytest.mark.parametrize("lang,theme", [("ru", "dark"), ("en", "light")])
def test_compare_verified_countries_and_validate_the_handoff(client, admin, mobile, furai, lang, theme):
    from playwright.sync_api import expect

    p = mobile
    errors = []
    p.on("pageerror", lambda error: errors.append(str(error)))
    island(p, client, admin, lang=lang)
    p.evaluate("""theme=>{
        document.documentElement.dataset.theme=theme;
        const extra=(id,country,load,more={})=>{
            ME.location_ids.push(id);
            CFG.servers.push({...CFG.servers[0],id,country,name:"test",
                load:{level:"low",share:load},...more});
        };
        extra(7,"JP",0.12);
        extra(8,"NL",0.07,{load_until:1});
        extra(9,"CA",0.08,{bypass:true});
        extra(10,"IT",0.04,{incident:true});
        extra(11,"ES",0.05,{vpn_verified_until:1});
        extra(12,"AU",0.03,{maintenance_until:observationTime()+600,maintenance_from:1});
        extra(13,"ZZ",0.01);
        extra(14,"AT",0.06,{load_until:1});
        extra(15,"GB",0.61);
        drawAll();
    }""", theme)
    open_countries(p)
    expect(p.locator("#locPanelTitle")).to_have_text("Сравнить страны" if lang == "ru" else "Compare countries")
    assert p.locator(".country-choice").evaluate_all("rows=>rows.map(e=>e.dataset.country)") == [
        "JP", "NL", "GB", "DE", "AT"]
    expect(p.locator("#country-JP")).to_contain_text("12%")
    expect(p.locator("#country-JP small")).to_contain_text("2")
    expect(p.locator("#country-NL")).to_contain_text("55%")
    expect(p.locator("#country-AT")).to_contain_text("—")
    expect(p.locator("#country-JP")).to_have_attribute("aria-pressed", "true")
    expect(p.locator("#country-DE")).to_have_attribute("aria-pressed", "false")
    p.locator("#country-NL").click()
    expect(p.locator("#countryOpen")).to_be_disabled()
    p.locator("#country-DE").focus()
    p.keyboard.press("Space")
    expect(p.locator("#country-DE")).to_be_focused()
    p.locator("#country-NL").click()
    expect(p.locator(".country-summary")).to_contain_text("3 / 4")
    for width, height in ((320,568), (660,320), (390,844)):
        p.set_viewport_size({"width": width, "height": height})
        assert p.locator("#sheet").evaluate("s=>s.scrollWidth<=s.clientWidth+1")
        assert p.locator(".country-choice").first.bounding_box()["height"] >= 44
    p.locator("#sheet").evaluate("s=>s.scrollTop=0")
    shot(p, "mini-countries" if lang == "ru" else "mini-countries-en")
    p.locator("#country-GB").click()
    expect(p.locator("#country-AT")).to_have_attribute("aria-disabled", "true")
    p.evaluate("""() => {
        document.getElementById("country-AT").click();
        for (const value of ["JP-DE",[],["DE"],["DE","DE"],["JP","ZZ"],["FR","JP"],
                             ["JP","DE","NL","GB","AT"],["JP","IT"],["JP","CA"]])
            openFurai("compare",value);
    }""")
    expect(p.locator(".country-summary")).to_contain_text("4 / 4")
    assert not p.evaluate("__opened.length")
    p.locator("#countryOpen").click()
    assert p.evaluate("__opened") == ["https://furai.cfd/android/open/compare?countries=JP-DE-NL-GB"]
    assert client.get(p.evaluate("__opened[0]")).is_success
    p.locator("#countryHelp summary").click()
    expect(p.locator("#countryHelp p")).to_be_visible()
    p.keyboard.press("Escape")
    expect(p.locator("#compareCountries")).to_be_focused()
    p.keyboard.press("Escape")
    expect(p.locator("#locCompare")).to_be_focused()
    assert not errors


def test_expiry_refresh_and_plan_change_remove_stale_selections(client, admin, mobile, furai):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin)
    open_countries(p)
    p.locator("#country-DE").click()
    p.locator("#countryHelp summary").click()
    p.evaluate("""() => {
        CFG.servers[1].vpn_verified_until=1;
        CFG.servers[0].load_until=1;
        gardenTick();
    }""")
    expect(p.locator("#country-NL")).to_have_count(0)
    expect(p.locator("#country-JP")).to_contain_text("—")
    expect(p.locator("#countryWarn")).to_be_visible()
    expect(p.locator("#countryHelp p")).to_be_visible()
    expect(p.locator("#countryOpen")).to_contain_text("Подтвердить")
    p.locator("#countryOpen").click()
    assert not p.evaluate("__opened.length")
    p.evaluate("ME.location_ids=[1,3,5]")
    p.locator("#countryOpen").click()
    assert not p.evaluate("__opened.length")
    expect(p.locator("#countryOpen")).to_have_count(0)
    expect(p.locator("#country-DE")).to_have_count(0)
    p.evaluate("ME.location_ids=null;CFG.servers[1].vpn_verified_until=observationTime()+600;drawAll()")
    expect(p.locator("#country-NL")).to_have_attribute("aria-pressed", "false")
    p.evaluate("API.live=false;gardenTick()")
    expect(p.locator("#countryWarn")).to_contain_text("сети")
    expect(p.locator(".country-choice")).to_have_count(0)
    p.evaluate("API.live=true;ME.traffic_blocked=true;drawAll()")
    expect(p.locator("#countryOpen")).to_have_count(0)
    p.evaluate("ME.traffic_blocked=false;ME.tg_id=8502;drawAll()")
    expect(p.locator("#sheet.on")).to_have_count(0)
    assert not p.evaluate("__opened.length")


def test_other_clients_copy_only_reviewed_countries_from_favourites(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin, lang="en")
    p.evaluate("""() => {
        window.written=[];
        Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{written.push(text)}}});
        favourites.add(1);favourites.add(3);favourites.add(4);drawAll();
    }""")
    p.locator("#savedCompare").click()
    p.locator("#compareCountries").click()
    expect(p.locator(".country-choice")).to_have_count(2)
    expect(p.locator("#country-NL")).to_have_count(0)
    expect(p.locator("#countryHelp")).to_have_count(0)
    expect(p.locator("#countryOpen")).to_have_text("Copy countries")
    assert not p.evaluate("written.length")
    p.locator("#countryOpen").click()
    assert p.evaluate("written") == ["JP · Japan\nDE · Germany"]
    assert not p.evaluate("__opened.length")
    p.locator("#countryBack").click()
    expect(p.locator("#locPanelTitle")).to_have_text("Compare favourites")
    p.evaluate("favourites.delete(4);drawAll()")
    expect(p.locator("#compareCountries")).to_have_count(0)


def test_long_country_list_search_keeps_picks_and_refreshed_load(client, admin, mobile, furai):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin)
    p.evaluate("""() => {
        ["FR","CH","SE","GB","FI","IT","ES","CA","AT","PL","US","AE","HR","IS","MX"].forEach((country,i)=>{
            const id=20+i;
            ME.location_ids.push(id);
            CFG.servers.push({...CFG.servers[0],id,country,name:country,load:{level:"low",share:0.68}});
        });
        drawAll();
    }""")
    open_countries(p)
    search = p.locator("#countryFind")
    expect(search).to_have_attribute("type", "search")
    expect(p.locator(".country-choice:visible")).to_have_count(18)
    p.locator("#sheet").evaluate("s=>s.scrollTop=0")
    expect(p.locator("#countryOpen")).to_be_in_viewport()
    shot(p, "mini-countries-long")
    for term in ("Япония", "Japan", "JP", "🇯🇵", "zg•", "zgjybz"):
        search.fill(term)
        if term == "zg•":
            expect(p.locator("#countryNone")).to_be_visible()
            continue
        expect(p.locator(".country-choice:visible")).to_have_count(1)
        expect(p.locator("#country-JP")).to_be_visible()
    p.evaluate("CFG.servers[0].load.share=0.34;gardenTick()")
    expect(search).to_have_value("zgjybz")
    expect(search).to_be_focused()
    expect(p.locator("#country-JP")).to_contain_text("34%")
    search.fill("Switz")
    p.locator("#country-CH").click()
    expect(p.locator(".country-summary")).to_contain_text("JP · NL · CH")
    expect(search).to_have_value("Switz")
    shot(p, "mini-country-search")
    p.locator("#countryReset").click()
    expect(search).to_be_focused()
    expect(p.locator(".country-choice:visible")).to_have_count(18)
    for width, height in [(320, 568), (667, 320), (412, 880)]:
        p.set_viewport_size({"width": width, "height": height})
        assert p.locator("#sheet").evaluate("s=>s.scrollWidth<=s.clientWidth+1")
    p.locator("#countryOpen").click()
    assert p.evaluate("__opened") == ["https://furai.cfd/android/open/compare?countries=JP-NL-CH"]
