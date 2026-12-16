"""A slow Island launch and a two-way conversation on a small phone."""
import os

import pytest

from conftest import tg
from test_delivery_browser import mobile  # noqa: F401
from test_flow_browser import _with_island
from test_panel_browser import owner

browser = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for mobile tests")


def test_mini_app_title_uses_cached_profile_and_respects_shop_name(client, db, admin, monkeypatch):
    from app import core, jobs, notify

    calls = []

    def profile(method, **kwargs):
        calls.append(method)
        return {"ok": True, "result": {"username": "demo_bot", "first_name": "North & Sea VPN"}}

    monkeypatch.setattr(notify, "call", profile)
    page = client.get("/app")
    assert "<title>VPN</title>" in page.text and not calls
    jobs.job_bot_identity(db)
    jobs.job_bot_identity(db)
    page = client.get("/app", headers={"If-None-Match": page.headers["etag"]})
    assert "<title>North &amp; Sea VPN</title>" in page.text
    assert client.get("/api/app/config").json()["brand"] == "North & Sea VPN"
    assert core.get(db, "brand_name") == "VPN"
    assert calls == ["getMe"]
    assert client.post("/api/admin/settings", headers=admin, json={"brand_name": "Custom VPN"}).is_success
    assert "<title>Custom VPN</title>" in client.get("/app").text
    assert client.get("/api/app/config").json()["brand"] == "Custom VPN"


def test_support_refresh_is_scoped_to_the_signed_in_user(client, admin):
    a, b = tg(4110), tg(4111)
    path = "/api/app/support"
    assert client.get(path + "?last_id=0").status_code == 401
    first = client.post(path, headers=a, json={"text": "Question"}).json()["messages"][0]
    suffix = f"?last_id={first['id']}"
    assert client.get(path + suffix, headers=a).json() == {"enabled": True, "unchanged": True}
    assert client.get(path + suffix, headers=b).json()["messages"] == []
    thread = "/api/admin/support/4110"
    assert client.get(thread + suffix, headers=admin).json() == {"unchanged": True}
    assert client.post(thread, headers=admin, json={"text": "Reply"}).is_success
    assert client.get(path + suffix, headers=a).json()["messages"][-1]["text"] == "Reply"
    assert client.get(path + "?last_id=0", headers=b).json()["unchanged"] is True


def _delay_island(client, admin, page):
    _with_island(client, admin, page)
    # Delay the renderer even after the account has arrived.
    page.add_init_script("""const append = Node.prototype.appendChild;
    Node.prototype.appendChild = function(node) {
      if (node.tagName==='SCRIPT' && node.src.includes('/island.js')) {
        window.resumeIsland=()=>{append.call(this,node)};
        return node;
      }
      return append.call(this,node);
    }""")
    page.goto("http://shop.test/app")
    page.wait_for_function("!!window.resumeIsland")


@browser
def test_island_waits_for_scene_before_revealing_home(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    _delay_island(client, admin, page)
    expect(page.locator("#windWait")).to_be_visible()
    expect(page.locator("#windWait .w-orb")).to_be_hidden()
    expect(page.locator("header.top")).to_be_hidden()
    expect(page.locator("#nav")).to_be_hidden()
    expect(page.locator("#flowHome")).to_be_hidden()
    # Sample before the first paint. A later Playwright assertion can miss the sun-only flash.
    page.evaluate("""() => {
        const scene = document.querySelector("#windScreen");
        requestAnimationFrame(function sample() {
            if (!scene.open) return requestAnimationFrame(sample);
            const gl = scene.querySelector("canvas").getContext("webgl");
            const w = gl.drawingBufferWidth, row = new Uint8Array(4*w);
            gl.readPixels(0, Math.floor(gl.drawingBufferHeight*.48), w, 1, gl.RGBA, gl.UNSIGNED_BYTE, row);
            const visible = el => el.checkVisibility({visibilityProperty:true, opacityProperty:true})
                && getComputedStyle(el).opacity === "1";
            window.firstIsland = {
                // A full-width island, not a tiny dot at the start of a zoom.
                fullSize: row.filter((value, i) => i%4 === 3 && value).length > w/3,
                ready: [".w-orb","canvas",".w-brand","#wEnter",'[data-route="locs"]']
                    .every(selector => visible(scene.querySelector(selector)))
            };
        });
        resumeIsland();
    }""")
    expect(page.locator("#windScreen")).to_be_visible()
    assert page.wait_for_function("window.firstIsland").json_value() == {"fullSize": True, "ready": True}
    expect(page.locator(".w-brand")).to_have_text("Island VPN")
    assert not page.evaluate("entered")
    page.locator("#wEnter").click()
    expect(page.locator("#nav")).to_be_visible()
    assert page.evaluate("entered")


@browser
def test_skip_slow_island_still_allows_manual_open(client, admin, mobile):
    from playwright.sync_api import expect

    _delay_island(client, admin, mobile)
    mobile.locator("#windSkip").click()
    expect(mobile.locator("#windWait")).to_be_hidden()
    expect(mobile.locator("#flowActions .pri")).to_be_visible()
    mobile.evaluate("resumeIsland()")
    mobile.wait_for_function("typeof window.createWindIsland === 'function'")
    expect(mobile.locator("#windScreen")).to_be_hidden()
    mobile.locator("#windOpen").click()
    pin = mobile.locator('[data-route="locs"]')
    expect(pin).to_be_visible()
    pin.click(force=True)  # Pins follow the island's idle motion.
    expect(mobile.locator("#s-locs")).to_be_visible()


@browser
def test_late_island_cannot_cover_the_shop(client, admin, mobile):
    from playwright.sync_api import expect

    _with_island(client, admin, mobile)
    mobile.add_init_script("""const realFetch=window.fetch;
      window.fetch = (url, opts) => url === "/api/app/me" ?
        new Promise(resolve=>window.finishLogin=()=>resolve(realFetch(url,opts))) : realFetch(url,opts);""")
    mobile.goto("http://shop.test/app")
    expect(mobile.locator("#windWait")).to_be_visible()
    expect(mobile.locator("#nav")).to_be_visible(timeout=7000)
    mobile.evaluate("finishLogin()")
    expect(mobile.locator("#flowActions .pri")).to_be_visible()
    assert mobile.evaluate("API.live && !windPending() && !windLoader && !$('windScreen').open")


@browser
def test_chat_prompts_keyboard_drafts_and_reply(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    _with_island(client, admin, p, motion="off")
    p.goto("http://shop.test/app")
    shortcut = p.locator('#quickRows button[onclick="sheetSupport()"]')
    shortcut.click()
    field, send = p.locator("#chatIn"), p.locator("#chatBtn")
    expect(send).to_be_disabled()
    expect(field).not_to_be_focused()
    assert field.bounding_box()["height"] < 54
    p.locator(".chat-welcome button").first.click()
    expect(field).to_be_focused()
    assert "VPN" in field.input_value()
    assert not client.get("/api/app/support", headers=tg(714021)).json()["messages"]
    field.fill("VPN\nAndroid\nНе подключается")
    assert field.bounding_box()["height"] > 65
    p.reload()
    shortcut.click()
    expect(field).to_have_value("VPN\nAndroid\nНе подключается")
    send.click()
    expect(p.locator("#chatBox .mine")).to_have_count(1)
    expect(field).to_have_value("")
    assert p.evaluate("!sessionStorage.getItem('vpn.chat.714021')")
    field.fill("Черновик")
    reply = "<b>Ответ</b>"
    assert client.post("/api/admin/support/714021", headers=admin, json={"text": reply}).is_success
    expect(p.locator("#chatBox .tx").last).to_have_text(reply, timeout=8000)
    expect(field).to_have_value("Черновик")
    p.set_viewport_size({"width": 320, "height": 390})
    p.wait_for_function("document.querySelector('#sheet').classList.contains('compact')")
    assert p.evaluate("""() => {
      const field = $('chatIn').getBoundingClientRect(), button = $('chatBtn').getBoundingClientRect();
      return field.y > 0 && button.bottom <= innerHeight && button.right <= innerWidth &&
        $('chatBox').getBoundingClientRect().bottom <= field.top;
    }""")
    p.evaluate("CFG.support_ai=true;sheetSupport()")
    p.locator("#chatHuman").click()
    assert "оператор" in field.input_value() and "Черновик" in field.input_value()
    p.evaluate("sheetProfile()")
    expect(p.locator("#chatIn")).to_have_count(0)
    assert not p.evaluate("$('sheet').classList.contains('conversation')")


@browser
def test_support_thread_receives_updates_while_typing(client, admin, mobile):
    from playwright.sync_api import expect

    path, headers = "/api/app/support", tg(714022)
    assert client.post(path, headers=headers, json={"text": "One"}).is_success
    owner(mobile, "support")
    mobile.locator("#threadRows tr.click").first.click()
    mobile.locator("#supIn").fill("Draft")
    assert client.post(path, headers=headers, json={"text": "Two"}).is_success
    expect(mobile.locator("#supChat .tx")).to_have_text(["One", "Two"], timeout=9000)
    expect(mobile.locator("#supIn")).to_have_value("Draft")
    expect(mobile.locator("#supIn")).to_be_focused()


@browser
def test_chat_keeps_reading_position_with_a_full_history(client, admin, mobile):
    from playwright.sync_api import expect

    _with_island(client, admin, mobile, motion="off")
    mobile.goto("http://shop.test/app?lang=en")
    mobile.locator('#quickRows button[onclick="sheetSupport()"]').click()
    expect(mobile.locator(".chat-welcome")).to_contain_text("Payment issue")
    mobile.evaluate("""() => {
        const list = Array.from({length:50}, (_,i)=>({id:i+1, at:1700000000, text:'Message '+i}));
        drawChat(list);
        const box = $('chatBox');
        box.scrollTop = 500;
        const anchor = box.querySelector('[data-mid="10"]');
        window.anchorTop = anchor.getBoundingClientRect().top;
        drawChat([...list.slice(1),{id:51,at:1700000001,from_admin:true,source:'ai',text:'Hi'}]);
    }""")
    expect(mobile.locator("#chatUpdate")).to_be_visible()
    assert abs(mobile.locator('[data-mid="10"]').bounding_box()["y"] - mobile.evaluate("anchorTop")) < 2
    mobile.locator("#chatUpdate").click()
    expect(mobile.locator("#chatBox .m").last).to_contain_text("AI helper")
    expect(mobile.locator("#chatUpdate")).to_be_hidden()
    assert mobile.evaluate("nearChatEnd($('chatBox'))")
