"""Editing the next support draft while the previous send is in flight."""
import os

import pytest

from conftest import Fake
from test_delivery_browser import mobile  # noqa: F401
from test_support_history import _chat

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to run Mini App tests")


def _delay_send(page):
    page.evaluate("""() => {
        const send = API.call.bind(API);
        window.attempts=[];
        API.call=(path,opts)=>{
            if(path==='/api/app/support' && opts?.method==='POST') {
                attempts.push(opts.body);
                return new Promise((resolve,reject)=>window.rejectAttempt=status=>
                    reject(Object.assign(Error('No response'),{status})));
            }
            return send(path,opts);
        };
    }""")


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_rejected_text_and_new_draft_can_swap_without_resending(client, admin, mobile, lang):
    from playwright.sync_api import expect

    p = mobile
    _chat(p, client, admin, lang)
    p.set_viewport_size({"width": 320, "height": 390})
    first, second = "Первый\n" + "я" * 3993, "Next" + "x" * 3996
    field = p.locator("#chatIn")
    _delay_send(p)
    field.fill(first)
    p.locator("#chatBtn").click()
    field.fill(second)
    p.evaluate("rejectAttempt(429)")
    expect(p.locator("#chatDeliveryState")).to_have_text("Не отправлено" if lang == "ru" else "Not sent")
    expect(p.locator("#chatResend")).to_be_hidden()
    expect(p.locator("#chatBtn")).to_be_enabled()
    expect(field).to_have_value(second)
    assert p.evaluate("attempts.length===1 && !pendingChat($('chatIn').dataset.key)")
    assert p.evaluate("$('chatForget').getBoundingClientRect().right <= innerWidth")
    p.reload()
    restore = p.locator("#chatRestore")
    expect(restore).to_have_text("Вернуть" if lang == "ru" else "Restore")
    restore.click()
    expect(field).to_have_value(first)
    expect(field).to_be_focused()
    expect(p.locator("#chatDeliveryState")).to_have_text("Другой черновик" if lang == "ru" else "Other draft")
    restore.click()
    expect(field).to_have_value(second)
    assert not Fake.sent("sendMessage")
    p.locator("#chatBtn").click()
    expect(field).to_have_value("")
    expect(p.locator("#chatBox .mine .tx")).to_have_text(second)
    restore.click()
    expect(field).to_have_value(first)
    expect(p.locator("#chatDelivery")).to_be_hidden()
    assert len(Fake.sent("sendMessage")) == 1


def test_uncertain_delivery_takes_priority_over_older_rejected_text(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    _chat(p, client, admin, "en")
    _delay_send(p)
    field = p.locator("#chatIn")
    field.fill("First")
    p.locator("#chatBtn").click()
    field.fill("Second")
    p.evaluate("rejectAttempt(422)")
    expect(p.locator("#chatRestore")).to_be_visible()
    p.locator("#chatBtn").click()
    field.fill("Third")
    p.evaluate("rejectAttempt(503)")
    expect(p.locator("#chatRestore")).to_be_hidden()
    expect(p.locator("#chatPendingText")).to_have_text("Second")
    expect(p.locator("#chatBtn")).to_be_disabled()
    p.locator("#chatResend").click()
    assert p.evaluate("attempts.length===3 && attempts[1].request_id===attempts[2].request_id")
    p.evaluate("rejectAttempt(503)")
    p.locator("#chatForget").click()
    expect(p.locator("#chatPendingText")).to_have_text("First")
    expect(field).to_have_value("Third")
    p.locator("#chatForget").click()
    expect(field).to_have_value("Third")
    expect(p.locator("#chatDelivery")).to_be_hidden()
    assert not Fake.sent("sendMessage")


def test_error_after_close_keeps_both_texts_for_reopening(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    _chat(p, client, admin)
    _delay_send(p)
    field = p.locator("#chatIn")
    field.fill("Вопрос по оплате")
    p.locator("#chatBtn").click()
    field.fill("Уточнение")
    p.evaluate("closeSheet(); sheetProfile(); rejectAttempt(400)")
    p.wait_for_function("!sendingMessage")
    assert p.evaluate("sheetOpen() && !$('chatIn')")
    p.evaluate("sheetSupport()")
    expect(field).to_have_value("Уточнение")
    p.locator("#chatRestore").click()
    expect(field).to_have_value("Вопрос по оплате")
    expect(p.locator("#chatPendingText")).to_have_text("Уточнение")
    assert not Fake.sent("sendMessage")


def test_consecutive_rejections_retain_every_edited_draft(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    _chat(p, client, admin)
    _delay_send(p)
    field = p.locator("#chatIn")
    field.fill("Первое")
    for old, new in [("Первое", "Второе"), ("Второе", "Третье")]:
        field.press("Control+Enter")
        field.fill(new)
        p.evaluate("rejectAttempt(429)")
        expect(p.locator("#chatPendingText")).to_have_text(old)
        expect(p.locator("#chatRestore")).to_be_visible()
    for expected in ["Второе", "Первое", "Третье"]:
        p.locator("#chatRestore").click()
        expect(field).to_have_value(expected)
    p.locator("#chatForget").click()
    expect(p.locator("#chatPendingText")).to_have_text("Первое")
    p.locator("#chatForget").click()
    expect(p.locator("#chatDelivery")).to_be_hidden()
    expect(field).to_have_value("Третье")
    assert p.evaluate("attempts.length===2 && attempts[0].request_id!==attempts[1].request_id")
