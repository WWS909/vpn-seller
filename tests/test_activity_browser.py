"""Personal notifications in a signed WebView. All shop requests stay local."""
import os

import pytest

from app.models import Payout, RefReward, SupportMessage, Transaction, User, now
from conftest import tg
from test_delivery_browser import mobile  # noqa: F401
from test_mobile_account_browser import open_shop, shot
from test_mobile_auth import _active_user

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to run Chromium")


@pytest.fixture
def shop(client, admin, db, mobile):
    p = mobile
    p.set_default_navigation_timeout(15000)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    assert client.get("/api/app/me", headers=tg(7301)).is_success
    me = _active_user(db)
    me.traffic_limit = 100 * 1024**3
    me.traffic_used = 95 * 1024**3
    friend = User(tg_id=7302)
    db.add(friend)
    db.flush()
    stamp = now() - 15
    db.add_all([
        Transaction(user_id=me.id, kind="purchase", method="card", status="success",
                    paid_at=stamp, amount=369, currency="RUB", devices=2, days=30),
        SupportMessage(user_id=me.id, from_admin=True, text="Ответ для клиента", at=stamp - 1),
        Payout(user_id=me.id, amount=255, status="paid", currency="USD", done_at=stamp - 2, details="private"),
        RefReward(referrer_id=me.id, referee_id=friend.id, days=2, created_at=stamp - 3),
        SupportMessage(user_id=friend.id, from_admin=True, text="Чужой диалог", at=stamp),
    ])
    db.commit()
    yield p, me
    assert not errors


@pytest.mark.parametrize("lang,scheme", [("ru", "light"), ("en", "dark")])
def test_activity_navigation_and_account_markers(shop, client, admin, db, lang, scheme):
    from playwright.sync_api import expect

    p, me = shop
    p.set_viewport_size({"width": 320, "height": 618})
    open_shop(p, client, admin, section="home", lang=lang, scheme=scheme)
    bell, badge = p.locator("#btnActivity"), p.locator("#activityBadge")
    expect(badge).to_have_text("6")
    bell.click()
    rows = p.locator("#activityItems .event-item")
    expect(rows).to_have_count(6)
    assert p.locator("#sheet").evaluate("el=>el.scrollWidth<=el.clientWidth")
    assert p.locator(".top").evaluate("el=>el.scrollWidth<=el.clientWidth")
    expect(p.locator("#activityItems")).not_to_contain_text("private")
    expect(p.locator("#activityItems")).not_to_contain_text("Ответ для клиента")
    expect(p.locator('[data-event-key^="order."]')).to_contain_text("369")
    expect(p.locator('[data-event-key^="payout."]')).to_contain_text("255")
    expect(p.locator('[data-event-key^="reward."]')).to_contain_text("+2")
    shot(p, "notifications-"+lang)
    p.locator('[data-event-key^="order."]').click()
    expect(p.locator("#orderToSupport")).to_be_visible()
    p.keyboard.press("Escape")
    expect(p.locator('[data-event-key^="order."]')).to_be_focused()
    expect(badge).to_have_text("5")
    p.locator("#activityNew").click()
    expect(rows).to_have_count(5)
    p.locator('[data-event-key^="reply."]').click()
    expect(p.locator("#chatBox")).to_contain_text("Ответ для клиента")
    p.keyboard.press("Escape")
    expect(rows).to_have_count(4)
    p.locator("#activitySeen").click()
    expect(rows).to_have_count(0)
    expect(badge).to_be_hidden()
    expect(p.locator("#activityNew")).to_be_focused()
    saved = p.evaluate("JSON.parse(localStorage.getItem('vpn.seen.7301'))")
    assert len(saved) == 6 and all(isinstance(k, str) for k in saved)
    assert not any("private" in k or "369" == k or "http:" in k for k in saved)
    p.reload()
    p.locator("#btnActivity").click()
    expect(rows).to_have_count(6)
    expect(badge).to_be_hidden()
    db.add(SupportMessage(user_id=me.id, from_admin=True, text="Новый ответ", at=now()))
    db.commit()
    p.locator("#activityRefresh").click()
    expect(badge).to_have_text("1")
    p.locator("#activityNew").click()
    expect(rows).to_have_count(1)
    expect(rows.first).to_have_attribute("data-fresh", "true")
    p.evaluate("ME={...ME,tg_id:7302};drawAll()")
    expect(p.locator("#sheet.on")).to_have_count(0)
    assert p.evaluate("localStorage.getItem('vpn.seen.7302')") is None


def test_support_viewed_in_conversation_already_counts_as_read(shop, client, admin):
    from playwright.sync_api import expect

    p, _ = shop
    open_shop(p, client, admin, section="home")
    p.evaluate("sheetSupport()")
    expect(p.locator("#chatBox")).to_contain_text("Ответ для клиента")
    p.locator("#sheet .sheet-x").click()
    p.locator("#btnActivity").click()
    expect(p.locator('[data-event-key^="reply."]')).to_have_attribute("data-fresh", "false")
    p.locator('[data-event-key^="low."]').click()
    expect(p.locator("#usageContent")).to_be_visible()
    p.keyboard.press("Escape")
    expect(p.locator("#activityPanel")).to_be_visible()
    p.locator('[data-event-key^="ending."]').click()
    expect(p.locator("#s-sub")).to_be_visible()


def test_delayed_activity_coalesces_retries_and_preserves_another_sheet(shop, client, admin):
    from playwright.sync_api import expect

    p, _ = shop
    open_shop(p, client, admin, section="home")
    p.evaluate("""() => {
      const call=API.call;
      window.fetches=0;
      API.call=async (path,options)=>{
        if(path!=='/api/app/activity') return call(path,options);
        fetches++;
        if(fetches===1) throw Error("offline");
        if(fetches===2) return new Promise(done=>window.releaseFeed=done);
        return call(path,options);
      };
    }""")
    p.locator("#btnActivity").click()
    expect(p.locator("#activityRetry")).to_be_visible()
    expect(p.locator("#activityItems")).to_contain_text("Сейчас")
    p.locator("#activityRetry").click()
    p.wait_for_function("()=>!!window.releaseFeed")
    p.evaluate("activityHub.refresh();activityHub.refresh();void 0")
    assert p.evaluate("fetches") == 2
    p.evaluate("sheetSupport()")
    p.locator("#chatIn").fill("Черновик обращения")
    p.evaluate("releaseFeed({items:[],has_more:false})")
    expect(p.locator("#chatIn")).to_have_value("Черновик обращения")
    expect(p.locator("#chatIn")).to_be_focused()
    p.keyboard.press("Escape")
    p.locator("#btnActivity").click()
    p.locator("#activityRefresh").click()
    expect(p.locator("#activityItems button")).to_have_count(6)


def test_activity_no_storage_or_profile_no_cross_account_leaks(shop, client, admin):
    from playwright.sync_api import expect

    p, _ = shop
    p.add_init_script("""Storage.prototype.getItem=Storage.prototype.setItem=()=>{
      throw new Error("local storage disabled");
    }""")
    open_shop(p, client, admin, section="home")
    p.locator("#btnActivity").click()
    expect(p.locator("#activityBadge")).to_have_text("6")
    p.locator("#activitySeen").click()
    p.keyboard.press("Escape")
    p.locator("#btnActivity").click()
    expect(p.locator("#activityBadge")).to_be_hidden()
    p.evaluate("ME=null;drawAll()")
    expect(p.locator("#sheet.on")).to_have_count(0)
    expect(p.locator("#btnActivity")).to_be_hidden()


def test_activity_preserves_history_and_refreshes_usage(shop, client, admin, db):
    from playwright.sync_api import expect

    p, me = shop
    open_shop(p, client, admin, section="home")
    p.locator("#btnActivity").click()
    expect(p.locator("#activityBadge")).to_have_text("6")
    p.locator("#activityNew").click()
    p.locator("#activityHistory").click()
    p.locator("#purchaseKind").select_option("purchase")
    p.locator("#purchaseList [data-order]").first.click()
    p.locator("#ordersBack").click()
    expect(p.locator("#purchaseKind")).to_have_value("purchase")
    p.keyboard.press("Escape")
    expect(p.locator("#activityHistory")).to_be_focused()
    expect(p.locator("#activityNew")).to_have_attribute("aria-pressed", "true")
    me.traffic_used = 4 * 1024**3
    db.commit()
    p.locator("#activityRefresh").click()
    expect(p.locator('[data-event-key^="low."]')).to_have_count(0)
    expect(p.locator("#activityBadge")).to_have_text("5")


def test_activity_ignores_previous_customer_response(shop, client, admin):
    from playwright.sync_api import expect

    p, _ = shop
    open_shop(p, client, admin, section="home")
    p.evaluate("""() => {
      const call=API.call;
      API.call=async (path,options)=>{
        if(path!=='/api/app/activity') return call(path,options);
        if(!window.finishOld) return new Promise(done=>window.finishOld=done);
        return {items:[],has_more:false};
      };
      activityHub.open();
    }""")
    p.wait_for_function("()=>!!window.finishOld")
    p.evaluate("""() => {
      ME={...ME,tg_id:7302,history:[],expires_at:0};drawAll();activityHub.open();
      finishOld({items:[{type:"reward",id:99,days:12,at:observationTime()}]});
    }""")
    expect(p.locator("#activityItems .empty")).to_be_visible()
    expect(p.locator("#activityBadge")).to_be_hidden()
    expect(p.locator('[data-event-key="reward.99"]')).to_have_count(0)
    assert p.evaluate("localStorage.getItem('vpn.seen.7302')") is None


def test_support_retry_then_back_through_order_and_usage(shop, client, admin):
    from playwright.sync_api import expect

    p, _ = shop
    open_shop(p, client, admin, section="home")
    p.evaluate("""() => {
      const call=API.call;
      let once=true;
      API.call=async (path,options)=>{
        if(once && path==="/api/app/support"){once=false;throw Error("offline");}
        return call(path,options);
      };
    }""")
    p.locator("#btnActivity").click()
    p.locator('[data-event-key^="reply."]').click()
    expect(p.locator("#chatUpdate")).to_be_visible()
    expect(p.locator("#activityBadge")).to_have_text("6")
    p.locator("#chatUpdate").click()
    expect(p.locator("#chatBox")).to_contain_text("Ответ для клиента")
    expect(p.locator("#activityBadge")).to_have_text("5")
    p.keyboard.press("Escape")
    p.locator('[data-event-key^="order."]').click()
    p.locator("#orderToSupport").click()
    assert "369" in p.locator("#chatIn").input_value()
    p.keyboard.press("Escape")
    expect(p.locator("#orderToSupport")).to_be_focused()
    p.locator("#ordersBack").click()
    p.locator('[data-event-key^="low."]').click()
    p.locator("#usageDiagnostics").click()
    expect(p.locator("#diagnosticContent")).to_be_visible()
    p.keyboard.press("Escape")
    expect(p.locator("#usageDiagnostics")).to_be_focused()
    p.keyboard.press("Escape")
    expect(p.locator("#activityPanel")).to_be_visible()


def test_pending_opens_existing_invoice_and_late_delivery_reconciles_profile(shop, client, admin, db):
    from playwright.sync_api import expect

    p, me = shop
    open_shop(p, client, admin, section="home")
    p.evaluate("""() => {
      ME.pending_checkout={id:2056,amount:187,currency:"RUB"};
      ME.traffic_used=ME.traffic_limit-1;drawAll();
    }""")
    p.locator("#btnActivity").click()
    expect(p.locator('[data-event-key^="low."]')).to_contain_text(">99%")
    p.locator('[data-event-key="pending.2056"]').click()
    expect(p.locator("#checkoutResume button").first).to_be_focused()
    expect(p.locator("#checkoutResume")).to_contain_text("2056")
    assert not p.evaluate("__invoices.length")
    p.evaluate("ME.blocked=true;drawAll();activityHub.open()")
    expect(p.locator('[data-event-key^="blocked."]')).to_be_visible()
    expect(p.locator('[data-event-key^="pending."]')).to_have_count(0)
    db.add(Transaction(user_id=me.id, id=2056, kind="purchase", method="card", status="success",
                       paid_at=now(), amount=187, currency="RUB", devices=2, days=30))
    db.commit()
    p.evaluate("ME.blocked=false;drawAll();activityHub.refresh()")
    expect(p.locator('[data-event-key="order.2056"]')).to_be_visible()
    expect(p.locator('[data-event-key="pending.2056"]')).to_have_count(0)
    p.wait_for_function("()=>!ME.pending_checkout")
    assert not p.evaluate("__invoices.length")
