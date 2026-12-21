"""Refresh server observations between pointerdown and click using a synthetic catalogue."""
import os

import pytest

from test_delivery_browser import mobile  # noqa: F401
from test_furai_experience import island

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for Mini App tests")


def refresh_on_press(button):
    button.evaluate("""b=>b.addEventListener("pointerdown",()=>gardenTick(),{once:true})""")


def test_search_press_and_keyboard_focus_survive_background_refresh(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin)
    p.locator("#flowNetwork").click()
    search = p.locator("#locQ")
    correction = p.locator(".search-fixes button")
    search.fill("JP Ткоио")
    expect(correction).to_have_text("Токио")
    refresh_on_press(correction)
    correction.click()
    assert search.input_value() == "JP Токио"
    expect(search).to_be_focused()
    expect(p.locator("#locList .loc")).to_have_count(1)
    favourite = p.locator("#locList [data-server='1']")
    refresh_on_press(favourite)
    favourite.click()
    expect(favourite).to_have_attribute("aria-pressed", "true")
    # If a second client cleared the star, the cached markup from before the tap is stale.
    p.evaluate("favourites.clear();gardenTick()")
    expect(favourite).to_have_attribute("aria-pressed", "false")
    search.fill("Ткоио JP")
    correction.focus()
    p.evaluate("gardenTick()")
    expect(correction).to_be_focused()
    p.keyboard.press("Enter")
    expect(search).to_have_value("Токио JP")
    search.fill("JP Ткоио")
    p.evaluate("""() => {
        window.outdated=document.querySelector(".search-fixes button");
        ME.location_ids=[2,3,4,5];
        gardenTick();
        outdated.click();
    }""")
    expect(correction).to_have_count(0)
    expect(search).to_have_value("JP Ткоио")


def open_long_list(p):
    p.evaluate("""() => {
        ["AT","IT","PT","CH","PL","CA","GB","ES"].forEach((country,i)=>{
            const id=20+i;
            ME.location_ids.push(id);
            CFG.servers.push({...CFG.servers[0],id,country,name:country});
        });
        go("locs");drawLocs();
    }""")


def test_map_keeps_scroll_and_focus_while_indicators_change(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin)
    p.set_viewport_size({"width": 320, "height": 610})
    open_long_list(p)
    legend = p.locator(".geo-legend")
    chip = legend.locator('[data-region="ES"]')
    marker = p.locator('.geo-point[data-region="JP"]')
    expect(marker).to_have_attribute("data-health", "up")
    chip.focus()
    scroll = legend.evaluate("e=>{e.scrollLeft=e.scrollWidth;return e.scrollLeft}")
    assert scroll > 0
    p.evaluate("""() => {
        window.beforeMap=document.querySelector("#geoMap canvas");
        CFG.servers[0].vpn_verified_until=1;
        gardenTick();
    }""")
    expect(marker).to_have_attribute("data-health", "unknown")
    expect(chip).to_be_focused()
    assert legend.evaluate("e=>e.scrollLeft") == scroll
    assert p.evaluate("beforeMap===document.querySelector('#geoMap canvas')")
    refresh_on_press(chip)
    chip.click()
    expect(chip).to_have_attribute("aria-pressed", "true")
    expect(p.locator("#locList .loc")).to_have_count(1)
    p.evaluate("ME.location_ids=[1,2];gardenTick()")
    expect(chip).to_have_count(0)
    expect(p.locator("#locList .loc")).to_have_count(2)
    expect(legend.locator('[data-region=""]')).to_have_attribute("aria-pressed", "true")


def test_country_search_keeps_the_selection_when_the_load_changes(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin)
    open_long_list(p)
    p.evaluate("compareLocations();pickCountries()")
    field = p.locator("#countryFind")
    field.fill("Japan")
    field.evaluate("e=>e.setSelectionRange(1,4,'backward')")
    p.evaluate("CFG.servers[0].load={level:'mid',share:.53};gardenTick()")
    expect(p.locator("#country-JP")).to_contain_text("53%")
    expect(field).to_be_focused()
    assert field.evaluate("e=>[e.selectionStart,e.selectionEnd,e.selectionDirection]") == [1, 4, "backward"]
    expect(p.locator(".country-choice:visible")).to_have_count(1)


def test_map_uses_the_best_live_state_and_refreshes_its_geometry_when_needed(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    island(p, client, admin)
    p.evaluate("""() => {
        go('locs');
        ME.location_ids=null;
        CFG.servers=[
            {id:1,country:'JP',name:'A',incident:true},
            {id:2,country:'JP',name:'B',maintenance_until:observationTime()+60,maintenance_from:1},
            {id:3,country:'JP',name:'C'},
            {id:4,country:'JP',name:'D',vpn_verified_until:observationTime()+60},
        ];
        drawLocs();
        window.mapImage=document.querySelector('#geoMap canvas');
    }""")
    marker = p.locator('.geo-point[data-region="JP"]')
    for status in ("up", "unknown", "work", "down"):
        expect(marker).to_have_attribute("data-health", status)
        assert p.evaluate("window.mapImage===document.querySelector('#geoMap canvas')")
        p.evaluate("CFG.servers.pop();gardenTick()")
    expect(p.locator("#regionMap")).to_be_hidden()
    p.evaluate("CFG.servers.push({id:1,country:'JP',name:'A'});gardenTick()")
    expect(marker).to_have_attribute("data-health", "unknown")
    assert p.evaluate("!window.mapImage.isConnected")
    p.locator("#geoZoom").click()
    expect(p.locator("#geoZoom")).to_have_attribute("aria-pressed", "true")
    p.locator("#geoToggle").click()
    expect(p.locator("#geoMap")).to_be_hidden()
    p.locator("#geoToggle").click()
    expect(p.locator("#geoMap")).to_be_visible()
