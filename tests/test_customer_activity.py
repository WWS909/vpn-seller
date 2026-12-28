"""The Mini App feed exposes only recent, personal, read-only activity."""
import pytest
from sqlalchemy import event

from app import core, payments
from app.models import Payout, Receipt, RefReward, SupportMessage, Transaction, User
from app.routers import app_api
from conftest import tg


URL = "/api/app/activity"
END = 1_800_000_000
START = END - 30 * 86400
EMPTY = {"items": [], "has_more": False}


@pytest.fixture()
def owners(db, monkeypatch):
    monkeypatch.setattr(app_api, "now", lambda: END)
    monkeypatch.setattr(payments, "poll", lambda *a, **kw: pytest.fail("Reading activity polled a provider"))
    me = User(tg_id=86301, username="unchanged", bot_blocked=True)
    other = User(tg_id=86302)
    db.add_all([me, other])
    db.commit()
    return me, other


def feed(client, uid=86301):
    response = client.get(URL, headers=tg(uid, username="different"))
    assert response.is_success, response.text
    page = response.json()
    assert set(page) == {"items", "has_more"}
    return page


def test_read_only_authentication_and_missing_profile(client, db, owners):
    me, _ = owners
    assert client.get(URL).status_code == 401
    assert feed(client, 86303) == EMPTY
    assert not db.query(User).filter_by(tg_id=86303).first()
    assert feed(client) == EMPTY
    db.refresh(me)
    assert me.bot_blocked and me.username == "unchanged" and not me.app_opened_at


def test_successful_orders_use_delivery_time_and_public_receipt(client, db, owners, env, monkeypatch):
    me, other = owners
    monkeypatch.setattr(env, "nalog_inn", "500100732259")
    delivered = Transaction(user_id=me.id, kind="purchase", status="success", created_at=START - 100,
                            paid_at=END, days=30, devices=3, gateway="stars", stars=24, amount=99,
                            checkout_url="https://example.test/private", external_id="private-charge")
    legacy = Transaction(user_id=me.id, status="success", created_at=START, paid_at=0)
    db.add_all([delivered, legacy, Transaction(user_id=other.id, status="success", paid_at=END),
                Transaction(user_id=me.id, status="success", created_at=START - 1),
                Transaction(user_id=me.id, status="success", created_at=END, paid_at=END + 1)])
    db.add_all(Transaction(user_id=me.id, status=status, created_at=END, paid_at=END)
               for status in ("pending", "failed", "cancelled", "paid", "processing"))
    db.flush()
    db.add_all([Receipt(tx_id=delivered.id, status="sent", uuid="receipt-888"),
                Receipt(tx_id=legacy.id, status="skipped", uuid="hidden")])
    db.commit()

    page = feed(client)
    assert not page["has_more"]
    public = {tx["id"]: tx for tx in client.get("/api/app/orders", headers=tg(me.tg_id)).json()["items"]}
    assert page["items"] == [
        {"type": "order", "id": delivered.id, "at": END, "order": public[delivered.id]},
        {"type": "order", "id": legacy.id, "at": START, "order": public[legacy.id]},
    ]
    assert public[delivered.id]["receipt_url"].endswith("/500100732259/receipt-888/print")
    assert public[legacy.id]["receipt_url"] is None and "private" not in str(page)


def test_reply_is_only_the_latest_incoming_marker_when_support_is_enabled(client, db, owners):
    me, other = owners
    core.put(db, "support_enabled", "1")
    latest = SupportMessage(user_id=me.id, at=END - 1, from_admin=True, text="private reply",
                            admin_tg=123456, media="photo", refs="private ref")
    db.add_all([SupportMessage(user_id=me.id, at=END - 1, from_admin=True), latest,
                SupportMessage(user_id=me.id, at=END - 2, from_admin=True),
                SupportMessage(user_id=me.id, at=END, from_admin=False),
                SupportMessage(user_id=me.id, at=END + 1, from_admin=True),
                SupportMessage(user_id=other.id, at=END, from_admin=True)])
    db.commit()
    assert feed(client) == {"items": [{"type": "reply", "id": latest.id, "at": END - 1}], "has_more": False}
    core.put(db, "support_enabled", "0")
    assert feed(client) == EMPTY
    core.put(db, "support_enabled", "1")
    db.query(SupportMessage).filter_by(user_id=me.id, from_admin=True).update({"at": START - 1})
    db.commit()
    assert feed(client) == EMPTY


def test_rewards_and_closed_payouts_omit_sensitive_fields(client, db, owners):
    me, other = owners
    days = RefReward(referrer_id=me.id, referee_id=other.id, tx_id=701, days=3, amount=99, created_at=START)
    money = RefReward(referrer_id=me.id, referee_id=other.id, tx_id=702, money=2.25, amount=150, created_at=END)
    closed = [Payout(user_id=me.id, status=status, amount=45.25, currency="USD", created_at=START - 10,
                     done_at=END - i, details="private wallet", note="private note", done_by="operator")
              for i, status in enumerate(("paid", "cancelled", "rejected"), 1)]
    db.add_all([days, money, *closed,
                RefReward(referrer_id=other.id, referee_id=me.id, tx_id=703, days=11, created_at=END),
                RefReward(referrer_id=me.id, referee_id=other.id, tx_id=704, days=15, created_at=START - 1),
                Payout(user_id=other.id, status="paid", done_at=END),
                Payout(user_id=me.id, status="pending", done_at=END),
                Payout(user_id=me.id, status="paid", done_at=0),
                Payout(user_id=me.id, status="paid", done_at=START - 1)])
    db.commit()
    assert feed(client) == {"has_more": False, "items": [
        {"type": "reward", "id": money.id, "at": END, "days": 0, "money": 2.25},
        *[{"type": "payout", "id": p.id, "at": p.done_at, "amount": 45.25, "currency": "USD", "status": p.status}
          for p in closed],
        {"type": "reward", "id": days.id, "at": START, "days": 3, "money": 0},
    ]}


def test_activity_is_globally_bounded_stable_and_uses_narrow_queries(client, db, owners):
    me, other = owners
    orders = [Transaction(user_id=me.id, status="success", paid_at=END - 1) for _ in range(27)]
    db.add_all([*orders, Payout(user_id=me.id, status="paid", done_at=END - 1),
                RefReward(referrer_id=me.id, referee_id=other.id, tx_id=799, days=1, created_at=END - 1),
                SupportMessage(user_id=me.id, from_admin=True, at=END - 1)])
    db.commit()
    full = feed(client)
    assert len(full["items"]) == 30 and not full["has_more"]
    assert [item["type"] for item in full["items"]] == ["order"] * 27 + ["payout", "reply", "reward"]
    assert [item["id"] for item in full["items"][:27]] == [tx.id for tx in reversed(orders)]
    for i in range(40):
        db.add_all([Transaction(user_id=me.id, status="success", paid_at=START),
                    Payout(user_id=me.id, status="cancelled", done_at=START),
                    RefReward(referrer_id=me.id, referee_id=other.id, tx_id=800 + i, created_at=START)])
    db.add(SupportMessage(user_id=me.id, from_admin=True, at=END))
    db.commit()
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(" ".join(statement.lower().split()))

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        recent = feed(client)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert recent == feed(client) and recent["has_more"] and len(recent["items"]) == 30
    assert recent["items"][0]["at"] == END and recent["items"][0]["type"] == "reply"
    assert recent["items"][1:29] == full["items"][:28]
    assert all(sql.startswith("select ") for sql in statements)
    for table in ("transactions", "support_messages", "payouts", "ref_rewards"):
        query, = [sql for sql in statements if f"from {table} " in sql]
        assert " limit " in query and "join users" not in query
        assert not any(col in query for col in ("checkout_url", "external_id", "admin_tg", ".text", ".details",
                                               ".note", ".referee_id", "ref_rewards.tx_id"))
