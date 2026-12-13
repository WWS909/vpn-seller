"""Price confirmation, order drill-down and support inbox regressions."""
import datetime as dt

from conftest import tg


def test_checkout_rejects_changed_terms_before_invoicing(client, db, monkeypatch):
    from app import payments
    from app.models import Plan, Server, Transaction

    plan = Plan(name="75 days", days=75, devices=2, price=360, traffic_gb=75, bypass_gb=4)
    db.add_all([plan, Server(name="Test", url="https://shop.test")])
    db.commit()
    headers = tg(478915)
    sent = []

    def invoice(db, tx, user):
        sent.append(tx.id)
        return {"type": "invoice"}

    monkeypatch.setattr(payments, "start", invoice)
    body = {"plan_id": plan.id, "method": "stars", "devices": 3}
    cfg = client.get("/api/app/config").json()
    quote = client.post("/api/app/quote", json=body, headers=headers).json()
    assert quote["amount"] == 360 + 2 * cfg["device_price"]
    expected = dict(amount=quote["amount"], currency=cfg["currency"], days=75,
                    devices=3, traffic_gb=75, bypass_gb=4)
    for field, changed in dict(amount=1, currency="ZZZ", days=74, devices=2, traffic_gb=50, bypass_gb=5).items():
        body["expected"] = {**expected, field: changed}
        response = client.post("/api/app/order", json=body, headers=headers)
        assert response.status_code == 409, response.text
    assert not sent and db.query(Transaction).count() == 0
    body["expected"] = expected
    response = client.post("/api/app/order", json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert sent == [response.json()["order_id"]]
    assert db.query(Transaction).one().amount == expected["amount"]


def test_calendar_drilldown_and_customer_scopes(client, admin, db, monkeypatch):
    from app.models import User, Transaction
    from app.routers import admin_api

    today = dt.datetime(2026, 2, 12)
    start = int(today.timestamp())
    end = int((today + dt.timedelta(days=1)).timestamp())
    monkeypatch.setattr(admin_api, "now", lambda: end + 10)
    person, other = User(tg_id=9001), User(tg_id=9002)
    db.add_all([person, other])
    db.flush()
    for u, at, status, amount in [(person, start-1, "success", 120), (person, start, "success", 100),
                                  (other, end-1, "success", 99), (other, end, "success", 120),
                                  (person, start, "pending", 100), (person, start, "paid", 100),
                                  (person, start, "success", 0), (person, end+11, "success", 100)]:
        db.add(Transaction(user_id=u.id, amount=amount, paid_at=at, status=status))
    db.commit()

    def orders(**params):
        response = client.get("/api/admin/orders", params=params, headers=admin)
        assert response.status_code == 200, response.text
        return response.json()

    point = client.get("/api/admin/overview", headers=admin).json()["revenue_days"][-2]
    paid = orders(paid_day=point["day"])
    assert orders(paid_day=point["day"], limit=1, offset=1)["revenue"] == 199
    assert paid["items"][-1]["shop_time"] == "12.02, 00:00"
    assert point["orders"] == paid["total"] == 2
    assert point["amount"] == sum(o["amount"] for o in paid["items"]) == 199
    assert orders(paid_day=point["day"], tg_id=9002)["total"] == 1
    assert orders(paid_day="2026-02-13")["total"] == 1
    assert orders(status="paid", tg_id=9001)["total"] == 1
    assert orders(status="unpaid", tg_id=9002)["total"] == 0
    assert orders(tg_id=10**24)["total"] == 0
    assert client.get("/api/admin/orders?paid_day=2026-02-31", headers=admin).status_code == 422


def test_inbox_filters_before_paging_and_handles_cyrillic(client, admin, db):
    from app.models import User, SupportMessage

    people = [User(tg_id=102000+i, first_name="Алёна" if i == 0 else "Игорь", username=f"person_{i}",
                   support_at=10+i, support_answered_at=0 if not i else 10+i) for i in range(105)]
    db.add_all(people)
    db.flush()
    db.add_all(SupportMessage(user_id=u.id, at=10+i, text="СКИДКА 10%" if i == 0 else "закрыто")
               for i, u in enumerate(people))
    db.commit()

    def inbox(**params):
        response = client.get("/api/admin/support", headers=admin, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    first = inbox()
    assert first["waiting"] == 1 and first["has_more"]
    assert first["threads"][0]["tg_id"] == 102000
    last = inbox(offset=100)
    assert len(last["threads"]) == 5 and not last["has_more"]
    assert len({r["tg_id"] for r in first["threads"]+last["threads"]}) == 105
    for q in ("алЁна", "@person_0", "скидка", "10%", "102000", "%"):
        assert [r["tg_id"] for r in inbox(q=q)["threads"]] == [102000]
    assert inbox(unanswered=True, q="закрыто")["threads"] == []
    assert inbox(q="9"*24)["threads"] == []
    assert len(inbox(unanswered=True)["threads"]) == 1
    assert client.get("/api/admin/users", headers=admin, params={"q": "АЛЁНА"}).json()["total"] == 1


def test_fresh_questions_and_stale_ai_responses(client, db, monkeypatch):
    from app import support, support_ai
    from app.models import User

    u = User(tg_id=881123, support_answered_at=500)
    db.add(u)
    db.commit()
    monkeypatch.setattr(support, "now", lambda: 500)
    monkeypatch.setattr(support, "forward", lambda *a, **kw: None)
    monkeypatch.setattr(support_ai, "take", lambda *a: False)
    first = support.incoming(db, u, text="first", source="app")
    assert support.waiting(db) == 1
    support.close(db, u)
    assert support.waiting(db) == 0
    second = support.incoming(db, u, text="second", source="app")
    assert support.waiting(db) == 1
    sent = []
    monkeypatch.setattr(support, "answer", lambda *a, **kw: sent.append(kw["text"]))
    monkeypatch.setattr(support_ai, "respond", lambda *a: ("response", False))
    support_ai._work(u.id, first.id)
    assert not sent
    support_ai._work(u.id, second.id)
    assert sent == ["response"]
    support.close(db, u)
    monkeypatch.setattr(support_ai, "respond", lambda *a: ("handoff", True))
    support_ai._work(u.id, second.id)
    assert sent == ["response"]
