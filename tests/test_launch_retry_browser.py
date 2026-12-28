"""Slow Telegram Mini App startup, reconnect, and writes racing profile refreshes."""
import os

import pytest

from conftest import Fake, tg
from test_delivery_browser import mobile  # noqa: F401
from test_flow_browser import _with_island
from test_mobile_account_browser import open_shop
from test_mobile_auth import _active_user

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for Mini App tests")


def _failed_start(page, client, admin, query, failed="me"):
    _with_island(client, admin, page, motion="off")
    page.set_default_timeout(5000)
    page.route(f"**/api/app/{failed}", lambda r: r.fulfill(status=503, json={}), times=1)
    page.goto(f"http://shop.test/app?{query}")
    page.locator("#banner button").wait_for()
    assert page.evaluate("!API.live && !ME && !sheetOpen()")


@pytest.mark.parametrize("target,failed", [("go=support", "me"), ("gift=MOBI2345", "config")])
def test_bot_link_survives_an_initial_failure_exactly_once(client, admin, mobile, target, failed):
    from playwright.sync_api import expect

    posts = []
    mobile.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    _failed_start(mobile, client, admin, target, failed)
    mobile.locator("#banner button").click()
    if target.startswith("gift"):
        expect(mobile.locator("#rcode")).to_have_value("MOBI-2345")
    else:
        expect(mobile.locator("#chatIn")).to_be_visible()
    mobile.locator("#sheet .sheet-x").click()
    mobile.evaluate("loadAll()")
    assert mobile.evaluate("API.live && !sheetOpen()")
    assert not posts  # navigation is never authorization to send a question or redeem a code


@pytest.mark.parametrize("navigation", ["tab", "sheet"])
def test_navigation_during_failed_launch_cancels_pending_bot_link(client, admin, mobile, navigation):
    _failed_start(mobile, client, admin, "go=support")
    if navigation == "tab":
        mobile.locator('#nav [data-tab="devs"]').click()
    else:
        mobile.evaluate("sheetRedeem()")
        mobile.locator("#rcode").fill("MY-CHOICE")
    mobile.evaluate("loadAll()")
    assert mobile.evaluate("API.live && !$('chatIn')")
    if navigation == "tab":
        assert mobile.evaluate("tab==='devs' && !sheetOpen()")
    else:
        assert mobile.locator("#rcode").input_value() == "MY-CHOICE"
        mobile.locator("#sheet .sheet-x").click()
        mobile.evaluate("loadAll()")
        assert not mobile.evaluate("sheetOpen()")


def test_delayed_gift_form_respects_navigation_after_reconnect(client, admin, mobile):
    from datetime import datetime, timedelta, timezone

    clock = datetime.now(timezone.utc)
    mobile.clock.install(time=clock)
    mobile.clock.pause_at(clock + timedelta(seconds=5))
    _failed_start(mobile, client, admin, "gift=MOBI2345")
    mobile.evaluate("loadAll()")
    # A tab change while the gift form is waiting to appear must win.
    mobile.evaluate("go('locs')")
    mobile.clock.fast_forward(1000)
    assert mobile.evaluate("API.live && tab==='locs' && !sheetOpen()")


def test_bot_link_waits_for_channel_membership(client, admin, db, mobile):
    from app import core
    from playwright.sync_api import expect

    _with_island(client, admin, mobile, motion="off")
    core.put(db, "channel_mode", "all")
    core.put(db, "channel_id", "@testchannel")
    mobile.goto("http://shop.test/app?go=support")
    expect(mobile.locator("#gate")).to_be_visible()
    assert not mobile.evaluate("sheetOpen()")
    Fake.members.add(714021)
    mobile.locator("#gate button.gho").click()
    expect(mobile.locator("#gate")).to_have_count(0)
    expect(mobile.locator("#chatIn")).to_be_visible()
    assert not client.get("/api/app/support", headers=tg(714021)).json()["messages"]


def _interrupt_refresh(page, status):
    page.evaluate("""status => {
        const original = API.call.bind(API);
        window.reads = 0;
        window.writes = 0;
        API.call = async (path, options) => {
            if (options?.method === 'POST') ++writes;
            if (path === '/api/app/me' && ++reads === 1) {
                await new Promise(resolve => window.releaseOffline = resolve);
                throw Object.assign(Error('Failed to fetch'), {status});
            }
            return original(path, options);
        };
        window.pendingRefresh = loadAll();
        window.reconnect = () => {
            for (let i=0; i<3; i++) window.dispatchEvent(new Event('online'));
        };
        reconnect();
    }""", status)
    assert page.evaluate("loading && reads === 1")


def test_online_during_an_inflight_failure_retries_once(client, admin, mobile):
    open_shop(mobile, client, admin, section="home")
    _interrupt_refresh(mobile, 503)
    mobile.evaluate("releaseOffline(); pendingRefresh")
    mobile.wait_for_function("reads >= 2 && !loading && API.live")
    assert mobile.evaluate("reads === 2 && writes === 0 && $('banner').hidden")


@pytest.mark.parametrize("status", [401, 403])
def test_online_does_not_retry_an_expired_session(client, admin, mobile, status):
    open_shop(mobile, client, admin, section="support")
    _interrupt_refresh(mobile, status)
    mobile.evaluate("releaseOffline(); pendingRefresh")
    mobile.evaluate("reconnect()")
    assert mobile.evaluate("!API.live && !ME && !sheetOpen() && !loading && reads === 1 && writes === 0")


@pytest.mark.parametrize("inactive", ["browser", "telegram"])
def test_queued_refresh_waits_while_inactive(client, admin, mobile, inactive):
    open_shop(mobile, client, admin, section="home")
    _interrupt_refresh(mobile, 503)
    if inactive == "browser":
        mobile.evaluate("""() => {
            Object.defineProperty(document, 'hidden', {value:true, configurable:true});
            Object.defineProperty(document, 'visibilityState', {value:'hidden', configurable:true});
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
    else:
        mobile.evaluate("__emitTelegram('deactivated')")
    mobile.evaluate("releaseOffline(); pendingRefresh")
    mobile.evaluate("reconnect()")
    assert mobile.evaluate("!API.live && !loading && reads === 1 && writes === 0")
    if inactive == "browser":
        mobile.evaluate("""() => {
            delete document.hidden;
            delete document.visibilityState;
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
    else:
        mobile.evaluate("__emitTelegram('activated')")
    mobile.wait_for_function("API.live && !loading")
    assert mobile.evaluate("reads === 2 && writes === 0")


@pytest.mark.parametrize("leave", [False, True])
def test_delayed_refresh_cannot_undo_reissue_or_steal_navigation(client, db, admin, mobile, leave):
    from playwright.sync_api import expect

    assert client.get("/api/app/me", headers=tg(7301)).is_success
    _active_user(db)
    open_shop(mobile, client, admin, section="connect")
    mobile.evaluate("""() => {
        const original = API.call.bind(API), draw = drawAll;
        window.oldLink = ME.sub_url;
        window.freshLink = 'https://shop.test/sub/test-replacement';
        window.issued = 0;
        window.stalePaints = 0;
        window.reads = 0;
        confirmAsk = (_, confirm) => {window.resetDone = confirm()};
        drawAll = () => {
            if (issued && ME?.sub_url === oldLink) ++stalePaints;
            draw();
        };
        API.call = async (path, options) => {
            if (path === '/api/app/reissue') {
                ++issued;
                await new Promise(resolve => window.confirmIssue = resolve);
                return {ok:true, sub_url:freshLink, partial:false};
            }
            const response = await original(path, options);
            if (path === '/api/app/me') {
                if (++reads === 1) await new Promise(resolve => window.releaseOld = resolve);
                else response.sub_url = freshLink;
            }
            return response;
        };
        window.initialRead = loadAll();
    }""")
    mobile.wait_for_function("!!window.releaseOld")
    mobile.locator('#sheet button[onclick="resetLink()"]').click()
    mobile.wait_for_function("!!window.confirmIssue")
    mobile.evaluate("resetLink()")
    assert mobile.evaluate("issued === 1")
    if leave:
        mobile.evaluate("closeSheet(); sheetSupport()")
        mobile.locator("#chatIn").fill("Черновик пользователя")
    mobile.evaluate("confirmIssue()")
    mobile.wait_for_function("ME.sub_url === freshLink")
    mobile.evaluate("releaseOld(); Promise.all([initialRead, resetDone])")
    assert mobile.evaluate("issued === 1 && ME.sub_url === freshLink && !stalePaints")
    if leave:
        expect(mobile.locator("#chatIn")).to_have_value("Черновик пользователя")
    else:
        expect(mobile.locator("#connBody")).to_be_visible()
        assert mobile.evaluate("!$('sheet').innerHTML.includes(oldLink)")
