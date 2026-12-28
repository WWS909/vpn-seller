"""Personal history filters operate on visible orders before pagination."""
import pytest

from app.models import Receipt, Transaction, User
from conftest import tg


ORDERS = "/api/app/orders"
EMPTY = {"items": [], "next_before": None}


def history(client, owner, **filters):
    response = client.get(ORDERS, headers=tg(owner), params=filters)
    assert response.is_success, response.text
    page = response.json()
    assert set(page) == {"items", "next_before"}
    return page


def test_history_id_respects_ownership_and_status_without_polling(client, db, env, monkeypatch):
    from app import payments

    monkeypatch.setattr(payments, "poll", lambda *a, **kw: pytest.fail("History polled the gateway"))
    monkeypatch.setattr(env, "nalog_inn", "500100732259")
    owner = User(tg_id=84001)
    db.add(owner)
    db.flush()
    orders = {s: Transaction(user_id=owner.id, kind="gift", status=s, method="card",
                             checkout_url="https://example.test/checkout", external_id="private-reference")
              for s in ("pending", "failed", "paid", "processing", "success")}
    db.add_all(orders.values())
    db.flush()
    number = orders["success"].id
    db.add(Receipt(tx_id=number, status="sent", uuid="receipt-189"))
    db.commit()

    assert client.get(ORDERS, params={"order_id": number}).status_code == 401
    assert history(client, 84002, order_id=number) == EMPTY
    assert history(client, 84001, order_id=2**63 - 1) == EMPTY
    assert history(client, 84001, before=2**63 - 1)["items"][0]["id"] == number
    for status in ("pending", "failed"):
        assert history(client, 84001, order_id=orders[status].id) == EMPTY
    assert history(client, 84001, order_id=number, kind="devices") == EMPTY
    assert history(client, 84001, order_id=number, status="waiting") == EMPTY
    assert history(client, 84001, order_id=number, before=number) == EMPTY
    page = history(client, 84001, order_id=number, kind="gift", status="success", before=number + 1)
    assert page["next_before"] is None
    item, = page["items"]
    assert item["id"] == number and item["receipt_url"].endswith("/500100732259/receipt-189/print")
    assert not {"checkout_url", "external_id", "user_id"} & item.keys()
    waiting = history(client, 84001, status="waiting")
    assert [item["status"] for item in waiting["items"]] == ["processing", "paid"]
    assert all(item["receipt_url"] is None for item in waiting["items"])


def test_history_filters_apply_before_page_limit_and_cursor(client, db):
    owner, other = User(tg_id=84003), User(tg_id=84004)
    db.add_all([owner, other])
    db.flush()
    matches = []
    for i in range(24):
        status = "paid" if i % 2 else "processing"
        matches.append(Transaction(user_id=owner.id, kind="traffic", status=status))
        db.add_all([matches[-1], Transaction(user_id=owner.id, kind="traffic", status="success"),
                    Transaction(user_id=other.id, kind="traffic", status=status),
                    Transaction(user_id=owner.id, kind="devices", status=status)])
    db.flush()
    ids = [item.id for item in reversed(matches)]
    db.commit()

    filters = {"kind": "traffic", "status": "waiting"}
    first = history(client, 84003, **filters)
    assert [item["id"] for item in first["items"]] == ids[:20]
    assert first["next_before"] == ids[19]
    db.add(Transaction(user_id=owner.id, kind="traffic", status="paid"))
    db.commit()
    last = history(client, 84003, **filters, before=first["next_before"])
    assert [item["id"] for item in last["items"]] == ids[20:]
    assert last["next_before"] is None
    assert history(client, 84003, **filters, order_id=ids[-1])["items"] == last["items"][-1:]


def test_history_known_kinds_and_invalid_filters(client, db):
    owner = User(tg_id=84005)
    db.add(owner)
    db.flush()
    kinds = ("purchase", "gift", "devices", "traffic", "bypass")
    db.add_all(Transaction(user_id=owner.id, kind=kind, status="success") for kind in kinds)
    db.commit()
    assert len(history(client, 84005)["items"]) == len(kinds)
    for kind in kinds:
        item, = history(client, 84005, kind=kind)["items"]
        assert item["kind"] == kind

    invalid = {"order_id": ("", "0", "-1", "1.5", "#12", 2**63), "before": (-1, 2**63),
               "kind": ("", "other", "purchase,gift"), "status": ("", "paid", "processing", "pending", "all")}
    for key, values in invalid.items():
        for value in values:
            response = client.get(ORDERS, headers=tg(84005), params={key: value})
            assert response.status_code == 422, (key, value, response.text)


def test_admin_search_high_order_number_returns_no_match(client, admin):
    response = client.get("/api/admin/orders", headers=admin,
                          params={"order_id": 2**63 - 1, "status": "all"})
    assert response.is_success
    assert response.json()["total"] == 0
    assert response.json()["items"] == []
