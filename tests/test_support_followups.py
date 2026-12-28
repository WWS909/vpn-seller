"""Questions asked during delivery must remain in the operator's queue."""
import os

import pytest

from conftest import Fake, tg
from test_delivery_browser import mobile  # noqa: F401
from test_panel_browser import owner

UID = 88922
THREAD = f"/api/admin/support/{UID}"
browser = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for operator tests")


def _ask(client, text):
    reply = client.post("/api/app/support", headers=tg(UID), json={"text": text})
    assert reply.is_success
    return reply.json()["messages"][-1]["id"]


def test_close_and_reply_recheck_the_last_displayed_message(client, admin, monkeypatch):
    from app import support

    monkeypatch.setattr(support, "now", lambda: 1780000000)
    first = _ask(client, "First")
    second = _ask(client, "Second")
    assert client.post(THREAD + f"/close?last_id={first}", headers=admin).status_code == 409
    stale = client.post(THREAD, headers=admin, json={"text": "Old reply", "last_id": first})
    assert stale.status_code == 409 and stale.json()["detail"] == "thread_changed"
    assert not [m for m in Fake.sent("sendMessage") if m["chat_id"] == UID]
    assert client.get("/api/admin/support", headers=admin).json()["waiting"] == 1
    assert client.post(THREAD + f"/close?last_id={second}", headers=admin).is_success
    assert client.get("/api/admin/support", headers=admin).json()["waiting"] == 0
    _ask(client, "Third")
    assert client.get("/api/admin/support", headers=admin).json()["waiting"] == 1


@pytest.mark.parametrize("legacy", [True, False])
def test_question_during_telegram_delivery_remains_unanswered(client, admin, db, monkeypatch, legacy):
    from app import notify, support
    from app.db import SessionLocal
    from app.models import User

    monkeypatch.setattr(support, "now", lambda: 1780000000)
    first = _ask(client, "One")
    calls = []

    def message_during_delivery(*args, **kwargs):
        calls.append("delivery")
        with SessionLocal() as other:
            customer = other.query(User).filter_by(tg_id=UID).one()
            support.incoming(other, customer, text="Two", source="app")
        return True

    monkeypatch.setattr(notify, "send_safe", message_during_delivery)
    body = {"text": "Reply to one"}
    if not legacy:
        body["last_id"] = first
    r = client.post(THREAD, headers=admin, json=body)
    assert r.is_success and calls == ["delivery"]
    assert [m["text"] for m in r.json()["messages"]] == ["One", "Two", "Reply to one"]
    assert support.waiting(db) == 1
    assert client.get("/api/admin/support?unanswered=true", headers=admin).json()["threads"][0]["tg_id"] == UID


def test_reply_to_an_older_forwarded_message_preserves_followup(client, db):
    from app import support
    from app.models import User

    first = _ask(client, "One")
    _ask(client, "Two")
    user = db.query(User).filter_by(tg_id=UID).one()
    assert support.answer(db, user, text="Answer", last_id=first)
    assert support.waiting(db) == 1


@browser
def test_old_drawer_cannot_close_a_new_question(client, mobile):
    from playwright.sync_api import expect

    _ask(client, "Первый вопрос")
    p = mobile
    p.clock.install()
    owner(p, "support")
    p.locator("[data-thread]").click()
    expect(p.locator("#supChat .tx")).to_have_count(1)
    p.clock.pause_at(p.evaluate("new Date(Date.now()+200).toISOString()"))
    p.locator("#supIn").fill("Мой черновик")
    _ask(client, "Уточнение")
    p.locator("#supDone").click()
    expect(p.locator("#supChat .tx").last).to_have_text("Уточнение")
    expect(p.locator("#supIn")).to_have_value("Мой черновик")
    expect(p.locator("#supDone")).to_be_enabled()
    _ask(client, "Ещё один вопрос")
    p.locator("#supReply").click()
    expect(p.locator("#supChat .tx").last).to_have_text("Ещё один вопрос")
    expect(p.locator("#supDelivery")).to_contain_text("новые сообщения")
    expect(p.locator("#supIn")).to_have_value("Мой черновик")
    p.locator("#supReply").click()
    expect(p.locator("#supChat .tx").last).to_have_text("Мой черновик")
    assert len([m for m in Fake.sent("sendMessage") if m["chat_id"] == UID]) == 1


@browser
def test_late_failure_does_not_replace_a_newer_operator_draft(client, mobile):
    from playwright.sync_api import expect

    _ask(client, "Question")
    p = mobile
    p.set_viewport_size({"width": 320, "height": 650})
    owner(p, "support")
    p.locator("[data-thread]").click()
    p.locator("#supIn").fill("First " + "a"*3994)
    p.evaluate("""() => {
        const orig=api;
        api=(url,opts)=>opts?.method==='POST'
            ? new Promise((resolve,reject)=>window.failSend=()=>reject(Error('delivery_failed')))
            : orig(url,opts);
    }""")
    p.locator("#supReply").click()
    p.locator("#supIn").fill("Other draft")
    p.evaluate("failSend()")
    recover = p.locator("#supRecover")
    expect(recover).to_contain_text("First")
    expect(p.locator("#supDelivery")).to_be_hidden()
    assert p.evaluate("$('drawer').scrollWidth <= $('drawer').clientWidth+1")
    p.keyboard.press("Escape")
    p.locator("[data-draft]").click()
    expect(p.locator("#supIn")).to_have_value("Other draft")
    recover.click()
    expect(p.locator("#supIn")).to_have_value("First " + "a"*3994)
    expect(p.locator("#supDelivery")).to_contain_text("не подтвердил")
    recover.click()
    expect(p.locator("#supIn")).to_have_value("Other draft")
    expect(p.locator("#supDelivery")).to_be_hidden()


@browser
def test_reopened_conversation_keeps_newer_history_after_a_late_success(client, mobile):
    from playwright.sync_api import expect

    _ask(client, "Question")
    p = mobile
    owner(p, "support")
    p.locator("[data-thread]").click()
    p.locator("#supIn").fill("Reply")
    p.evaluate("""() => {
        const orig=api;
        api=async (url,opts)=>{
            const data=await orig(url,opts);
            if(opts?.method!=="POST")return data;
            return new Promise(resolve=>{window.completeSend=()=>resolve(data)});
        };
    }""")
    p.locator("#supReply").click()
    p.wait_for_function("typeof completeSend==='function'")
    p.keyboard.press("Escape")
    new_id = _ask(client, "Update")
    p.locator("[data-thread]").click()
    expect(p.locator("#supChat .tx").last).to_have_text("Update")
    p.evaluate("completeSend()")
    expect(p.locator("#supReply")).to_be_enabled()
    expect(p.locator("#supChat")).to_have_attribute("data-last", str(new_id))
    expect(p.locator("#supChat .tx")).to_have_text(["Question", "Reply", "Update"])
