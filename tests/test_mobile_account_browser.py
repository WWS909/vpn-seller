"""Bridge between a real Android grant and the signed Telegram Mini App."""
import json
import os
from pathlib import Path

import pytest

from conftest import init_data, tg
from e2e.e2e import STUB
from test_delivery_browser import mobile  # noqa: F401
from test_mobile_auth import _active_user, _bearer, mobile as android  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for Mini App tests")


def open_shop(page, client, admin, *, section="devs", layout="flow", lang="ru", scheme="light"):
    assert client.post("/api/admin/settings", headers=admin, json={
        "layout": layout, "brand_name": "FURAI VPN", "motion": "off", "splash": "0",
        "theme_mode": scheme, "support_chat": "1",
    }).is_success
    page.add_init_script(STUB % {
        "init": json.dumps(init_data(7301, lang=lang)),
        "user": json.dumps({"id": 7301, "language_code": lang}), "scheme": json.dumps(scheme),
    })
    page.set_default_timeout(5000)
    page.goto(f"http://shop.test/app?go={section}&lang={lang}")
    page.wait_for_function("API.live && ME && document.body.classList.contains('entered')")


def shot(page, name):
    if target := os.environ.get("MOBILE_SCREENSHOTS"):
        page.screenshot(path=str(Path(target) / (name + ".png")), animations="disabled")


def test_session_recovery_through_both_screens(client, admin, mobile, android, env, monkeypatch):
    from playwright.sync_api import expect

    p = mobile
    errors = []
    p.on("pageerror", lambda exc: errors.append(str(exc)))
    first, _ = android.login(device_name="FURAI Android · Pixel 9")
    second, _ = android.login(device_name="FURAI Android · Galaxy S24")
    other, _ = android.login(7302, device_name="Other account")
    pending = android.start()
    android.open(pending)
    monkeypatch.setattr(env, "mobile_auth_enabled", False)
    open_shop(p, client, admin)
    expect(p.locator("#s-devs")).to_be_visible()
    p.locator("#deviceSessions button").click()
    expect(p.locator(".session-card")).to_have_count(2)
    expect(p.locator("#sessionStatus")).to_contain_text("1")
    expect(p.locator("#sessionCount")).to_contain_text("2 / 20")
    expect(p.locator("#sessionPanel")).not_to_contain_text("Other account")
    assert first["session_id"] not in p.locator("#sheet").inner_html()
    shot(p, "mini-sessions")
    p.locator(".session-revoke").first.click()
    expect(p.locator("#sessionCancel")).to_be_focused()
    p.keyboard.press("Escape")
    expect(p.locator(".session-card")).to_have_count(2)
    expect(p.locator(".session-revoke").first).to_be_focused()
    p.locator(".session-card").filter(has_text="Pixel").locator(".session-revoke").click()
    p.locator("#sessionConfirm").click()
    expect(p.locator("#sessionCount")).to_contain_text("1 / 20")
    expect(p.locator("#sessionList")).not_to_contain_text("Pixel")
    p.keyboard.press("Escape")
    expect(p.locator("#sheet")).not_to_have_class("sheet on")
    p.locator('[data-aria="profile"]').click()
    p.locator("#sheet .session-entry").click()
    p.locator("#sessionBack").click()
    expect(p.locator("#sheet .me")).to_be_visible()
    p.locator("#sheet .session-entry").click()
    p.locator("#sessionRevokeAll").click()
    p.locator("#sessionConfirm").click()
    expect(p.locator("#sessionList")).to_contain_text("Нет активных сеансов")
    expect(p.locator("#sessionStatus")).to_be_empty()
    monkeypatch.setattr(env, "mobile_auth_enabled", True)
    for pair in (first, second):
        assert client.get("/api/mobile/me", headers=_bearer(pair)).status_code == 401
    assert client.get("/api/mobile/me", headers=_bearer(other)).is_success
    assert client.get("/api/app/mobile/sessions", headers=tg(7301)).json()["pending_count"] == 0
    assert not errors


def test_pending_only_and_session_failures(client, admin, mobile, android):
    from playwright.sync_api import expect

    p = mobile
    request = android.start()
    android.open(request)
    open_shop(p, client, admin, scheme="dark", lang="en", layout="fuji")
    p.evaluate("""() => {
      const real = API.call.bind(API);
      window.deletes = 0;
      let first = true;
      API.call = async (url, opts) => {
        if (!url.includes("mobile/sessions")) return real(url, opts);
        if (first) { first=false; throw Error("offline"); }
        if (opts?.method === "DELETE") {
          ++deletes;
          return new Promise(resolve => window.answer = resolve);
        }
        return real(url, opts);
      };
    }""")
    p.locator("#deviceSessions button").click()
    expect(p.locator("#sessionStatus")).to_contain_text("/mobile_sessions")
    p.locator("#sessionRefresh").click()
    expect(p.locator("#sessionRevokeAll")).to_have_text("Cancel sign-in requests")
    p.locator("#sessionRevokeAll").click()
    p.locator("#sessionConfirm").click()
    expect(p.locator("#sessionConfirm")).to_be_disabled()
    p.evaluate("document.querySelector('#sessionConfirm').click(); answer({})")
    expect(p.locator("#sessionStatus")).to_contain_text("could not be confirmed")
    assert p.evaluate("deletes") == 1
    p.locator("#sessionRefresh").click()
    expect(p.locator("#sessionRevokeAll")).to_be_visible()
    p.evaluate("""() => {
      API.call = () => new Promise(resolve => window.late = resolve);
      document.querySelector('#sessionRefresh').click();
      sheetProfile();
      late({sessions:[]});
    }""")
    expect(p.locator("#sheet .me")).to_be_visible()
    expect(p.locator("#sessionPanel")).to_have_count(0)


def test_device_filter_and_compact_session_names(client, admin, mobile, android, db):
    from playwright.sync_api import expect
    from app.models import Device

    p = mobile
    android.login(device_name="<img src=x> " + "P" * 50)
    user = _active_user(db, limit=5)
    for i, (name, os_name) in enumerate([("Pixel 8", "Android"), ("Телефон", "iOS"), ("Home", "macOS"), ("PC", "Windows")]):
        db.add(Device(user_id=user.id, model=name, hwid="test" + str(i), os=os_name, user_agent="Happ/3"))
    db.commit()
    open_shop(p, client, admin, scheme="dark", layout="classic")
    p.locator("#devQ").fill("pixel")
    expect(p.locator("#devList .row:visible")).to_have_count(1)
    p.locator("#devQ").fill("unmatched")
    expect(p.locator("#devNoMatch")).to_be_visible()
    p.locator("#devClear").click()
    expect(p.locator("#devList .row:visible")).to_have_count(4)
    shot(p, "mini-devices")
    p.locator("#deviceSessions button").click()
    expect(p.locator(".session-card")).to_contain_text("<img src=x>")
    expect(p.locator(".session-card img")).to_have_count(0)
    for w in (320, 360, 430):
        p.set_viewport_size({"width": w, "height": 640})
        assert p.locator("#sheet").evaluate("el => el.scrollWidth <= el.clientWidth")
    shot(p, "mini-dark")


def test_a_second_device_import_and_privacy(client, admin, mobile, android, db, monkeypatch):
    from playwright.sync_api import expect
    from app import access
    from app.models import now

    p = mobile
    android.login()
    user = _active_user(db)
    user.first_import_at = user.last_settings_at = now() - 86400
    db.commit()
    monkeypatch.setattr(access, "collect_links", lambda *args, **kw: ["vless://example"])
    open_shop(p, client, admin, section="connect")
    expect(p.locator("#checkImport")).to_be_visible()
    p.locator("#checkImport").click()
    expect(p.locator("#importState")).to_contain_text("Новых запросов пока нет")
    p.locator("#cnTv").click()
    expect(p.locator("#qrBox svg")).to_be_visible()
    expect(p.locator("#connBody .code")).to_be_hidden()
    p.locator("#connBody summary").click()
    expect(p.locator("#connBody .code")).to_be_visible()
    p.locator("#cnPhone").click()
    assert client.get("/sub/" + user.sub_token, headers={
        "X-HWID": "second", "X-Device-Model": "Pixel 9", "X-Device-OS": "Android",
    }).is_success
    p.locator("#checkImport").click()
    expect(p.locator("#importState")).to_contain_text("Pixel 9")
    expect(p.locator("#importState")).to_have_attribute("data-waiting", "0")
    shot(p, "mini-connect")
    p.locator("#cnTv").click()
    p.keyboard.press("Escape")
    expect(p.locator("#sheet")).to_have_attribute("inert", "")
    expect(p.locator("#qrBox")).to_have_count(0)
    assert user.sub_token not in p.locator("#sheet").text_content()


def test_diagnostics_and_safe_routes(client, admin, mobile, android):
    from playwright.sync_api import expect

    p = mobile
    android.login()
    open_shop(p, client, admin, section="support", lang="en")
    expect(p.locator("#chatIn")).to_be_visible()
    p.locator("#chatIn").fill("Please help")
    p.evaluate("connectionHelp()")
    expect(p.locator("#sheet")).to_contain_text("do not have a subscription")
    p.evaluate("ME.expires_at=1;ME.tg_only_until=Date.now()/1000+1000;connectionHelp()")
    expect(p.locator("#sheet")).to_contain_text("Only Telegram")
    p.evaluate("ME.tg_only_until=0;ME.grace_until=Date.now()/1000+1000;connectionHelp()")
    expect(p.locator("#sheet")).to_contain_text("Extended access")
    p.locator("#sendConnectionReport").click()
    expect(p.locator("#chatIn")).to_be_visible()
    assert p.locator("#chatIn").input_value().startswith("Please help\n\n")
    assert "Extended access" in p.locator("#chatIn").input_value()
    assert "/sub/" not in p.locator("#chatIn").input_value()
    p.goto("http://shop.test/app?go=sub")
    expect(p.locator("#s-sub")).to_be_visible()
    p.goto("http://shop.test/app?go=locs")
    expect(p.locator("#s-locs")).to_be_visible()
    p.goto("http://shop.test/app?go=diagnostics")
    expect(p.locator("#diagnosticContent")).to_be_visible()
    expect(p.locator("#chatIn")).to_have_count(0)
    p.goto("http://shop.test/app?go=mobile_revoke")
    expect(p.locator("#s-home")).to_be_visible()
    assert len(client.get("/api/app/mobile/sessions", headers=tg(7301)).json()["sessions"]) == 1


def test_handoff_keeps_token_out_of_http_and_browser_history(client, mobile, admin, android, db):
    from app import clients
    from urllib.parse import urlsplit

    android.login()
    user = _active_user(db)
    db.commit()
    p = mobile
    open_shop(p, client, admin, section="connect")
    cases = []
    for name, app in clients.APPS.items():
        expected = p.evaluate("""app => {
            setupOs = 'android';
            setupApp = app.id;
            importSub();
            return appLink(app, ME.sub_url);
        }""", {"id": name, **app})
        link = p.evaluate("window.__opened.at(-1)")
        parts = urlsplit(link)
        assert parts.fragment == user.sub_token
        assert parts.query == "client=" + name
        assert user.sub_token not in link.split("#")[0]
        cases.append((name, link, expected))
    # Freeze the delayed custom-scheme launch. Chromium has no VPN apps
    # registered, and a pending external navigation can cancel the next case.
    from datetime import datetime, timedelta, timezone
    clock = datetime.now(timezone.utc)
    p.clock.install(time=clock)
    p.clock.pause_at(clock + timedelta(seconds=5))
    for name, link, expected in cases:
        p.goto(link)
        assert p.locator("#go").get_attribute("href") == expected
        assert user.sub_token not in p.url
        response = client.get("/open?client=" + name)
        assert user.sub_token not in response.text
        assert response.headers["referrer-policy"] == "no-referrer"
    p.goto("http://shop.test/open?client=happ#invalid/path")
    assert not p.locator("#go").count()
    assert client.get("/open?client=unknown").status_code == 404


def test_island_dashboard_vip_network_and_traffic(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_shop(p, client, admin, section="home", scheme="dark")
    p.evaluate("""() => {
        ME = demoMe("active");
        Object.assign(ME, {vip:true,traffic_limit:0,traffic_used:2*GB,device_limit:0,
            devices:[],location_ids:[1,2,3],loyalty:null,has_subscription:true});
        const until = Date.now()/1000+90;
        CFG.servers=["JP","NL","US","FR"].map((country,i)=>({id:i+1,name:country,country,vpn_verified_until:until}));
        CFG.traffic_packs=[];
        drawAll();
    }""")
    network = p.locator("#flowNetwork")
    expect(network).to_contain_text("3 / 3")
    expect(p.locator("#flowStats")).to_contain_text("Безлимит")
    expect(p.locator(".flow-figure")).to_contain_text("∞")
    p.evaluate("document.fonts.ready")
    # A Telegram content inset moves the header. The animated silhouettes must
    # stay below the brand and buttons, even on a narrow screen.
    def check_sky():
        assert p.locator(".s-birds svg").first.evaluate(
            "el=>el.getBoundingClientRect().top>=document.querySelector('header.top').getBoundingClientRect().bottom")
    check_sky()
    shot(p, "island-night")
    p.locator("#flowStats button").last.click()
    expect(p.locator(".flow-report")).to_contain_text("2 ГБ")
    p.keyboard.press("Escape")
    p.evaluate("CFG.servers[0].vpn_verified_until=0;gardenTick()")
    expect(network).to_contain_text("2 / 3")
    p.evaluate("CFG.servers[1].incident=true;gardenTick()")
    expect(network).to_have_attribute("data-signal", "warn")
    p.set_viewport_size({"width":320,"height":690})
    assert p.locator("#s-home").evaluate("el=>el.scrollWidth<=el.clientWidth")
    p.locator("#shoreTheme").click()
    p.evaluate("ME.vip=false;ME.traffic_limit=100*GB;ME.traffic_used=36*GB;drawAll()")
    expect(p.locator("#flowStats")).to_contain_text("36 из 100 ГБ")
    check_sky()
    shot(p, "island-day")
    network.click()
    expect(p.locator("#s-locs")).to_be_visible()
    p.locator("#locFilters [data-filter=verified]").click()
    expect(p.locator("#locList .loc")).to_have_count(1)
    p.evaluate("CFG.servers[2].vpn_verified_until=0;gardenTick()")
    expect(p.locator("#locList .loc")).to_have_count(0)
    expect(p.locator("#locFilters [data-filter=verified]")).to_contain_text("0")
    p.evaluate("go('home');ME.blocked=true;drawAll()")
    expect(network).to_be_hidden()
    p.evaluate("ME.blocked=false;drawAll()")
    expect(network).to_contain_text("Локации")
