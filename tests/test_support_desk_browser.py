"""Operator queue and conversation continuity, using local Telegram fakes."""
import os

import pytest

from test_delivery_browser import mobile  # noqa: F401
from test_panel_browser import owner

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to test the support desk")


def _customer(db, tg_id, name, text):
    from app.models import User, SupportMessage, now

    user = User(tg_id=tg_id, first_name=name, support_at=now())
    db.add(user)
    db.flush()
    db.add(SupportMessage(user_id=user.id, text=text, source="app"))
    db.commit()
    return user


def test_off_page_draft_and_unconfirmed_delivery(db, mobile):
    from playwright.sync_api import expect
    from conftest import Fake

    p = mobile
    p.set_default_timeout(5000)
    p.set_viewport_size({"width": 320, "height": 740})
    _customer(db, 87001, "Лена <тест>", "Первый вопрос")
    for number in range(30):
        _customer(db, 88000+number, "Игорь", "Другой вопрос")
    owner(p, "support?waiting=1")
    p.locator("#threadRows .pager button").last.click()
    row = p.locator('[data-thread="87001"]')
    row.click()
    text = "Длинный ответ " + "ю" * 3986
    assert len(text) == 4000
    p.locator("#supIn").fill(text)
    expect(p.locator("#supLen")).to_have_text("4000 / 4000")
    p.keyboard.press("Escape")
    expect(row.locator(".draft-mark")).to_have_text("Черновик")
    p.locator("#threadSearch").fill("Игорь")
    p.locator("#threadSearch").press("Enter")
    expect(row).to_have_count(0)
    drafts = p.locator("#inboxDrafts")
    expect(drafts).to_contain_text("Лена <тест>")
    expect(drafts).not_to_contain_text("Длинный ответ")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    p.locator('[data-draft="87001"]').click()
    expect(p.locator("#supIn")).to_have_value(text)
    path = "**/api/admin/support/87001"
    p.route(path, lambda r: r.fulfill(status=502, json={"detail": "delivery_failed"}), times=1)
    p.locator("#supReply").click()
    expect(p.locator("#supDelivery")).to_contain_text("не подтвердил")
    expect(p.locator("#supIn")).to_have_value(text)
    expect(drafts).to_be_visible()
    assert not Fake.sent("sendMessage")
    p.locator("#supReply").click()
    expect(p.locator("#supDelivery")).to_be_hidden()
    expect(p.locator("#supIn")).to_have_value("")
    expect(p.locator("#supChat .tx").last).to_have_text(text)
    expect(drafts).to_be_hidden()
    assert len(Fake.sent("sendMessage")) == 1 and text in Fake.sent("sendMessage")[0]["text"]
    p.keyboard.press("Escape")
    expect(p.locator("#threadSearch")).to_have_value("Игорь")
    expect(p.locator("#inboxCount")).to_have_text("30")
    expect(row).to_have_count(0)


def test_inbox_refresh_retains_usable_rows_and_pauses_when_hidden(db, mobile):
    from playwright.sync_api import expect

    p = mobile
    p.clock.install()
    _customer(db, 87011, "Kat", "Payment")
    owner(p, "support")
    expect(p.locator("#inboxCount")).to_have_text("1")
    p.evaluate("""() => {
        window.originalRow = $('threadRows').querySelector('[data-thread]');
        window.listRequests = 0;
        const orig=api;
        api = (path,opts)=>{
            if (path.startsWith('/support?')) listRequests++;
            return orig(path,opts);
        };
    }""")
    p.route("**/api/admin/support?*", lambda r: r.fulfill(status=503, json={"detail": "Unavailable"}), times=1)
    p.clock.fast_forward(16000)
    expect(p.locator("#inboxStale")).to_be_visible()
    assert p.evaluate("originalRow.isConnected")
    p.locator("#inboxStale button").click()
    expect(p.locator("#inboxStale")).to_be_hidden()
    assert p.evaluate("originalRow.isConnected && listRequests === 2")
    p.evaluate("""() => {
        Object.defineProperty(document,'hidden',{configurable:true,value:true});
        document.dispatchEvent(new Event('visibilitychange'));
    }""")
    _customer(db, 87012, "Jack", "Connection")
    p.clock.fast_forward(65000)
    assert p.evaluate("listRequests") == 2
    p.evaluate("delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))")
    expect(p.locator("#inboxCount")).to_have_text("2")
    expect(p.locator("#threadRows tbody tr").first).to_contain_text("Jack")
    p.locator("#dock [href='#users']").click()
    p.locator("#uq").wait_for()
    p.clock.fast_forward(65000)
    assert p.evaluate("listRequests") == 3


def test_search_and_reading_anchor_survive_rolling_history(db, mobile):
    from app.models import SupportMessage
    from playwright.sync_api import expect

    p = mobile
    p.set_viewport_size({"width": 320, "height": 740})
    p.add_init_script("localStorage.setItem('kn_admin_lang','en')")
    user = _customer(db, 87021, "Nick", "Start")
    for n in range(2, 201):
        db.add(SupportMessage(user_id=user.id, source="ai" if n == 200 else "app", from_admin=n == 200,
                              text=f"Message {n}" + (" <Needle>" if n in (10, 120) else "")))
    db.commit()
    owner(p, "support")
    expect(p.locator("#threadRows .last-msg")).to_contain_text("AI helper")
    p.locator("[data-thread]").click()
    p.locator("#supIn").fill("unfinished")
    p.locator("#supFindToggle").click()
    p.locator("#supQuery").fill("<NEEDLE>")
    expect(p.locator("#supResults")).to_have_text("2 / 2")
    p.locator("#supQuery").press("Enter")
    expect(p.locator("#supResults")).to_have_text("1 / 2")
    current = p.locator("#supChat .current")
    expect(current).to_contain_text("Message 10")
    expect(current.locator("mark")).to_have_text("<Needle>")
    assert p.evaluate("$('drawer').scrollWidth <= $('drawer').clientWidth + 1")
    p.evaluate("window.anchor=$('supChat').querySelector('.current')")
    y = current.bounding_box()["y"]
    db.add(SupportMessage(user_id=user.id, source="app", text="Message 201 <needle>"))
    db.commit()
    p.evaluate("$('supRetry').click()")
    expect(p.locator("#supResults")).to_have_text("1 / 3")
    expect(p.locator("#supChat .m")).to_have_count(200)
    expect(p.locator("#supQuery")).to_be_focused()
    expect(p.locator("#supIn")).to_have_value("unfinished")
    assert p.evaluate("anchor.isConnected")
    assert abs(current.bounding_box()["y"] - y) < 2
    p.set_viewport_size({"width": 320, "height": 390})
    assert p.evaluate("""() => {
        const field = $('supIn').getBoundingClientRect(), send = $('supReply').getBoundingClientRect();
        return field.y > 0 && send.bottom <= innerHeight + 1 && send.right <= innerWidth
            && $('supChat').getBoundingClientRect().bottom <= field.top;
    }""")
    p.locator("#supQuery").press("Escape")
    expect(p.locator("#supFind")).to_be_hidden()
    expect(p.locator("#supChat mark")).to_have_count(0)
    expect(p.locator("#drawer")).to_have_class("drawer show")
    p.locator("#supMore").click()
    expect(p.locator("#supMore")).to_be_hidden()
    expect(p.locator("#supChat .m").last).to_contain_text("201 <needle>")
    p.keyboard.press("Escape")
    p.locator(".burger").click()
    p.locator(".who .out").click()
    expect(p.locator("#loginBox")).to_be_visible()
    assert p.evaluate("supportDrafts.size===0 && !inbox.rows")


def test_late_delivery_warning_belongs_to_the_original_draft(db, mobile):
    from playwright.sync_api import expect

    _customer(db, 87031, "Ира", "Проблема с оплатой")
    _customer(db, 87032, "Максим", "Проблема с подключением")
    p = mobile
    owner(p, "support")
    p.locator('[data-thread="87031"]').click()
    p.evaluate("""() => {
        const orig = api;
        api = (path,opts) => path==='/support/87031' && opts?.method==='POST'
            ? new Promise((resolve,reject)=>window.rejectReply=()=>reject(Error('delivery_failed')))
            : orig(path,opts);
    }""")
    p.locator("#supIn").fill("Проверьте номер заказа")
    p.locator("#supReply").click()
    expect(p.locator("#supDone")).to_be_disabled()
    p.keyboard.press("Escape")
    assert p.locator("#drawer").evaluate("d => d.inert")
    p.locator('[data-thread="87032"]').click()
    p.locator('#supIn[data-recipient="87032"]').fill("Другое сообщение")
    p.evaluate("rejectReply()")
    expect(p.locator("#supDelivery")).to_be_hidden()
    expect(p.locator("#supIn")).to_have_value("Другое сообщение")
    p.keyboard.press("Escape")
    p.locator('[data-draft="87031"]').click()
    expect(p.locator("#supDelivery")).to_contain_text("не подтвердил")
    expect(p.locator("#supReply")).to_be_enabled()
    expect(p.locator("#supIn")).to_have_value("Проверьте номер заказа")
    p.locator("#supIn").fill("")
    expect(p.locator("#supDelivery")).to_be_hidden()
    expect(p.locator('[data-draft="87031"]')).to_have_count(0)
    expect(p.locator('[data-draft="87032"]')).to_have_count(1)


def test_incomplete_success_response_does_not_clear_answer(db, mobile):
    from playwright.sync_api import expect

    _customer(db, 87555, "Диана", "Не работает подключение")
    p = mobile
    owner(p, "support")
    p.locator('[data-thread="87555"]').click()
    p.locator("#supIn").fill("С какого устройства подключаетесь?")
    p.route("**/api/admin/support/87555", lambda r: r.fulfill(status=200, body="<html>offline</html>"), times=1)
    p.locator("#supReply").click()
    expect(p.locator("#supDelivery")).to_be_visible()
    expect(p.locator("#supIn")).to_have_value("С какого устройства подключаетесь?")
    expect(p.locator("#supDone")).to_be_enabled()
    p.keyboard.press("Escape")
    p.locator('[data-draft="87555"]').click()
    expect(p.locator("#supDelivery")).to_be_visible()
