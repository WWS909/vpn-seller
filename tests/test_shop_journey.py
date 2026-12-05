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
    alternate.vpn_down_at = now()
    db.commit()
    assert public()["incident"] and not public()["alternate"]
    primary.incident = False
    db.commit()
    assert not public()["incident"]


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
