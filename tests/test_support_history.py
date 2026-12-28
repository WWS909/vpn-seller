"""A real chat thread split into pages while Telegram loses and regains connectivity."""
import os

import pytest

from conftest import Fake, tg
from test_delivery_browser import mobile  # noqa: F401
from test_flow_browser import _with_island

browser = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for browser tests")
PATH = "/api/app/support"
CUSTOMER = 714021


def _seed(db, count):
    from app.models import User, SupportMessage, now

    one, other = User(tg_id=CUSTOMER), User(tg_id=CUSTOMER+1)
    db.add_all([one, other])
    db.flush()
    stamp = now() - 2*86400
    for i in range(count):
        # Each boundary crosses another user's ID and sometimes a day divider.
        db.add_all([SupportMessage(user_id=one.id, text=f"#{i}", at=stamp+i*1200, from_admin=True),
                    SupportMessage(user_id=other.id, text="Other conversation")])
    db.commit()


def test_older_messages_are_scoped_and_ordered_even_with_concurrent_answers(client, db, admin):
    _seed(db, 105)

    def get(suffix=""):
        return client.get(PATH+suffix, headers=tg(CUSTOMER)).json()

    first = get()
    assert first["has_more"] is True
    assert client.post(f"/api/admin/support/{CUSTOMER}", headers=admin, json={"text": "Another"}).is_success
    newest_id = get()["messages"][-1]["id"]
    second = get(f"?before_id={first['messages'][0]['id']}&last_id={newest_id}")
    oldest = get(f"?before_id={second['messages'][0]['id']}")
    assert second["has_more"] and not oldest["has_more"]
    assert [len(p["messages"]) for p in (first, second, oldest)] == [50, 50, 5]
    assert [m["text"] for p in (oldest, second, first) for m in p["messages"]] == [f"#{i}" for i in range(105)]
    assert get(f"?before_id={oldest['messages'][0]['id']}")["messages"] == []
    for bad in (0, -1, 2**63):
        assert client.get(PATH+f"?before_id={bad}", headers=tg(CUSTOMER)).status_code == 422


def test_no_extra_button_for_exactly_fifty(client, db):
    _seed(db, 50)
    assert not client.get(PATH, headers=tg(CUSTOMER)).json().get("has_more")


def test_operator_history_is_stable_when_an_answer_arrives(client, db, admin):
    _seed(db, 402)
    path = f"/api/admin/support/{CUSTOMER}"

    def read(**params):
        result = client.get(path, params=params, headers=admin)
        assert result.is_success, result.text
        return result.json()

    newest = read()
    assert newest["user"]["tg_id"] == CUSTOMER
    answer = client.post(path, headers=admin, json={"text": "One more answer"}).json()
    assert answer["has_more"] and len(answer["messages"]) == 200
    last = answer["messages"][-1]["id"]
    assert read(last_id=last) == {"unchanged": True}
    middle = read(before_id=newest["messages"][0]["id"], last_id=last)
    oldest = read(before_id=middle["messages"][0]["id"])
    pages = (oldest, middle, newest)
    assert [len(page["messages"]) for page in pages] == [2, 200, 200]
    assert [page["has_more"] for page in pages] == [False, True, True]
    assert [m["text"] for page in pages for m in page["messages"]] == [f"#{i}" for i in range(402)]
    assert read(before_id=oldest["messages"][0]["id"])["messages"] == []
    for bad in (0, -1, 2**63):
        assert client.get(path, params={"before_id": bad}, headers=admin).status_code == 422


def test_operator_first_reply_crossing_page_boundary(client, db, admin):
    _seed(db, 200)
    path = f"/api/admin/support/{CUSTOMER}"
    page = client.get(path, headers=admin).json()
    assert not page["has_more"] and len(page["messages"]) == 200
    updated = client.post(path, headers=admin, json={"text": "New reply"}).json()
    assert updated["has_more"] and updated["messages"][0] == page["messages"][1]
    first = client.get(path, params={"before_id": updated["messages"][0]["id"]}, headers=admin).json()
    assert first["messages"] == page["messages"][:1] and not first["has_more"]


def _chat(page, client, admin, lang="ru"):
    _with_island(client, admin, page, motion="off")
    page.set_default_timeout(6500)
    page.goto("http://shop.test/app?go=support&lang="+lang)
    page.wait_for_selector("#chatBox .chat-welcome, #chatBox .m")


@browser
def test_append_and_older_pages_keep_focus_position_and_draft(client, db, admin, mobile):
    from playwright.sync_api import expect

    _seed(db, 105)
    p = mobile
    _chat(p, client, admin, "en")
    chat = p.locator("#chatBox")
    expect(chat.locator(".m")).to_have_count(50)
    p.locator("#chatIn").fill("Still typing")
    p.evaluate("""() => {
      const box = $('chatBox');
      box.scrollTop=0;
      window.anchor=box.querySelector('.m');
      window.previousTop=anchor.getBoundingClientRect().top;
    }""")
    p.route("**/api/app/support?before_id=*", lambda route: route.abort(), times=1)
    earlier = p.locator("#chatOlder")
    earlier.click()
    expect(earlier).to_contain_text("Retry")
    earlier.click()
    expect(chat.locator(".m")).to_have_count(100)
    assert p.evaluate("anchor.isConnected && Math.abs(anchor.getBoundingClientRect().top-previousTop)<2")
    chat.evaluate("box=>box.scrollTop=0")
    earlier.click()
    expect(chat.locator(".m")).to_have_count(105)
    expect(earlier).to_have_count(0)
    expect(chat.locator(".m .tx").first).to_have_text("#0")
    assert chat.evaluate("""box=>[...box.querySelectorAll('.chat-day')].every(
      d=>d.nextElementSibling?.matches('.m') && d.previousElementSibling?.matches('.chat-day')!==true)""")
    p.locator("#chatIn").focus()
    assert client.post(f"/api/admin/support/{CUSTOMER}", headers=admin, json={"text": "Hello"}).is_success
    p.evaluate("loadSupport()")
    expect(chat.locator(".m")).to_have_count(106)
    expect(p.locator("#chatIn")).to_have_value("Still typing")
    expect(p.locator("#chatIn")).to_be_focused()
    expect(p.locator("#chatUpdate")).to_be_visible()
    p.locator("#chatUpdate").click()
    expect(chat.locator(".tx").last).to_have_text("Hello")


@browser
def test_unconfirmed_retry_survives_reload_and_preserves_new_draft(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    _chat(p, client, admin)
    p.set_viewport_size({"width": 320, "height": 390})
    # Server commits successfully but the response and immediate history refresh are lost.
    p.evaluate("""() => {
      window.original = API.call.bind(API);
      window.sent = [];
      API.call = async (path, opts) => {
        if (!path.startsWith('/api/app/support')) return original(path,opts);
        if (opts?.method === 'POST'){
          sent.push(opts.body);
          await original(path,opts);
        }
        throw Error('NetworkError');
      };
    }""")
    field = p.locator("#chatIn")
    field.fill("Не могу подключить телефон")
    p.locator("#chatBtn").click()
    expect(p.locator("#chatResend")).to_be_visible()
    rid = p.evaluate("sent[0].request_id")
    assert len(rid) == 32 and len(Fake.sent("sendMessage")) == 1
    field.fill("Следующий вопрос")
    assert p.evaluate("document.querySelector('#chatForget').getBoundingClientRect().right<=innerWidth")
    # Only reads fail after reopening. A manual retry must reuse the same identifier.
    p.route("**/api/app/support*", lambda r: r.abort() if r.request.method=="GET" else r.fallback())
    p.reload()
    expect(p.locator("#chatDelivery")).to_contain_text("Не могу подключить телефон")
    expect(field).to_have_value("Следующий вопрос")
    expect(p.locator("#chatBtn")).to_be_disabled()
    with p.expect_request(lambda r: r.url.endswith(PATH) and r.method=="POST") as again:
        p.locator("#chatResend").click()
    assert again.value.post_data_json["request_id"] == rid
    expect(p.locator("#chatBox .mine")).to_have_count(1)
    expect(p.locator("#chatDelivery")).to_be_hidden()
    expect(field).to_have_value("Следующий вопрос")
    expect(p.locator("#chatBtn")).to_be_enabled()
    assert len(Fake.sent("sendMessage")) == 1
    assert p.evaluate("!sessionStorage.getItem('vpn.chat.714021.pending')")


@browser
def test_resume_checks_receipt_without_automatic_resend(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    _chat(p, client, admin)
    p.evaluate("""() => {
      const original = API.call.bind(API);
      window.reads=0;
      API.call = async (path, opts) => {
        if (path.startsWith('/api/app/support')){
          if (opts?.method === 'POST'){
            await original(path,opts);
            __emitTelegram("deactivated");
            throw Error('NetworkError');
          }
          ++reads;
        }
        return original(path,opts);
      };
    }""")
    p.locator("#chatIn").fill("Локации")
    p.locator("#chatBtn").click()
    expect(p.locator("#chatDelivery")).to_be_visible()
    p.evaluate("window.dispatchEvent(new Event('online'))")
    assert p.evaluate("reads") == 0
    p.evaluate("__emitTelegram('activated')")
    expect(p.locator("#chatBox .mine")).to_have_count(1)
    expect(p.locator("#chatDelivery")).to_be_hidden()
    expect(p.locator("#chatIn")).to_have_value("")
    assert p.evaluate("reads") == 1 and len(Fake.sent("sendMessage")) == 1
    p.evaluate("closeSheet();window.dispatchEvent(new Event('online'))")
    assert p.evaluate("reads") == 1


@browser
def test_dismiss_retry_preserves_text_and_rejected_sends_remain_editable(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    _chat(p, client, admin, "en")
    field = p.locator("#chatIn")
    field.fill("Question")
    p.route("**/api/app/support", lambda r: r.fulfill(status=200, body="<html>unavailable</html>"), times=1)
    p.locator("#chatBtn").click()
    expect(p.locator("#chatDelivery")).to_be_visible()
    p.locator("#chatForget").click()
    expect(field).to_have_value("Question")
    p.route("**/api/app/support", lambda r: r.fulfill(status=429, json={"detail":"Slow down"}), times=1)
    with p.expect_response(lambda r: r.status==429):
        p.locator("#chatBtn").click()
    expect(p.locator("#chatBtn")).to_be_enabled()
    expect(p.locator("#chatDelivery")).to_be_hidden()
    expect(field).to_have_value("Question")
    assert not Fake.sent("sendMessage")


def test_inbox_literal_cyrillic_search_is_independent_of_db_locale(client, db, admin):
    from app.models import User, SupportMessage

    for i, (name, message) in enumerate([("Алёна", "VPN 100%_СЕТЬ"), ("Мария", "VPN 100XXСеть")]):
        person = User(tg_id=81000+i, first_name=name)
        db.add(person)
        db.flush()
        db.add(SupportMessage(user_id=person.id, text=message))
    db.commit()

    for query in ("АЛЁНА", "алЁна", "vpn 100%_сеть", "100%_СеТь"):
        result = client.get("/api/admin/support", params={"q": query}, headers=admin)
        assert result.is_success
        assert [r["tg_id"] for r in result.json()["threads"]] == [81000]
