"""
Split routing pushed to Happ / INCY with the subscription (app/routing.py).
"""

import base64
import json

import pytest


def _decode(value: str) -> dict:
    return json.loads(base64.b64decode(value.split("/onadd/", 1)[1]))


def _user(db, uid):
    from app.routers.app_api import current_user
    return current_user(db, {"id": uid, "first_name": "R", "language_code": "ru"})


def _sub(client, user, ua):
    r = client.get(f"/sub/{user.sub_token}", headers={"User-Agent": ua, "X-HWID": f"rt{user.id}"})
    assert r.status_code == 200, r.text
    return r


def test_nothing_is_sent_by_default(client, db):
    user = _user(db, 7100001)
    assert "routing" not in _sub(client, user, "Happ/3.1").headers


def test_presets_go_to_happ_and_incy_only(client, db, admin):
    r = client.post("/api/admin/settings", headers=admin, json={"happ_routing": "whitelist", "brand_name": "Bridge"})
    assert r.status_code == 200, r.text
    user = _user(db, 7100002)

    happ = _sub(client, user, "Happ/3.1.2/ios").headers["routing"]
    assert happ.startswith("happ://routing/onadd/")
    prof = _decode(happ)
    assert prof["Name"] == "Bridge" and prof["GlobalProxy"] == "true"
    assert prof["DirectSites"] == ["geosite:private", "geosite:whitelist"]
    assert "geoip:whitelist" in prof["DirectIp"]
    assert prof["Geoipurl"].endswith("geoip.dat") and prof["Geositeurl"].endswith("geosite.dat")

    assert _sub(client, user, "INCY/1.4").headers["routing"].startswith("incy://routing/onadd/")
    for other in ("v2rayTun/5", "Hiddify/2", ""):
        assert "routing" not in _sub(client, user, other).headers

    client.post("/api/admin/settings", headers=admin, json={"happ_routing": "ru"})
    assert "geosite:category-ru" in _decode(_sub(client, user, "Happ/3").headers["routing"])["DirectSites"]

    client.post("/api/admin/settings", headers=admin, json={"happ_routing": "off"})
    assert _sub(client, user, "Happ/3").headers["routing"] == "happ://routing/off"
    assert _sub(client, user, "INCY/1").headers["routing"] == "incy://routing/off"

    client.post("/api/admin/settings", headers=admin, json={"happ_routing": ""})
    assert "routing" not in _sub(client, user, "Happ/3").headers


def test_own_profile_json_or_link_and_plain_errors(client, db, admin):
    own = {"Name": "Mine", "GlobalProxy": "true", "DirectSites": ["geosite:category-ru"]}
    link = "happ://routing/add/" + base64.b64encode(json.dumps(own).encode()).decode().rstrip("=")
    r = client.post("/api/admin/settings", headers=admin,
                    json={"happ_routing": "custom", "happ_routing_custom": link})
    assert r.status_code == 200, r.text
    from app import core
    db.expire_all()
    assert json.loads(core.get(db, "happ_routing_custom")) == own        # stored as readable JSON
    user = _user(db, 7100003)
    assert _decode(_sub(client, user, "Happ/3").headers["routing"]) == own

    for bad, word in (('{"GlobalProxy": "true"}', "Name"), ("{broken", "JSON"),
                      ('{"Name": "x", "DirectSites": "geosite:ru"}', "list"), ("[1]", "object"),
                      ("hello there", "base64")):
        r = client.post("/api/admin/settings", headers=admin, json={"happ_routing_custom": bad})
        assert r.status_code == 400 and word in r.text, (bad, r.text)
    r = client.post("/api/admin/settings", headers=admin, json={"happ_routing": "everything"})
    assert r.status_code == 400


def test_a_long_profile_goes_in_the_body(client, db, admin):
    from app import routing
    own = {"Name": "Big", "DirectSites": [f"domain:site{i}.ru" for i in range(300)]}
    client.post("/api/admin/settings", headers=admin,
                json={"happ_routing": "custom", "happ_routing_custom": json.dumps(own)})
    user = _user(db, 7100004)
    r = _sub(client, user, "Happ/3")
    assert "routing" not in r.headers
    first = base64.b64decode(r.text).decode().splitlines()[0]
    assert first.startswith("happ://routing/onadd/") and len(first) > routing.MAX_HEADER
    assert _decode(first)["Name"] == "Big"


@pytest.mark.parametrize("ua,app", [("Happ/3.1", "happ"), ("happ/2 android", "happ"), ("INCY/1", "incy"),
                                    ("Hiddify", ""), ("Mozilla/5.0 Happ", "")])
def test_app_of(ua, app):
    from app import routing
    assert routing.app_of(ua) == app
