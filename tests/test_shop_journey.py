from conftest import tg
from app.models import Server, Transaction, User, now


def test_only_customer_can_resume_their_existing_invoice(client, db):
    owner, other = tg(83001), tg(83002)
    client.get("/api/app/me", headers=owner)
    user = db.query(User).filter_by(tg_id=83001).one()
    tx = Transaction(user_id=user.id, kind="purchase", plan_id=3, devices=2, amount=100,
                     method="stars", gateway="stars", checkout_url="https://t.me/example")
    db.add(tx)
    db.commit()
    assert client.get("/api/app/me", headers=owner).json()["pending_checkout"]["id"] == tx.id
    assert client.get("/api/app/me", headers=other).json()["pending_checkout"] is None
    path = f"/api/app/order/{tx.id}"
    assert client.get(path, headers=other).status_code == 404
    assert client.get(path, headers=owner).json()["pay"]["link"] == tx.checkout_url
    assert client.post(path + "/dismiss", headers=other).status_code == 404
    assert client.post(path + "/dismiss", headers=owner).json()["status"] == "pending"
    assert client.get("/api/app/me", headers=owner).json()["pending_checkout"] is None
    tx.status = "success"
    db.commit()
    assert client.get("/api/app/me", headers=owner).json()["pending_checkout"] is None
    assert "pay" not in client.get(path, headers=owner).json()


def test_location_alternative_tracks_server_availability(client, db):
    primary = Server(name="Berlin", url="https://example.test", incident=True)
    alternate = Server(name="Helsinki", url="https://example.test")
    db.add_all([primary, alternate])
    db.flush()
    primary.alternate_id = alternate.id
    db.commit()

    def public():
        return next(s for s in client.get("/api/app/config").json()["servers"] if s["name"] == "Berlin")

    assert public()["alternate"] == "Helsinki"
    assert public()["alternate_id"] == alternate.id
    alternate.vpn_down_at = now()
    db.commit()
    assert public()["incident"] and not public()["alternate"]
    assert public()["alternate_id"] is None
    alternate.vpn_down_at = 0
    alternate.maintenance_from = now() - 5
    alternate.maintenance_until = now() + 60
    db.commit()
    assert public()["alternate_id"] is None
    alternate.maintenance_until = 0
    alternate.incident = True
    db.commit()
    assert public()["alternate_id"] is None
    alternate.incident = False
    primary.incident = False
    db.commit()
    assert not public()["incident"] and public()["alternate_id"] is None


def test_first_import_requires_real_keys(client, db, monkeypatch):
    from app import access
    headers = tg(83004)
    client.get("/api/app/me", headers=headers)
    user = db.query(User).filter_by(tg_id=83004).one()
    user.expires_at = now() + 86400
    db.commit()
    keys = []
    monkeypatch.setattr(access, "collect_links", lambda *args, **kwargs: keys.copy())
    monkeypatch.setattr(access, "register_device", lambda *args: None)
    access.subscription(db, user, {})
    assert not client.get("/api/app/me", headers=headers).json()["first_import_at"]
    keys.append("vless://example")
    access.subscription(db, user, {})
    assert client.get("/api/app/me", headers=headers).json()["first_import_at"] == user.first_import_at > 0


def test_named_style_is_a_copy_of_the_parts(client, admin):
    path = "/api/admin/theme"
    original = client.get(path, headers=admin).json()["look"]
    parts = dict(preset="custom", accent="#AABBCC", surface="black", font="golos", fontCustom="",
                 layout="clean", home="devices", icons="regular", cards="solid", buttons="stitch",
                 backdrop="gingham", navbar="wave", radius="round", motion="calm", effect="none",
                 enter="rise", art="none", top="auto", topColor="", mode="auto", celebrate="check",
                 splashKind="auto", homeLocations="1", homeShortcuts="0", haptics="0", splash="1",
                 splash_mark="logo", splash_plate="auto", splash_size="m", splash_color="style",
                 splash_bg="app", splash_name="auto", splash_speed="normal")
    created = client.post(path + "/styles", headers=admin, json={"name": "BRIDGE", "parts": parts})
    assert created.status_code == 200
    current = client.get(path, headers=admin).json()
    assert current["saved_styles"] == [created.json()]
    assert current["look"] == original
    plan = client.get("/api/admin/sources", headers=admin).json()["plans"][0]
    style_id = created.json()["id"]
    source = client.post("/api/admin/sources", headers=admin, json={
        "name": "Partner", "plan_id": plan["id"], "style_id": style_id}).json()
    config_url = "/api/app/config?source=" + source["code"]
    offer = client.get(config_url).json()["source_offer"]
    assert offer["plan_id"] == plan["id"] and offer["look"]["attrs"]["buttons"] == "stitch"
    parts["buttons"] = "spine"
    edit_url = path + "/styles/" + str(style_id)
    assert client.put(edit_url, json={"parts": parts}).status_code in (401, 403)
    assert client.put(edit_url, headers=admin, json={"parts": parts}).status_code == 200
    updated = client.get(path, headers=admin).json()
    assert updated["saved_styles"] == [{"id": style_id, "name": "BRIDGE", "parts": parts, "source_count": 1}]
    assert updated["look"] == original
    assert client.get(config_url).json()["source_offer"]["look"]["attrs"]["buttons"] == "spine"
    parts["buttons"] = "unknown"
    assert client.put(edit_url, headers=admin, json={"parts": parts}).status_code == 400
    assert client.get(config_url).json()["source_offer"]["look"]["attrs"]["buttons"] == "spine"
    assert client.post(path + "/styles", headers=admin, json={"name": "X", "parts": parts}).status_code == 400
    assert client.delete(path + "/styles/" + str(created.json()["id"]), headers=admin).status_code == 200
    assert not client.get(path, headers=admin).json()["saved_styles"]
    assert client.get(config_url).json()["source_offer"] == {"plan_id": plan["id"]}


def test_device_slot_and_funnel_require_delivered_keys(client, admin, db, monkeypatch):
    from app import access
    from app.models import Device

    headers = tg(83015)
    client.get("/api/app/me", headers=headers)
    user = db.query(User).filter_by(tg_id=83015).one()
    user.expires_at, user.device_limit = now() + 86400, 1
    db.commit()
    path = "/sub/" + user.sub_token
    keys = []
    monkeypatch.setattr(access, "collect_links", lambda *args, **kw: keys.copy())
    assert client.get(path, headers={"X-HWID": "tablet"}).status_code == 200
    db.refresh(user)
    assert not user.connected_at and not user.first_import_at and db.query(Device).count() == 0
    keys.append("vless://example")
    assert client.get(path, headers={"X-HWID": "phone", "X-Device-Model":"Pixel"}).status_code == 200
    me = client.get("/api/app/me", headers=headers).json()
    assert me["first_import_at"] and me["devices"][0]["last_import_at"]
    did = me["devices"][0]["id"]
    url = f"/api/app/devices/{did}/name"
    assert client.put(url, headers=tg(83016), json={"name":"Other"}).status_code == 404
    assert client.put(url, headers=headers, json={"name":"  Мой   телефон "}).json()["nickname"] == "Мой телефон"
    client.get(path, headers={"X-HWID": "phone", "X-Device-Model": "Pixel 8"})
    device = client.get("/api/app/me", headers=headers).json()["devices"][0]
    assert device["model"] == "Pixel 8" and device["nickname"] == "Мой телефон"
    client.post(f"/api/app/devices/{did}/forget", headers=headers)
    assert client.get("/api/app/me", headers=headers).json()["removed_devices"][0]["nickname"] == "Мой телефон"
    assert client.post(f"/api/app/devices/{did}/restore", headers=headers).status_code == 200
    assert client.put(url, headers=headers, json={"name":""}).json()["nickname"] == ""
    # Legacy clients which received an empty response have connected_at but never imported keys.
    legacy = db.query(User).filter_by(tg_id=83016).one()
    legacy.connected_at = now()
    db.commit()
    funnel = client.get("/api/admin/analytics", headers=admin).json()["funnel"]
    assert next(item["n"] for item in funnel if item["key"] == "connected") == 1


def test_two_new_devices_share_the_last_slot(client, db, monkeypatch):
    import base64
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app import access

    who = tg(83017)
    client.get("/api/app/me", headers=who)
    user = db.query(User).filter_by(tg_id=83017).one()
    user.device_limit, user.expires_at = 1, now() + 86400
    db.commit()
    path = "/sub/" + user.sub_token
    together = Barrier(2)
    def keys(*args, **kw):
        together.wait(timeout=8)
        return ["vless://working"]
    monkeypatch.setattr(access, "collect_links", keys)
    def get(label):
        return base64.b64decode(client.get(path, headers={"X-HWID":label}).content).decode()
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(get, ("phone", "tablet")))
    assert results.count("vless://working") == 1
    assert len(client.get("/api/app/me", headers=who).json()["devices"]) == 1


def test_customer_history_pages_and_lifetime_total(client, db):
    who, other = tg(83018), tg(83019)
    for h in (who, other):
        client.get("/api/app/me", headers=h)
    uid = db.query(User.id).filter_by(tg_id=83018).scalar()
    def order(status, amount):
        return Transaction(user_id=uid, amount=amount, currency="RUB", status=status,
                           kind="purchase", days=30, devices=3, traffic_gb=50, method="card")
    db.add_all([order("success", 100) for _ in range(24)] + [order("paid", 150), order("pending", 350)])
    db.commit()
    me = client.get("/api/app/me", headers=who).json()
    assert me["spent"] == 2400 and me["history_total"] == 25 and len(me["history"]) == 20
    first = client.get("/api/app/orders", headers=who).json()
    assert len(first["items"]) == 20 and first["items"][0]["status"] == "paid"
    db.add(order("success", 5))
    db.commit()
    path = "/api/app/orders?before=" + str(first["next_before"])
    second = client.get(path, headers=who).json()
    assert len(second["items"]) == 5 and not second["next_before"]
    assert len({o["id"] for o in first["items"] + second["items"]}) == 25
    assert all(o["days"] == 30 and o["devices"] == 3 for o in second["items"])
    assert client.get(path, headers=other).json()["items"] == []


def test_order_receipts_and_totals_stay_with_their_owner(client, db, monkeypatch):
    from app.config import settings
    from app.models import Receipt

    monkeypatch.setattr(settings, "nalog_inn", "500100732259")
    headers = tg(83021)
    client.get("/api/app/me", headers=headers)
    uid = db.query(User.id).filter_by(tg_id=83021).scalar()
    orders = [Transaction(user_id=uid, status="success", kind="purchase", currency=c, amount=p)
              for c, p in (("USD", 5), ("RUB", 99))]
    db.add_all(orders)
    db.flush()
    db.add_all([Receipt(tx_id=orders[0].id, status="skipped", uuid="hidden"),
                Receipt(tx_id=orders[1].id, status="sent", uuid="receipt-178")])
    db.commit()
    assert client.get("/api/app/me", headers=headers).json()["spent_by_currency"] == [
        {"currency": "RUB", "amount": 99}, {"currency": "USD", "amount": 5}]
    first, second = client.get("/api/app/orders", headers=headers).json()["items"]
    assert first["receipt_url"].endswith("/500100732259/receipt-178/print") and not second["receipt_url"]
    assert client.get("/api/app/orders", headers=tg(83022)).json()["items"] == []
