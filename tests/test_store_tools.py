"""Regression tests for opt-in pricing, private notes and server operations."""
from conftest import tg

LEVELS = {"enabled": True, "currency": "RUB", "levels": [
    {"name": "A", "threshold": 0, "percent": 0},
    {"name": "B", "threshold": 1000, "percent": 10}]}


def test_loyalty_best_discount_currency_and_price_isolation(client, db, admin):
    from app import billing, marketing
    from app.models import User, Plan, Transaction, Promo, Server

    u, v = User(tg_id=383721), User(tg_id=383722)
    p = Plan(name="Standard", price=500, devices=2, days=30)
    db.add_all([p, u, v, Server(name="s", url="https://shop.test"), Promo(code="SPECIAL", value=30)])
    db.flush()
    db.add_all(Transaction(user_id=u.id, status=state, currency=currency, amount=amount,
                           kind=kind, method=method, gateway=gateway)
               for state, currency, amount, kind, method, gateway in [
        ("success", "RUB", 1000, "purchase", "card", "platega"),
        ("success", "USD", 555, "purchase", "card", "platega"),
        ("success", "RUB", 555, "gift", "card", "platega"),
        ("pending", "RUB", 555, "purchase", "stars", "stars"),
        ("success", "RUB", 555, "purchase", "card", "test"),
        ("success", "RUB", 555, "purchase", "balance", "balance")])
    db.commit()
    url = "/api/admin/sale/loyalty"
    assert not client.get(url, headers=admin).json()["enabled"]
    assert billing.quote(db, u, p)["amount"] == 500
    assert client.put(url, json=LEVELS, headers=admin).is_success
    member = client.get("/api/app/me", headers=tg(u.tg_id)).json()
    assert member["loyalty"]["spent"] == 1000 and member["loyalty"]["next"] is None
    assert billing.quote(db, u, p)["amount"] == 450
    assert billing.quote(db, v, p)["amount"] == 500
    assert billing.quote(db, u, p, kind="gift")["amount"] == 500
    marketing.give_offer(db, u, 10, 7, "manual")
    quote = billing.quote(db, u, p)
    assert quote["discount_source"] == "loyalty" and not quote["offer_id"]
    marketing.set_sale(db, 15)
    assert billing.quote(db, u, p)["amount"] == 425
    assert billing.quote(db, u, p, promo_code="SPECIAL")["amount"] == 350
    endpoint = f"/api/admin/users/{u.tg_id}"
    assert client.put(endpoint+"/deal", headers=admin, json={
        "plan_id": p.id, "price": 400, "currency": "RUB"}).is_success
    assert client.post(endpoint+"/offer", headers=admin, json={"percent": 20, "days": 3}).is_success
    db.refresh(u)
    assert billing.quote(db, u, p)["amount"] == 320
    assert billing.quote(db, u, p, kind="gift")["amount"] == 425
    assert billing.quote(db, v, p)["amount"] == 425
    assert db.get(Plan, p.id).price == 500
    tx = billing.new_order(db, u, "purchase", "stars", plan=p)
    assert tx.discount_saved == 180 and tx.amount == 320
    assert client.get("/api/app/me", headers=tg(v.tg_id)).json()["personal_plan"] is None
    assert client.get("/api/app/me", headers=tg(u.tg_id)).json()["personal_plan"]["price"] == 400
    assert client.put(endpoint+"/deal", headers=admin, json={"currency": "RUB"}).is_success
    db.refresh(u)
    assert billing.quote(db, u, p)["amount"] == 400


def test_private_notes_and_role_boundaries(client, db, admin):
    from app.models import User, Log, Plan
    from test_team_probe_blacklist import _member_token

    u = User(tg_id=383723)
    db.add(u)
    db.commit()
    endpoint = f"/api/admin/users/{u.tg_id}"
    client.post("/api/admin/team", headers=admin, json={"tg_id": 7600443, "sections": ["people"]})
    staff = {"Authorization": "Bearer " + _member_token(client, 7600443).json()["token"]}
    note = "private-note-123"
    assert client.put(endpoint+"/note", headers=staff, json={"note": note}).is_success
    assert client.get(endpoint, headers=staff).json()["account"]["note"] == note
    assert note not in client.get("/api/app/me", headers=tg(u.tg_id)).text
    assert all(note not in row.details for row in db.query(Log))
    assert client.get(endpoint+"/events", headers=staff).json()["items"][0]["kind"] in ("opened", "note", "signup")
    assert client.post(endpoint+"/offer", headers=staff, json={"percent": 20, "days": 3}).status_code == 403
    assert client.put(endpoint+"/vip-style", headers=staff, json={"enabled": True}).status_code == 403
    assert client.put(endpoint+"/deal", headers=staff, json={"currency": "RUB"}).status_code == 403
    assert client.put("/api/admin/sale/loyalty", headers=staff, json=LEVELS).status_code == 403
    p = db.query(Plan).filter_by(is_trial=False).first()
    for amount in (0, p.price+1, 1.123):
        assert client.put(endpoint+"/deal", headers=admin, json={
            "plan_id": p.id, "price": amount, "currency": "RUB"}).status_code == 400
    for levels in (LEVELS["levels"]*2, LEVELS["levels"][::-1]):
        assert client.put("/api/admin/sale/loyalty", headers=admin, json={**LEVELS, "levels": levels}).status_code == 400


def test_server_history_gaps_maintenance_and_retention(client, admin, db, monkeypatch):
    from app import fleet, jobs
    from app.models import Server, ServerSample, now

    stamp = now()
    monkeypatch.setattr(fleet, "now", lambda: stamp)
    s = Server(name="East", url="https://shop.test", online=32, capacity=80, online_at=stamp)
    db.add(s)
    db.flush()
    for i in range(24):
        db.add(ServerSample(server_id=s.id, at=stamp-i*3600, online=32-i if i != 2 else None,
                            available=int(i != 4) if i != 3 else None, maintenance=i == 3))
    db.add(ServerSample(server_id=s.id, at=stamp-32*86400, online=300, available=1))
    db.commit()
    url = "/api/admin/servers/history"
    assert client.get(url+"?days=9", headers=admin).status_code == 400
    item = client.get(url, headers=admin).json()["items"][0]
    assert item["checks"] == 23 and item["uptime"] == round(100*22/23, 2)
    assert item["peak"] == 32 and item["forecast"]["hours"] == 48
    assert [r["avg"] for r in item["points"][-4:]] == [None, None, 31, 32]
    for days in (7, 30):
        assert client.get(url+f"?days={days}", headers=admin).json()["items"][0]["forecast"] is None
    jobs.job_cleanup(db)
    assert db.query(ServerSample).count() == 24
    window = f"/api/admin/servers/{s.id}/maintenance"
    assert client.put(window, headers=admin, json={"start":stamp+20, "end":stamp}).status_code == 400
    assert client.put(window, headers=admin, json={"start":stamp, "end":stamp+200}).is_success
    assert client.get("/api/app/config").json()["servers"][0]["maintenance_until"] == stamp+200
    assert client.get(url, headers=admin).json()["items"][0]["forecast"] is None
    assert client.put(window, headers=admin, json={"start":0, "end":0}).is_success


def test_first_import_balancing_preserves_usable_fallbacks(client, admin, db):
    from app import fleet
    from app.models import Server, User, now

    stamp = now()
    a, b, c = [Server(name=str(i), url="https://shop.test", online=n, capacity=50, online_at=stamp,
                      bypass=i==2) for i, n in enumerate((50, 2, 0))]
    u = User(tg_id=783102)
    db.add_all([a,b,c,u])
    db.commit()
    links = {x.id:["key"] for x in (a,b,c)}
    info = {}
    assert fleet.order_links(db,u,[a,b,c],links,info) == [a,b,c] and not info
    assert client.put("/api/admin/servers/balance", headers=admin, json={"enabled":True}).is_success
    assert fleet.order_links(db,u,[a,b,c],links,info) == [b,a,c]
    assert info["preferred"] == b.id
    u.first_import_at = stamp
    assert fleet.order_links(db,u,[a,b,c],links,{}) == [a,b,c]
    u.preferred_server_id = b.id
    b.maintenance_from, b.maintenance_until = stamp-1, stamp+60
    assert fleet.order_links(db,u,[a,b,c],links,{}) == [a,c]
    assert fleet.order_links(db,u,[b,c],links,{}) == [b,c]
    assert fleet.order_links(db,u,[a,b,c],{b.id:["key"]},{}) == [a,b,c]
    assert fleet.order_links(db,u,[a,b,c],links,{})[0] == a
    b.maintenance_until = stamp-1
    assert fleet.order_links(db,u,[a,b,c],links,{}) == [b,a,c]


def test_premium_styling_keeps_limits_and_tiny_prices_stay_paid(client, admin, db):
    from app import billing, marketing
    from app.models import User, Plan, now

    until = now() + 25000
    u = User(tg_id=7995821, expires_at=until, device_limit=2)
    p = Plan(name="Small", days=1, devices=2, price=1)
    db.add_all([u, p])
    db.commit()
    endpoint = f"/api/admin/users/{u.tg_id}/vip-style"
    assert client.put(endpoint, headers=admin, json={"enabled": True}).is_success
    me = client.get("/api/app/me", headers=tg(u.tg_id)).json()
    assert me["vip_style"] and not me["vip"] and not me["is_admin"]
    assert me["expires_at"] == until and me["device_limit"] == 2
    marketing.give_offer(db, u, 40, 1, "manual")
    assert billing.quote(db, u, p)["amount"] == 1
    assert client.put(endpoint, headers=admin, json={"enabled": False}).is_success
    assert not client.get("/api/app/me", headers=tg(u.tg_id)).json()["vip_style"]
