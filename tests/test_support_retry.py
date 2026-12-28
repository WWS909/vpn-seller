"""Mini App delivery receipts, retries, and consistency with the Telegram chat."""

from concurrent.futures import ThreadPoolExecutor
import html
import re
from threading import Barrier

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from conftest import Fake, tg

PATH = "/api/app/support"
KEY = "mobile-1_send-0001"


def _send(client, uid, message="Question", key=KEY):
    return client.post(PATH, headers=tg(uid), json={"text": message, "request_id": key})


def _notices(uid=999):
    return [item for item in Fake.sent("sendMessage") if item["chat_id"] == uid]


def test_retry_after_reply_does_not_reopen_the_thread_or_resend(client, admin, db, monkeypatch):
    from app import support, support_ai
    from app.models import SupportMessage

    calls = []
    monkeypatch.setattr(support_ai, "take", lambda db, user, entry: calls.append(entry.id))
    monkeypatch.setattr(support, "MAX_PER_HOUR", 1)
    first = _send(client, 8911, " Question ").json()
    original = first["message_id"]
    assert first["messages"][0]["request_id"] == KEY
    assert client.get(PATH, headers=tg(8911)).json()["messages"] == first["messages"]
    assert _send(client, 8911, key="other-key").status_code == 429

    thread = "/api/admin/support/8911"
    reply = client.post(thread, headers=admin, json={"text": "Done"}).json()
    assert all("request_id" not in row for row in reply["messages"])
    assert client.post(thread + "/close", headers=admin).is_success
    retry = _send(client, 8911).json()
    assert retry["message_id"] == original
    assert retry["messages"][-1]["text"] == "Done"
    assert "request_id" not in retry["messages"][-1]
    assert _send(client, 8911, "Changed content").status_code == 409
    assert support.waiting(db) == 0 and db.query(SupportMessage).count() == 2
    assert calls == [original] and len(_notices()) == 1


def test_independent_sends_and_legacy_clients_are_not_collapsed(client):
    assert _send(client, 8912).is_success
    second = _send(client, 8913, "Different").json()
    assert [m["text"] for m in second["messages"]] == ["Different"]
    assert len(_send(client, 8912, key="another_key").json()["messages"]) == 2
    for _ in range(2):
        legacy = client.post(PATH, headers=tg(8912), json={"text": "Question"}).json()
        assert "message_id" not in legacy and "request_id" not in legacy["messages"][-1]
    assert len(legacy["messages"]) == 4 and len(_notices()) == 5


def test_malformed_send_ids_rejected_before_processing(client):
    for key in ["", "short", "x" * 65, "space in string", "русский-id", "invalid\n"]:
        assert _send(client, 8914, key=key).status_code == 422
    assert client.get(PATH, headers=tg(8914)).json()["messages"] == []
    assert not _notices()


@pytest.mark.parametrize("other", ["Question", "Different"])
def test_concurrent_sends_use_database_uniqueness(client, db, monkeypatch, other):
    from app import support
    from app.models import SupportMessage

    assert client.get(PATH, headers=tg(8915)).is_success
    barrier = Barrier(2)
    lookup = support._previous

    def race(*args):
        existing = lookup(*args)
        if existing is None:  # force BOTH requests past the pre-check before either INSERT
            barrier.wait(timeout=10)
        return existing

    monkeypatch.setattr(support, "_previous", race)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda msg: _send(client, 8915, msg), ["Question", other]))
    codes = sorted(r.status_code for r in responses)
    assert codes == ([200, 200] if other == "Question" else [200, 409])
    entry = db.query(SupportMessage).one()
    assert {r.json()["message_id"] for r in responses if r.is_success} == {entry.id}
    assert len(_notices()) == 1 and _notices()[0]["text"].endswith(entry.text)


def test_delayed_retry_outside_history_window_survives_restore(client, db):
    from app import backup
    from app.models import SupportMessage

    original = _send(client, 8916).json()["message_id"]
    uid = db.get(SupportMessage, original).user_id
    db.add_all(SupportMessage(user_id=uid, from_admin=True, text=f"Reply {i}") for i in range(67))
    db.commit()
    archive = backup.make(db)
    db.close()
    assert backup.restore(str(archive), force=True)["support_messages"] == 68
    retry = _send(client, 8916).json()
    assert retry["message_id"] == original and retry["has_more"] is True
    assert [m["text"] for m in retry["messages"]] == [f"Reply {i}" for i in range(17, 67)]
    assert len(_notices()) == 1


def test_upgrade_adds_and_repairs_index_without_touching_legacy_messages(tmp_path):
    from app import migrate

    engine = create_engine(f"sqlite:///{tmp_path}/old-support.db")
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE support_messages (id INTEGER PRIMARY KEY, user_id INTEGER, text TEXT)"))
            conn.execute(text("INSERT INTO support_messages (user_id, text) VALUES (1, 'same'), (1, 'same')"))
        assert "support_messages.request_id" in migrate.run(engine)
        with engine.begin() as conn:
            assert conn.execute(text("SELECT text, request_id FROM support_messages")).all() == [
                ("same", None), ("same", None)]
            conn.execute(text("DROP INDEX uq_support_user_request"))
        assert migrate.run(engine) == []
        insert = text("INSERT INTO support_messages (user_id, request_id) VALUES (1, 'test-key')")
        with engine.begin() as conn:
            conn.execute(insert)
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(insert)
    finally:
        engine.dispose()


def test_long_html_like_messages_are_delivered_in_full_in_both_directions(client, admin):
    question = "<&>" * 1332 + "🚀END"
    answer = "'<&>" * 999 + "🏁END"
    assert _send(client, 8917, question).is_success
    rows = client.get("/api/admin/support", headers=admin).json()["threads"]
    assert rows[0]["source"] == "app"
    reply = client.post("/api/admin/support/8917", headers=admin, json={"text": answer})
    assert [row["text"] for row in reply.json()["messages"]] == [question, answer]
    for uid, expected in [(999, question), (8917, answer)]:
        [out] = _notices(uid)
        assert out["text"].endswith(html.escape(expected))
        assert len(html.unescape(re.sub(r"<[^>]+>", "", out["text"]))) <= 4096
    assert client.get("/api/admin/support", headers=admin).json()["threads"][0]["source"] == "panel"


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_ai_handoff_with_a_full_length_question_keeps_note_and_customer_id(db, env, monkeypatch, lang):
    from app import core, support
    from app.models import SupportMessage, User

    monkeypatch.setattr(env, "default_lang", lang)
    customer = User(tg_id=2**63 - 1, first_name="A" * 128, username="B" * 64)
    db.add(customer)
    db.flush()
    entry = SupportMessage(user_id=customer.id, source="app", text="&" * 4000)
    db.add(entry)
    note = core.t(lang, "ai_handed")
    support.forward(db, customer, entry, note=note)
    [out] = _notices()
    visible = html.unescape(re.sub(r"<[^>]+>", "", out["text"]))
    assert len(visible) <= 4096 and visible.endswith(entry.text)
    assert str(customer.tg_id) in visible and note in visible


def test_network_error_is_not_a_block_and_neither_marks_answered(client, db, admin, monkeypatch):
    from app import notify, support
    from app.models import SupportMessage, User

    for uid in [403, 8918]:
        assert _send(client, uid).is_success
    blocked = client.post("/api/admin/support/403", headers=admin, json={"text": "Answer"})
    assert blocked.status_code == 409 and "blocked" in blocked.json()["detail"]
    monkeypatch.setattr(notify, "call", lambda *a, **kw: {"ok": False, "description": "timeout"})
    network = client.post("/api/admin/support/8918", headers=admin, json={"text": "Answer"})
    assert network.status_code == 502 and network.json()["detail"] == "delivery_failed"
    assert not db.query(User).filter_by(tg_id=8918).one().bot_blocked
    assert support.waiting(db) == 2 and db.query(SupportMessage).count() == 2
