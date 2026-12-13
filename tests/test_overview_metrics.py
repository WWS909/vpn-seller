"""The owner's totals, filters and detail lists must agree."""
import datetime as dt


def test_calendar_days_and_previous_period(client, admin, db, monkeypatch):
    from app.models import Transaction, User
    from app.routers import admin_api

    clock = dt.datetime(2026, 3, 31, 11, 45)
    ts = int(clock.timestamp())
    monkeypatch.setattr(admin_api, "now", lambda: ts)
    user = User(tg_id=214141)
    db.add(user)
    db.flush()
    first = int(dt.datetime(2026, 3, 2).timestamp())
    for at, amount, status in [(first - 1, 100, "success"), (first, 10, "success"), (ts, 0, "success"),
                               (ts, 15.42, "success"), (ts, 4.58, "success"), (ts, 40, "pending")]:
        db.add(Transaction(user_id=user.id, paid_at=at, amount=amount, status=status))
    db.commit()
    data = client.get("/api/admin/overview", headers=admin).json()
    days = data["revenue_days"]
    assert len(days) == 30
    assert days[0] == {"day": "2026-03-02", "amount": 10, "orders": 1}
    assert days[-1] == {"day": "2026-03-31", "amount": 20, "orders": 2}
    assert data["revenue_prev"] == 100
    assert data["revenue_today"] == 20
    assert data["orders_month"] == 3 and data["avg_check"] == 10
    assert data["revenue_month"] == sum(d["amount"] for d in days) == 30
    assert client.get("/api/admin/analytics?days=30", headers=admin).json()["revenue"] == 30


def test_customer_lists_consistent_with_plan_split(client, admin, db, monkeypatch):
    from app.models import User, Plan, now
    from app.routers import admin_api
    from app.vip import FOREVER

    ts = now()
    monkeypatch.setattr(admin_api, "now", lambda: ts)
    plan = db.query(Plan).first()
    for i, seconds in enumerate([3600, 259200, 259201, 0, -1, 3600, 3600, FOREVER - ts]):
        db.add(User(tg_id=15001 + i, expires_at=ts + seconds, plan_id=plan.id if i else None,
                    is_blocked=i == 5, traffic_blocked=i == 6))
    db.commit()
    overview = client.get("/api/admin/overview", headers=admin).json()
    assert overview["active"] == sum(p["count"] for p in overview["plans"]) == 3
    assert any(not p["name"] and p["count"] == 1 for p in overview["plans"])
    assert overview["expiring"] == 2
    assert client.get("/api/admin/users?status=active", headers=admin).json()["total"] == 3
    soon = client.get("/api/admin/users?status=expiring", headers=admin).json()
    assert [u["tg_id"] for u in soon["items"]] == [15001, 15002]


def test_total_independent_of_history_and_literal_user_search(client, db, admin):
    from app.models import Transaction, User

    person = User(tg_id=22001, username="hello_world")
    db.add_all([person, User(tg_id=22002, username="helloXworld")])
    db.flush()
    db.add_all(Transaction(user_id=person.id, status="success", amount=10.5) for _ in range(35))
    db.add(Transaction(user_id=person.id, status="paid", amount=999))
    db.commit()
    details = client.get("/api/admin/users/22001", headers=admin).json()
    assert len(details["orders"]) == 30 and details["spent"] == 367.5
    for text, count in [("@hello_world", 1), ("%", 0), ("HELLO", 2), ("9" * 90, 0), ("²", 0), ("22002", 1)]:
        result = client.get("/api/admin/users", params={"q": text}, headers=admin)
        assert result.status_code == 200 and result.json()["total"] == count
