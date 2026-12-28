"""Full-history customer figures and concurrent operator notes."""


def test_customer_payments_and_delivery_are_not_limited_to_last_thirty(client, db, admin):
    from app.models import Transaction, User, now

    user, other = User(tg_id=837101), User(tg_id=837102)
    db.add_all([user, other])
    db.flush()
    stamp = now() - 60

    def order(status, amount=999, currency="USD", **kwargs):
        return Transaction(user_id=user.id, status=status, amount=amount, currency=currency, **kwargs)

    db.add_all([
        order("paid"), order("paid", 0, "RUB", method="gift"), order("processing"),
        order("pending"), order("cancelled"), order("failed"),
        order("success", 0), order("success", gateway="test"), order("success", receipt_hold=True),
        order("success", 4.25, paid_at=stamp - 1), order("success", 0.35, paid_at=stamp),
        Transaction(user_id=other.id, status="paid", amount=100),
        Transaction(user_id=other.id, status="success", currency="EUR", amount=250),
    ])
    db.add_all(order("success", 10, "RUB", method="balance", paid_at=stamp) for _ in range(32))
    db.commit()

    data = client.get("/api/admin/users/837101", headers=admin).json()
    assert len(data["orders"]) == 30 and all(x["currency"] == "RUB" for x in data["orders"])
    assert data["order_summary"] == {
        "payments": [
            {"currency": "RUB", "amount": 320, "count": 32, "completed_at": stamp},
            {"currency": "USD", "amount": 4.60, "count": 2, "completed_at": stamp},
        ],
        "waiting": 2, "processing": 1,
    }


def test_stale_note_save_does_not_overwrite_another_edit(client, db, admin):
    from app.models import User

    db.add(User(tg_id=837103))
    db.commit()
    url = "/api/admin/users/837103"
    assert client.put(url + "/note", headers=admin, json={"note": "First", "previous": ""}).is_success
    conflict = client.put(url + "/note", headers=admin, json={"note": "Stale", "previous": ""})
    assert conflict.status_code == 409
    assert client.get(url, headers=admin).json()["account"]["note"] == "First"
    assert client.put(url + "/note", headers=admin, json={"note": "", "previous": "First"}).is_success
    # Old versions of the panel submit just the new note.
    assert client.put(url + "/note", headers=admin, json={"note": " Legacy "}).is_success
    assert client.get(url, headers=admin).json()["account"]["note"] == "Legacy"
