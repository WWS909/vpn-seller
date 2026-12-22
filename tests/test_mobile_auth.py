"""Native Telegram sign-in: real routes, transactional replay and scope checks.

Telegram uses conftest's local fake. No real bot, VPN panel, payment service,
or other external account is contacted by these tests.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import secrets
from threading import Barrier
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from conftest import Fake, init_data, tg


PREFIX = "/api/mobile"


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")


@dataclass
class Attempt:
    data: dict
    verifier: str
    installation_id: str
    message_id: int = 1

    @property
    def proof(self) -> dict:
        return {"login_id": self.data["login_id"], "code_verifier": self.verifier}


class Mobile:
    def __init__(self, client):
        self.client = client
        self.stamp = int(time.time())
        self.update_id = 910000

    def advance(self, seconds=3):
        self.stamp += seconds

    def start(self, *, installation_id=None, device_name="FURAI Android") -> Attempt:
        verifier = secrets.token_urlsafe(32)
        installation_id = installation_id or str(uuid4())
        r = self.client.post(PREFIX + "/auth/start", json={
            "code_challenge": _challenge(verifier), "code_challenge_method": "S256",
            "installation_id": installation_id, "device_name": device_name,
        })
        assert r.status_code == 200, r.text
        assert "no-store" in r.headers.get("cache-control", "")
        return Attempt(r.json(), verifier, installation_id)

    def webhook(self, update, *, secret=True):
        from app import notify
        self.update_id += 1
        headers = {"X-Telegram-Bot-Api-Secret-Token": notify.webhook_secret()} if secret else {}
        return self.client.post("/api/bot/webhook", json={"update_id": self.update_id, **update}, headers=headers)

    def open(self, attempt, who=7301, *, chat_id=None, chat_type="private", secret=True):
        r = self.webhook({"message": {
            "message_id": 1, "text": "/start furai_" + attempt.data["login_id"],
            "from": {"id": who, "first_name": f"Person{who}", "language_code": "ru"},
            "chat": {"id": who if chat_id is None else chat_id, "type": chat_type},
        }}, secret=secret)
        attempt.message_id = Fake.message_id
        return r

    def press(self, attempt, who=7301, *, approve=True, chat_id=None, chat_type="private", secret=True):
        action = "ok" if approve else "no"
        return self.webhook({"callback_query": {
            "id": f"mobile-callback-{self.update_id + 1}",
            "from": {"id": who, "first_name": f"Person{who}", "language_code": "ru"},
            "data": f"fma:{action}:{attempt.data['login_id']}",
            "message": {"message_id": attempt.message_id,
                        "chat": {"id": who if chat_id is None else chat_id, "type": chat_type}},
        }}, secret=secret)

    def exchange(self, attempt, *, advance=True):
        if advance:
            self.advance()
        return self.client.post(PREFIX + "/auth/exchange", json=attempt.proof)

    def login(self, who=7301, **kwargs):
        attempt = self.start(**kwargs)
        assert self.open(attempt, who).status_code == 200
        assert self.press(attempt, who).status_code == 200
        r = self.exchange(attempt)
        assert r.status_code == 200, r.text
        return r.json(), attempt


@pytest.fixture()
def mobile(client, env, monkeypatch):
    from app import mobile_auth
    monkeypatch.setattr(env, "mobile_auth_enabled", True)
    helper = Mobile(client)
    monkeypatch.setattr(mobile_auth, "now", lambda: helper.stamp)
    return helper


def _bearer(pair):
    return {"Authorization": "Bearer " + pair["access_token"]}


def _refresh(client, pair):
    return client.post(PREFIX + "/auth/refresh", json={"refresh_token": pair["refresh_token"]})


def _sessions_command(mobile, who=7301, *, chat_id=None, chat_type="private"):
    return mobile.webhook({"message": {
        "message_id": 1, "text": "/mobile_sessions",
        "from": {"id": who, "first_name": f"Person{who}", "language_code": "ru"},
        "chat": {"id": who if chat_id is None else chat_id, "type": chat_type},
    }})


def _revoke_button(mobile, session_id, who=7301, *, chat_id=None, chat_type="private"):
    return mobile.webhook({"callback_query": {
        "id": f"mobile-revoke-{mobile.update_id + 1}",
        "from": {"id": who, "language_code": "ru"}, "data": "fma:revoke:" + session_id,
        "message": {"message_id": Fake.message_id,
                    "chat": {"id": who if chat_id is None else chat_id, "type": chat_type}},
    }})


def _rows(db, model):
    return [dict(row._mapping) for row in db.execute(model.__table__.select()).all()]


def _active_user(db, who=7301, *, limit=2):
    from app.models import Plan, User, now
    db.expire_all()
    user = db.query(User).filter_by(tg_id=who).one()
    user.plan = db.query(Plan).filter_by(is_trial=False).first()
    user.expires_at = now() + 86400
    user.device_limit = limit
    db.commit()
    return user


def test_native_auth_can_be_explicitly_disabled_and_old_auth_still_works(client, env, admin, monkeypatch):
    assert env.mobile_auth_enabled is True
    monkeypatch.setattr(env, "mobile_auth_enabled", False)
    for method, path, kwargs in (
        ("post", "/auth/start", {"json": {}}),
        ("get", "/me", {}),
        ("get", "/subscription", {}),
        ("post", "/auth/refresh", {"json": {"refresh_token": "fmr_" + "A" * 43}}),
    ):
        r = getattr(client, method)(PREFIX + path, **kwargs)
        assert r.status_code == 404, (path, r.text)
        assert "no-store" in r.headers.get("cache-control", "")
    assert client.get("/api/app/me", headers=tg(7301)).status_code == 200
    assert client.get("/api/admin/settings", headers=admin).status_code == 200


def test_start_does_not_send_a_message_or_accept_a_telegram_identity(mobile, db):
    from app.models import MobileSession, User
    before = len(Fake.sent("sendMessage"))
    attempt = mobile.start()
    parsed = urlsplit(attempt.data["telegram_url"])
    assert parsed.scheme == "https" and parsed.netloc == "t.me"
    assert parsed.path == "/shop_test_bot"
    start = parse_qs(parsed.query)["start"][0]
    assert start == "furai_" + attempt.data["login_id"]
    assert len(start) <= 64
    assert len(attempt.data["verification_code"]) == 8
    assert attempt.data["expires_in"] == 300 and attempt.data["interval"] == 3
    assert attempt.data["expires_at"] == mobile.stamp + 300
    assert attempt.verifier not in json.dumps(attempt.data)
    assert db.query(User).count() == 0 and db.query(MobileSession).count() == 0
    assert len(Fake.sent("sendMessage")) == before
    assert mobile.exchange(attempt).status_code == 202


def test_opening_telegram_only_prompts_and_explicit_confirmation_is_one_use(mobile, db):
    from app.models import MobileSession
    attempt = mobile.start()
    assert mobile.open(attempt).status_code == 200
    prompt = [m for m in Fake.sent("sendMessage") if m["chat_id"] == 7301][-1]
    assert attempt.data["verification_code"] in prompt["text"]
    callbacks = [button["callback_data"] for row in prompt["reply_markup"]["inline_keyboard"] for button in row]
    assert f"fma:ok:{attempt.data['login_id']}" in callbacks
    assert f"fma:no:{attempt.data['login_id']}" in callbacks
    assert all(len(c.encode()) <= 64 for c in callbacks)
    assert mobile.exchange(attempt).status_code == 202
    assert db.query(MobileSession).count() == 0
    assert mobile.press(attempt).status_code == 200
    r = mobile.exchange(attempt)
    assert r.status_code == 200, r.text
    pair = r.json()
    assert pair["token_type"] == "Bearer" and pair["expires_in"] == 900
    assert 0 < pair["refresh_expires_in"] <= 30 * 86400
    assert pair["access_token"] != pair["refresh_token"]
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).json()["tg_id"] == 7301
    assert mobile.exchange(attempt).status_code == 410
    # Telegram may repeat the button with a new update id, even on a new worker.
    assert mobile.press(attempt).status_code == 200
    assert mobile.exchange(attempt).status_code == 410
    db.expire_all()
    assert db.query(MobileSession).count() == 1


def test_wrong_proof_cannot_read_status_or_burn_an_approved_login(mobile):
    attempt = mobile.start()
    mobile.open(attempt)
    mobile.press(attempt)
    bad = {**attempt.proof, "code_verifier": secrets.token_urlsafe(32)}
    r = mobile.client.post(PREFIX + "/auth/exchange", json=bad)
    assert r.status_code == 401
    assert "no-store" in r.headers.get("cache-control", "")
    assert mobile.exchange(attempt).status_code == 200


@pytest.mark.parametrize("mode", ["unopened", "different_person", "group", "mismatched_chat", "no_webhook_secret"])
def test_confirmation_requires_bound_person_in_private_authenticated_webhook(mobile, mode):
    attempt = mobile.start()
    if mode != "unopened":
        mobile.open(attempt, 7301)
    kwargs = {
        "different_person": {"who": 7302},
        "group": {"chat_type": "group", "chat_id": -1001},
        "mismatched_chat": {"chat_id": 7302},
        "no_webhook_secret": {"secret": False},
    }.get(mode, {})
    response = mobile.press(attempt, **kwargs)
    assert response.status_code == (403 if mode == "no_webhook_secret" else 200)
    assert mobile.exchange(attempt).status_code == 202


def test_open_cannot_rebind_the_request_to_someone_else(mobile):
    attempt = mobile.start()
    mobile.open(attempt, 7301)
    mobile.open(attempt, 7302)
    mobile.press(attempt, 7302)
    assert mobile.exchange(attempt).status_code == 202
    mobile.press(attempt, 7301)
    r = mobile.exchange(attempt)
    assert r.status_code == 200, r.text
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(r.json())).json()["tg_id"] == 7301


@pytest.mark.parametrize("chat_type, chat_id", [("group", -1001), ("private", 7302)])
def test_open_from_wrong_chat_does_not_bind_or_authorize(mobile, chat_type, chat_id):
    attempt = mobile.start()
    mobile.open(attempt, 7301, chat_type=chat_type, chat_id=chat_id)
    mobile.press(attempt, 7301)
    assert mobile.exchange(attempt).status_code == 202


@pytest.mark.parametrize("phase", ["before_open", "before_confirm", "before_exchange"])
def test_login_expires_at_each_boundary(mobile, db, phase):
    from app.models import MobileSession
    attempt = mobile.start()
    if phase != "before_open":
        mobile.open(attempt)
    if phase == "before_exchange":
        mobile.press(attempt)
    mobile.advance(300)
    if phase == "before_open":
        mobile.open(attempt)
    if phase != "before_exchange":
        mobile.press(attempt)
    assert mobile.exchange(attempt, advance=False).status_code == 410
    assert db.query(MobileSession).count() == 0


def test_denial_is_final_and_does_not_issue_a_session(mobile, db):
    from app.models import MobileSession
    attempt = mobile.start()
    mobile.open(attempt)
    mobile.press(attempt, approve=False)
    assert mobile.exchange(attempt).status_code == 410
    mobile.press(attempt, approve=True)
    assert mobile.exchange(attempt).status_code == 410
    assert db.query(MobileSession).count() == 0


def test_android_can_cancel_only_with_the_original_proof(mobile):
    attempt = mobile.start()
    mobile.open(attempt)
    invalid = {**attempt.proof, "code_verifier": secrets.token_urlsafe(32)}
    assert mobile.client.post(PREFIX + "/auth/cancel", json=invalid).status_code == 401
    assert mobile.exchange(attempt).status_code == 202
    assert mobile.client.post(PREFIX + "/auth/cancel", json=attempt.proof).status_code == 200
    mobile.press(attempt)
    assert mobile.exchange(attempt).status_code == 410


def test_polling_obeys_server_interval(mobile):
    attempt = mobile.start()
    assert mobile.exchange(attempt, advance=False).status_code == 202
    r = mobile.exchange(attempt, advance=False)
    assert r.status_code == 429
    assert 1 <= int(r.headers["retry-after"]) <= 3
    mobile.advance(3)
    assert mobile.exchange(attempt, advance=False).status_code == 202


def test_start_budget_survives_a_new_database_connection(mobile):
    from app import db as dbmod
    for _ in range(6):
        mobile.start()
    dbmod.engine.dispose()
    body = {"code_challenge": _challenge(secrets.token_urlsafe(32)), "code_challenge_method": "S256",
            "installation_id": str(uuid4()), "device_name": "FURAI Android"}
    r = mobile.client.post(PREFIX + "/auth/start", json=body)
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0
    assert "no-store" in r.headers.get("cache-control", "")
    mobile.advance(61)
    assert mobile.client.post(PREFIX + "/auth/start", json=body).status_code == 200


@pytest.mark.parametrize("change", [
    {"code_challenge": "A" * 42}, {"code_challenge": "A" * 44},
    {"code_challenge": "/" * 43}, {"code_challenge_method": "plain"},
    {"installation_id": "any-device"}, {"device_name": "x" * 65},
])
def test_start_rejects_invalid_binding_inputs(mobile, change):
    body = {"code_challenge": _challenge(secrets.token_urlsafe(32)), "code_challenge_method": "S256",
            "installation_id": str(uuid4()), "device_name": "FURAI Android"}
    r = mobile.client.post(PREFIX + "/auth/start", json={**body, **change})
    assert r.status_code == 422
    assert "no-store" in r.headers.get("cache-control", "")


def test_device_name_is_not_executed_as_telegram_html(mobile):
    attempt = mobile.start(device_name="<b>Attacker's phone</b>")
    mobile.open(attempt)
    prompt = [m for m in Fake.sent("sendMessage") if m["chat_id"] == 7301][-1]
    if prompt.get("parse_mode") == "HTML":
        assert "<b>Attacker's phone</b>" not in prompt["text"]
        assert "&lt;b&gt;" in prompt["text"]
    else:
        assert prompt.get("parse_mode") in (None, "")


def test_tokens_and_proof_are_not_stored_or_sent_to_telegram(mobile, db, caplog):
    from app.models import MobileLogin, MobileRefreshToken, MobileSession
    pair, attempt = mobile.login()
    rows = {m.__tablename__: _rows(db, m) for m in (MobileLogin, MobileSession, MobileRefreshToken)}
    stored = json.dumps(rows, default=str)
    bot_messages = json.dumps(Fake.calls)
    for secret in (attempt.verifier, pair["access_token"], pair["refresh_token"]):
        assert secret not in stored
        assert secret not in bot_messages
        assert secret not in caplog.text
        assert secret not in attempt.data["telegram_url"]
    assert pair["refresh_token"] not in mobile.client.get(PREFIX + "/sessions", headers=_bearer(pair)).text


def test_native_tokens_have_no_admin_or_mini_app_authority(mobile, admin, db):
    from app.models import User
    pair, _ = mobile.login()
    assert mobile.client.get("/api/admin/settings", headers=_bearer(pair)).status_code == 401
    assert mobile.client.get("/api/app/me", headers=_bearer(pair)).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=admin).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=tg(7301)).status_code == 401
    user = db.query(User).filter_by(tg_id=7301).one()
    for token in (user.sub_token, pair["refresh_token"], init_data(7301), "not-a-token"):
        assert mobile.client.get(PREFIX + "/me", headers={"Authorization": "Bearer " + token}).status_code == 401
    assert mobile.client.get("/api/app/me", headers=tg(7301)).status_code == 200
    assert mobile.client.get("/api/admin/settings", headers=admin).status_code == 200


def test_profile_uses_the_existing_user_subscription_and_loyalty(mobile, db):
    pair, _ = mobile.login()
    user = _active_user(db)
    user.ref_balance = 57.5
    user.traffic_used = 123456
    user.traffic_limit = 987654321
    db.commit()
    old = mobile.client.get("/api/app/me", headers=tg(7301)).json()
    r = mobile.client.get(PREFIX + "/me?tg_id=7302", headers=_bearer(pair))
    assert r.status_code == 200, r.text
    native = r.json()
    for key in ("tg_id", "username", "first_name", "active", "has_subscription", "expires_at", "plan",
                "device_limit", "devices", "traffic_used", "traffic_limit", "bypass_used", "bypass_limit",
                "loyalty", "personal_plan", "grace_until", "trial_available", "history"):
        assert native[key] == old[key], key
    assert native["tg_id"] == 7301
    assert "sub_url" not in native and user.sub_token not in r.text
    assert native["subscription_path"] == PREFIX + "/subscription"
    assert native["bot_username"] == "shop_test_bot"
    assert "no-store" in r.headers.get("cache-control", "")


@pytest.mark.parametrize("state", ["active", "preparing", "grace", "blocked_traffic", "expired"])
def test_vpn_profile_is_an_exact_subset_of_the_full_mobile_profile(mobile, db, state):
    from app import core
    from app.models import Device, Transaction, now

    pair, _ = mobile.login()
    user = _active_user(db)
    db.add(Device(user_id=user.id, hwid="private-test-hwid", nickname="Laptop"))
    user.traffic_used, user.traffic_limit = 100, 200
    if state in {"expired", "grace", "preparing"}:
        user.expires_at = now() - 60
        core.put(db, "grace_days", "1" if state == "grace" else "0")
    if state == "preparing":
        db.add(Transaction(user_id=user.id, status="processing", method="gift", kind="purchase"))
    if state == "blocked_traffic":
        user.traffic_blocked = True
    db.commit()
    headers = {**_bearer(pair), "X-Furai-Profile": "vpn"}
    result = mobile.client.get(PREFIX + "/me?tg_id=7302", headers=headers)
    assert result.status_code == 200
    assert "no-store" in result.headers["cache-control"]
    assert "private-test-hwid" not in result.text and user.sub_token not in result.text
    expected = {
        "tg_id", "username", "first_name", "lang", "active", "has_subscription", "subscription_preparing",
        "blocked", "traffic_blocked", "expires_at", "grace_until", "tg_only_until", "plan", "device_limit",
        "devices", "traffic_used", "traffic_limit", "bypass_used", "bypass_limit", "loyalty", "personal_plan", "vip",
    }
    db.refresh(user)
    assert user.app_opened_at
    full = mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).json()
    assert result.json() == {key: full[key] for key in expected}
    assert result.json()["tg_id"] == 7301
    assert result.json()["subscription_preparing"] == (state == "preparing")
    assert result.json()["traffic_blocked"] == (state == "blocked_traffic")
    assert (result.json()["grace_until"] > 0) == (state == "grace")
    assert result.json()["devices"][0]["nickname"] == "Laptop"
    assert "locations" in full and "history" in full


def test_vpn_sync_avoids_location_and_payment_queries(mobile, db):
    from sqlalchemy import event
    from app.models import Device, Server, Transaction

    pair, _ = mobile.login()
    user = _active_user(db)
    db.add_all(Server(name=f"Helsinki {i}", country="fi", url="https://panel.invalid") for i in range(30))
    db.add_all(Device(user_id=user.id, hwid=f"fake-{i}", nickname=f"Device {i}") for i in range(2))
    db.add_all(Transaction(user_id=user.id, kind="purchase", status="success",
                           method="gift", amount=0) for _ in range(20))
    db.commit()

    def collect(headers):
        statements = []

        def on_query(*args):
            statements.append(1)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", on_query)
        try:
            result = mobile.client.get(PREFIX + "/me", headers=headers)
        finally:
            event.remove(engine, "before_cursor_execute", on_query)
        assert result.is_success
        return result, len(statements)

    headers = _bearer(pair)
    compact = {**headers, "X-Furai-Profile": "vpn"}
    collect(headers)  # Complete the first app visit and warm the settings cache.
    collect(compact)
    full, total = collect(headers)
    small, filtered = collect(compact)
    assert len(full.json()["history"]) == 20 and len(full.json()["locations"]) >= 30
    assert small.json()["devices"] == full.json()["devices"]
    assert 0 < filtered < total
    assert len(small.content) < len(full.content) / 2
    print(f"Mobile profile, SQL {total} -> {filtered}, response bytes {len(full.content)} -> {len(small.content)}")


def test_vpn_profile_skips_shop_work_and_does_not_change_other_clients(mobile, db, monkeypatch):
    from app.routers import app_api, mobile_api

    pair, _ = mobile.login()
    _active_user(db)
    headers = {**_bearer(pair), "X-Furai-Profile": "vpn"}
    assert mobile.client.get(PREFIX + "/me", headers={"X-Furai-Profile": "vpn"}).status_code == 401
    default = mobile.client.get(PREFIX + "/me", headers={**_bearer(pair), "X-Furai-Profile": "unknown"})
    assert "locations" in default.json()
    shop = mobile.client.get("/api/app/me", headers={**tg(7301), "X-Furai-Profile": "vpn"})
    assert "history" in shop.json() and "sub_url" in shop.json()

    def unused(*args, **kwargs):
        pytest.fail("Full profile work ran during VPN sync")

    monkeypatch.setattr(mobile_api, "location_cards", unused)
    monkeypatch.setattr(app_api, "_offer_out", unused)
    monkeypatch.setattr(app_api, "_review_bonus", unused)
    monkeypatch.setattr(app_api.access, "removed_devices", unused)
    assert mobile.client.get(PREFIX + "/me", headers=headers).is_success
    assert mobile.client.delete(PREFIX + "/sessions", headers=_bearer(pair)).is_success
    assert mobile.client.get(PREFIX + "/me", headers=headers).status_code == 401


@pytest.mark.parametrize("target", ["sub", "devs", "connect", "support", "locs", "diagnostics",
                                    "unknown", "connect&gift=ABCDEFGH", "locs?country=US"])
def test_native_navigation_only_opens_known_shop_sections(mobile, target):
    response = mobile.webhook({"message": {
        "message_id": 2, "text": "/start mobile_" + target,
        "from": {"id": 7311, "language_code": "ru"}, "chat": {"id": 7311, "type": "private"},
    }})
    assert response.is_success
    button = Fake.sent("sendMessage")[-1]["reply_markup"]["inline_keyboard"][0][0]
    url = urlsplit(button["web_app"]["url"])
    assert url.path == "/app"
    assert url.query == ("go=" + target if target in ("sub", "devs", "connect", "support", "locs", "diagnostics") else "")


def test_recovery_separates_pending_requests_and_linked_devices(mobile, db, env, monkeypatch):
    from app import access, mobile_auth
    from app.models import Device

    pair, attempt = mobile.login()
    user = _active_user(db)
    other, _ = mobile.login(7302, installation_id=attempt.installation_id)
    monkeypatch.setattr(access, "collect_links", lambda *args, **kw: ["vless://example"])
    path = "/api/app/mobile/sessions"
    requests = [mobile.start(), mobile.start()]
    mobile.open(requests[0])
    mobile.open(requests[1], 7302)
    mobile.press(requests[1], 7302)
    initial = mobile.client.get(path, headers=tg(7301)).json()
    assert initial["max_sessions"] == mobile_auth.MAX_SESSIONS
    assert initial["pending_count"] == 1
    assert initial["sessions"][0]["device_id"] is None
    assert mobile.client.get(PREFIX + "/subscription", headers=_bearer(pair)).is_success
    db.expire_all()
    device = db.query(Device).filter_by(user_id=user.id).one()
    snapshot = mobile.client.get("/api/app/me", headers=tg(7301)).json()
    assert snapshot["last_settings_at"] == device.last_import_at > 0
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).json()["current_device_id"] == device.id
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(other)).json()["current_device_id"] is None
    # Another account on the same installation must not see this device.
    foreign = mobile.client.get(PREFIX + "/sessions", headers=_bearer(other)).json()
    assert foreign["sessions"][0]["device_id"] is None
    assert "pending_count" not in foreign
    monkeypatch.setattr(env, "mobile_auth_enabled", False)
    result = mobile.client.get(path, headers=tg(7301))
    assert result.json()["sessions"][0]["device_id"] == device.id
    assert all(s not in result.text for s in [device.hwid, attempt.installation_id, requests[0].data["login_id"]])
    assert mobile.client.delete(path, headers=tg(7301)).is_success
    after = mobile.client.get(path, headers=tg(7301)).json()
    assert after["pending_count"] == 0 and not after["sessions"]
    assert mobile.client.get(path, headers=tg(7302)).json()["pending_count"] == 1
    mobile.advance(mobile_auth.LOGIN_TTL + 1)
    assert mobile.client.get(path, headers=tg(7302)).json()["pending_count"] == 0


def test_mobile_comparison_links_only_enabled_for_official_service(mobile, env, monkeypatch):
    from app import notify

    pair, _ = mobile.login()

    def enabled():
        response = mobile.client.get(PREFIX + "/me", headers=_bearer(pair))
        assert response.is_success
        return response.json()["furai_android"]

    monkeypatch.setattr(notify, "cached_username", lambda: "Furai_app")
    monkeypatch.setattr(env, "public_url", "https://other.invalid")
    assert enabled() is False
    monkeypatch.setattr(env, "public_url", "https://furai.cfd")
    assert enabled() is True
    monkeypatch.setattr(notify, "cached_username", lambda: "different_bot")
    assert enabled() is False


def test_mobile_location_cards_are_pool_scoped_without_connection_details(mobile, db):
    from app.models import AccessPool, PoolLocation, Server, now

    pair, _ = mobile.login()
    user = _active_user(db)
    pool = AccessPool(name="Small", code="small")
    user.pool_code = pool.code
    origin = "https://panel.invalid"
    first = Server(name="Helsinki", country="fi", url=origin, incident=True, api_token="panel-only")
    second = Server(name="Amsterdam", url=origin, vpn_ok_at=now(), endpoints="hidden.test:443")
    other = Server(name="Other pool", url=origin)
    disabled = Server(name="Disabled", url=origin, enabled=False)
    extra = Server(name="Extra", url=origin, bypass=True)
    db.add_all([pool, first, second, other, disabled, extra])
    db.flush()
    first.alternate_id = other.id
    db.add_all(PoolLocation(pool_id=pool.id, server_id=s.id) for s in (first, second, disabled))
    db.commit()
    url = PREFIX + "/me"
    result = mobile.client.get(url, headers=_bearer(pair))
    assert result.is_success and all(x not in result.text for x in (origin, "panel-only", "hidden.test", "Other pool"))
    fi, nl = result.json()["locations"]
    assert fi["country"] == "FI" and fi["incident"] and not fi["alternate"]
    assert fi["alternate_id"] is None
    assert nl["vpn_verified_until"] > result.json()["server_time"]
    first.alternate_id = second.id
    user.bypass_limit = 12345
    db.commit()
    fi, nl, extra = mobile.client.get(url, headers=_bearer(pair)).json()["locations"]
    assert fi["alternate"] == nl["name"] and extra["bypass"]
    assert fi["alternate_id"] == nl["id"] and nl["alternate_id"] is None


def test_refresh_rotates_both_tokens_and_replay_revokes_the_whole_session(mobile):
    first, _ = mobile.login()
    r = _refresh(mobile.client, first)
    assert r.status_code == 200, r.text
    second = r.json()
    assert second["session_id"] == first["session_id"]
    assert second["access_token"] != first["access_token"]
    assert second["refresh_token"] != first["refresh_token"]
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(first)).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(second)).status_code == 200
    assert _refresh(mobile.client, first).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(second)).status_code == 401
    assert _refresh(mobile.client, second).status_code == 401


def test_access_expiry_requires_refresh_but_does_not_extend_absolute_session_lifetime(mobile):
    first, _ = mobile.login()
    mobile.advance(first["expires_in"])
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(first)).status_code == 401
    r = _refresh(mobile.client, first)
    assert r.status_code == 200, r.text
    second = r.json()
    assert second["refresh_expires_in"] < first["refresh_expires_in"]
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(second)).status_code == 200
    mobile.advance(second["refresh_expires_in"])
    assert _refresh(mobile.client, second).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(second)).status_code == 401


def test_logout_works_with_expired_access_and_is_persistent(mobile):
    from app import db as dbmod
    pair, _ = mobile.login()
    mobile.advance(pair["expires_in"])
    r = mobile.client.post(PREFIX + "/auth/logout", json={"refresh_token": pair["refresh_token"]})
    assert r.status_code == 200
    assert mobile.client.post(PREFIX + "/auth/logout", json={"refresh_token": pair["refresh_token"]}).status_code == 200
    dbmod.engine.dispose()
    assert _refresh(mobile.client, pair).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).status_code == 401


def test_logout_revokes_a_still_live_access_token_immediately(mobile):
    pair, _ = mobile.login()
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).status_code == 200
    assert mobile.client.post(PREFIX + "/auth/logout", json={"refresh_token": pair["refresh_token"]}).status_code == 200
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).status_code == 401


def test_consumption_and_rotation_survive_connection_pool_restart(mobile):
    from app import db as dbmod
    pair, attempt = mobile.login()
    dbmod.engine.dispose()
    assert mobile.exchange(attempt).status_code == 410
    rotated = _refresh(mobile.client, pair)
    assert rotated.status_code == 200, rotated.text
    dbmod.engine.dispose()
    assert _refresh(mobile.client, pair).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(rotated.json())).status_code == 401


@pytest.mark.parametrize("change", ["blocked", "deleted"])
def test_account_changes_are_checked_for_every_request(mobile, db, change):
    from app.models import User
    pair, _ = mobile.login()
    user = db.query(User).filter_by(tg_id=7301).one()
    if change == "blocked":
        user.is_blocked = True
    else:
        db.delete(user)
    db.commit()
    headers = {**_bearer(pair), "X-Furai-Profile": "vpn"}
    assert mobile.client.get(PREFIX + "/me", headers=headers).status_code in (401, 403)
    for endpoint in ("/me", "/subscription", "/sessions"):
        assert mobile.client.get(PREFIX + endpoint, headers=_bearer(pair)).status_code in (401, 403)
    assert _refresh(mobile.client, pair).status_code in (401, 403)


def test_blocked_account_cannot_confirm_a_new_login(mobile, db):
    from app.models import User
    mobile.client.get("/api/app/me", headers=tg(7301))
    user = db.query(User).filter_by(tg_id=7301).one()
    user.is_blocked = True
    db.commit()
    attempt = mobile.start()
    mobile.open(attempt)
    mobile.press(attempt)
    assert mobile.exchange(attempt).status_code != 200


def test_mobile_sessions_are_owned_and_can_be_revoked_from_telegram(mobile):
    one, _ = mobile.login(7301)
    two, _ = mobile.login(7302)
    response = mobile.client.get(PREFIX + "/sessions", headers=_bearer(one))
    assert response.status_code == 200
    sessions = response.json()["sessions"]
    assert [s["id"] for s in sessions] == [one["session_id"]]
    assert sessions[0]["current"] is True
    assert two["session_id"] not in response.text
    foreign = mobile.client.delete(PREFIX + "/sessions/" + two["session_id"], headers=_bearer(one))
    assert foreign.status_code == 404
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(two)).status_code == 200
    recovery = mobile.client.get("/api/app/mobile/sessions", headers=tg(7301))
    assert recovery.status_code == 200
    assert [s["id"] for s in recovery.json()["sessions"]] == [one["session_id"]]
    assert mobile.client.delete("/api/app/mobile/sessions/" + two["session_id"], headers=tg(7301)).status_code == 404
    assert mobile.client.delete("/api/app/mobile/sessions/" + one["session_id"], headers=tg(7301)).status_code == 200
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(one)).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(two)).status_code == 200


def test_bot_recovery_lists_only_own_sessions_and_revokes_with_a_button(mobile):
    owner, _ = mobile.login(7301, device_name="Owner Pixel")
    other, _ = mobile.login(7302, device_name="Someone else phone")
    before = len(Fake.sent("sendMessage"))
    assert _sessions_command(mobile).status_code == 200
    messages = Fake.sent("sendMessage")[before:]
    assert messages and all(message["chat_id"] == 7301 for message in messages)
    shown = json.dumps(messages)
    assert "Owner Pixel" in shown and "Someone else phone" not in shown
    buttons = [button for message in messages
               for row in message.get("reply_markup", {}).get("inline_keyboard", []) for button in row]
    actions = [button["callback_data"] for button in buttons if "callback_data" in button]
    assert "fma:revoke:" + owner["session_id"] in actions
    assert other["session_id"] not in shown
    assert owner["refresh_token"] not in shown and owner["access_token"] not in shown
    assert all(len(action.encode()) <= 64 for action in actions)
    assert _revoke_button(mobile, owner["session_id"]).status_code == 200
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(owner)).status_code == 401
    assert _refresh(mobile.client, owner).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(other)).status_code == 200


@pytest.mark.parametrize("who, chat_id, chat_type", [
    (7302, 7302, "private"), (7301, -1001, "group"), (7301, 7302, "private"),
])
def test_bot_recovery_button_enforces_owner_and_private_chat(mobile, who, chat_id, chat_type):
    owner, _ = mobile.login(7301)
    _sessions_command(mobile)
    assert _revoke_button(mobile, owner["session_id"], who,
                          chat_id=chat_id, chat_type=chat_type).status_code == 200
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(owner)).status_code == 200


def test_bot_recovery_never_lists_sessions_in_a_group(mobile):
    owner, _ = mobile.login()
    before = len(Fake.sent("sendMessage"))
    assert _sessions_command(mobile, chat_id=-1001, chat_type="group").status_code == 200
    assert Fake.sent("sendMessage")[before:] == []
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(owner)).status_code == 200


def test_bot_recovery_still_works_when_native_auth_is_disabled(mobile, env, monkeypatch):
    pair, _ = mobile.login()
    monkeypatch.setattr(env, "mobile_auth_enabled", False)
    before = len(Fake.sent("sendMessage"))
    assert _sessions_command(mobile).status_code == 200
    shown = json.dumps(Fake.sent("sendMessage")[before:])
    assert "fma:revoke:" + pair["session_id"] in shown
    assert _revoke_button(mobile, pair["session_id"]).status_code == 200
    monkeypatch.setattr(env, "mobile_auth_enabled", True)
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).status_code == 401
    assert _refresh(mobile.client, pair).status_code == 401


def test_session_cap_is_per_account_and_does_not_consume_waiting_consent(mobile, db, monkeypatch):
    from app import mobile_auth
    from app.models import MobileLogin
    monkeypatch.setattr(mobile_auth, "MAX_SESSIONS", 2)
    first, _ = mobile.login(7301)
    second, _ = mobile.login(7301)
    third = mobile.start()
    mobile.open(third, 7301)
    mobile.press(third, 7301)
    limited = mobile.exchange(third)
    assert limited.status_code == 409
    assert limited.json() == {"detail": "session_limit_reached"}
    assert "no-store" in limited.headers.get("cache-control", "")
    db.expire_all()
    assert db.query(MobileLogin).filter_by(state="approved").count() == 1
    owner = mobile.client.get(PREFIX + "/sessions", headers=_bearer(second)).json()["sessions"]
    assert {s["id"] for s in owner} == {first["session_id"], second["session_id"]}
    # A full account does not consume someone else's allowance.
    other, _ = mobile.login(7302)
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(other)).status_code == 200
    assert len(mobile.client.get(PREFIX + "/sessions", headers=_bearer(other)).json()["sessions"]) == 1
    # Removing an old family makes the already-approved third login redeemable.
    assert mobile.client.delete("/api/app/mobile/sessions/" + first["session_id"], headers=tg(7301)).status_code == 200
    resumed = mobile.exchange(third)
    assert resumed.status_code == 200, resumed.text
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(first)).status_code == 401
    owner = mobile.client.get(PREFIX + "/sessions", headers=_bearer(second)).json()["sessions"]
    assert {s["id"] for s in owner} == {second["session_id"], resumed.json()["session_id"]}


def test_parallel_grants_cannot_take_the_last_session_slot_twice(mobile, db, monkeypatch):
    from app import mobile_auth
    from app.models import MobileLogin, MobileSession, User
    monkeypatch.setattr(mobile_auth, "MAX_SESSIONS", 2)
    first, _ = mobile.login(7301)
    attempts = [mobile.start(), mobile.start()]
    for attempt in attempts:
        mobile.open(attempt)
        mobile.press(attempt)
    gate = Barrier(2)

    def redeem(attempt):
        gate.wait(timeout=5)
        return mobile.client.post(PREFIX + "/auth/exchange", json=attempt.proof)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(redeem, attempts))
    assert sorted(r.status_code for r in responses) == [200, 409], [r.text for r in responses]
    db.expire_all()
    user = db.query(User).filter_by(tg_id=7301).one()
    assert db.query(MobileSession).filter_by(user_id=user.id, revoked_at=0).count() == 2
    assert db.query(MobileLogin).filter_by(user_id=user.id, state="approved").count() == 1
    assert len(mobile.client.get(PREFIX + "/sessions", headers=_bearer(first)).json()["sessions"]) == 2


def test_subscription_reuses_device_limits_and_ignores_caller_hwid(mobile, db, monkeypatch):
    from app import access, core
    from app.models import Device
    one, attempt = mobile.login()
    user = _active_user(db, limit=1)
    core.put(db, "require_hwid", "1")
    link = "vless://00000000-0000-4000-8000-000000000000@vpn.example:443#test"
    monkeypatch.setattr(access, "collect_links", lambda *a, **k: [link])
    r = mobile.client.get(PREFIX + "/subscription", headers={**_bearer(one), "X-HWID": "attacker-first"})
    assert r.status_code == 200, r.text
    assert link in base64.b64decode(r.text).decode()
    assert "subscription-userinfo" in r.headers and "no-store" in r.headers["cache-control"]
    db.expire_all()
    device = db.query(Device).filter_by(user_id=user.id).one()
    assert device.hwid == "furai:" + hashlib.sha256(attempt.installation_id.encode()).hexdigest()
    assert device.hwid != "attacker-first"
    assert device.os == "Android"
    # A second Android installation needs a second device slot.
    two, _ = mobile.login()
    denied = mobile.client.get(PREFIX + "/subscription", headers={**_bearer(two), "X-HWID": device.hwid})
    assert denied.status_code == 200
    assert link not in base64.b64decode(denied.text).decode()
    db.expire_all()
    assert db.query(Device).filter_by(user_id=user.id).count() == 1
    # Removing the original device cannot be bypassed with a different header.
    device.blocked = True
    db.commit()
    removed = mobile.client.get(PREFIX + "/subscription", headers={**_bearer(one), "X-HWID": "new-id"})
    assert link not in base64.b64decode(removed.text).decode()


def test_native_subscription_keeps_existing_grace_and_expiry_semantics(mobile, db, monkeypatch):
    from app import access, core
    from app.models import now
    pair, _ = mobile.login()
    user = _active_user(db)
    user.expires_at = now() - 60
    db.commit()
    link = "vless://00000000-0000-4000-8000-000000000000@vpn.example:443#grace"
    monkeypatch.setattr(access, "collect_links", lambda *a, **k: [link])
    core.put(db, "grace_days", "1")
    grace = mobile.client.get(PREFIX + "/subscription", headers=_bearer(pair))
    assert grace.status_code == 200 and link in base64.b64decode(grace.text).decode()
    me = mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).json()
    assert me["active"] is False and me["grace_until"] > now()
    core.put(db, "grace_days", "0")
    expired = mobile.client.get(PREFIX + "/subscription", headers=_bearer(pair))
    assert expired.status_code == 200 and link not in base64.b64decode(expired.text).decode()


def test_panel_outage_returns_retryable_error_instead_of_replacing_config(mobile, monkeypatch):
    from app import access
    pair, _ = mobile.login()

    def unavailable(*a, **kw):
        raise access.Unavailable()

    monkeypatch.setattr(access, "subscription", unavailable)
    r = mobile.client.get(PREFIX + "/subscription", headers=_bearer(pair))
    assert r.status_code == 503
    assert int(r.headers["retry-after"]) == 300
    assert "no-store" in r.headers.get("cache-control", "")


def test_parallel_exchange_creates_exactly_one_session(mobile, db):
    from app.models import MobileSession
    attempt = mobile.start()
    mobile.open(attempt)
    mobile.press(attempt)
    gate = Barrier(2)

    def redeem():
        gate.wait(timeout=5)
        return mobile.client.post(PREFIX + "/auth/exchange", json=attempt.proof)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: redeem(), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 410], [r.text for r in responses]
    db.expire_all()
    assert db.query(MobileSession).count() == 1
    pair = next(r.json() for r in responses if r.status_code == 200)
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).status_code == 200


def test_parallel_refresh_does_not_create_two_live_chains(mobile, db):
    from app.models import MobileSession
    pair, _ = mobile.login()
    gate = Barrier(2)

    def refresh():
        gate.wait(timeout=5)
        return _refresh(mobile.client, pair)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: refresh(), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 401], [r.text for r in responses]
    winner = next(r.json() for r in responses if r.status_code == 200)
    # Strict replay revocation deliberately makes the winner unusable too.
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(winner)).status_code == 401
    assert _refresh(mobile.client, winner).status_code == 401
    db.expire_all()
    assert db.query(MobileSession).count() == 1


def test_failed_session_write_rolls_back_consumption(mobile, db):
    """A failed insert cannot burn the consent and leave no usable session."""
    from sqlalchemy import event
    from app.models import MobileLogin, MobileRefreshToken, MobileSession
    attempt = mobile.start()
    mobile.open(attempt)
    mobile.press(attempt)

    def broken_insert(*args):
        raise RuntimeError("simulated session write failure")

    event.listen(MobileRefreshToken, "before_insert", broken_insert)
    try:
        with pytest.raises(RuntimeError, match="simulated session write failure"):
            mobile.exchange(attempt)
    finally:
        event.remove(MobileRefreshToken, "before_insert", broken_insert)
    db.expire_all()
    assert db.query(MobileLogin).one().state == "approved"
    assert db.query(MobileSession).count() == 0
    assert db.query(MobileRefreshToken).count() == 0
    assert mobile.exchange(attempt).status_code == 200


def test_failed_refresh_write_keeps_the_previous_pair_valid(mobile, db):
    """Replacing hashes and inserting the next refresh are one transaction."""
    from sqlalchemy import event
    from app.models import MobileRefreshToken
    pair, _ = mobile.login()

    def broken_insert(*args):
        raise RuntimeError("simulated refresh write failure")

    event.listen(MobileRefreshToken, "before_insert", broken_insert)
    try:
        with pytest.raises(RuntimeError, match="simulated refresh write failure"):
            _refresh(mobile.client, pair)
    finally:
        event.remove(MobileRefreshToken, "before_insert", broken_insert)
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).status_code == 200
    db.expire_all()
    assert db.query(MobileRefreshToken).count() == 1
    assert _refresh(mobile.client, pair).status_code == 200


def test_validation_does_not_echo_secrets(mobile):
    secret = "private-refresh-material-" * 20
    r = mobile.client.post(PREFIX + "/auth/refresh", json={"refresh_token": secret})
    assert r.status_code == 422
    assert secret not in r.text
    assert r.json() == {"detail": "invalid_request"}


def test_mobile_errors_are_not_cacheable(mobile):
    for method, path, kwargs in (
        ("get", "/me", {}),
        ("get", "/subscription", {"headers": {"Authorization": "Bearer invalid"}}),
        ("post", "/auth/start", {"json": {}}),
        ("post", "/auth/exchange", {"json": {}}),
        ("post", "/auth/refresh", {"json": {"refresh_token": "bad"}}),
        ("get", "/missing", {}),
    ):
        r = getattr(mobile.client, method)(PREFIX + path, **kwargs)
        assert r.status_code >= 400
        assert "no-store" in r.headers.get("cache-control", ""), path
        assert r.headers.get("referrer-policy") == "no-referrer"


def test_native_discovery_is_public_versioned_and_makes_no_bot_requests(mobile, env, db, monkeypatch):
    from app import notify
    from app.models import MobileRateLimit

    def no_external_call(*args, **kwargs):
        raise AssertionError("discovery must not contact Telegram")

    monkeypatch.setattr(notify, "call", no_external_call)
    result = mobile.client.get(PREFIX + "/config")
    assert result.status_code == 200
    assert result.json() == {"protocol_version": 1, "enabled": True, "configured": True, "status": "ready",
                             "login_ttl": 300, "access_ttl": 900, "session_ttl": 30 * 86400,
                             "poll_interval": 3, "max_sessions": 20}
    assert result.headers["cache-control"] == "no-store"
    assert env.bot_token not in result.text and env.secret_key not in result.text
    assert db.query(MobileRateLimit).count() == 0
    monkeypatch.setattr(env, "mobile_auth_enabled", False)
    result = mobile.client.get(PREFIX + "/config")
    assert result.status_code == 200 and result.json()["status"] == "disabled"
    assert result.json()["configured"] is True and result.json()["enabled"] is False


@pytest.mark.parametrize("url", ["http://shop.example.com", "https://user:password@shop.example.com",
                               "https://[broken", "https://shop.example.com:bad", "https://shop.example.com?secret=x"])
def test_native_discovery_reports_bad_configuration_without_a_500(mobile, env, monkeypatch, url):
    monkeypatch.setattr(env, "public_url", url)
    result = mobile.client.get(PREFIX + "/config")
    assert result.status_code == 200
    assert result.json()["configured"] is False and result.json()["status"] == "not_configured"
    assert url not in result.text
    assert mobile.client.get(PREFIX + "/me").status_code == 503


def test_explicit_environment_disable_is_respected(env, monkeypatch):
    from app.config import Settings
    monkeypatch.setenv("MOBILE_AUTH_ENABLED", "false")
    assert Settings().mobile_auth_enabled is False
    monkeypatch.setenv("MOBILE_AUTH_ENABLED", "true")
    assert Settings().mobile_auth_enabled is True


def test_invalid_refresh_traffic_cannot_accumulate_expired_rate_windows(mobile, db):
    from app.models import MobileRateLimit
    for _ in range(15):
        mobile.advance(61)
        result = mobile.client.post(PREFIX + "/auth/refresh", json={"refresh_token": "invalid"})
        assert result.status_code == 401
    db.expire_all()
    rows = db.query(MobileRateLimit).all()
    assert len(rows) == 2
    assert all(row.expires_at > mobile.stamp for row in rows)


def test_bot_recovery_prunes_expired_sessions_even_when_native_login_is_disabled(mobile, env, db, monkeypatch):
    from app.models import MobileLogin, MobileRefreshToken, MobileSession, User
    pair, _ = mobile.login()
    assert db.query(MobileSession).count() == db.query(MobileRefreshToken).count() == 1
    monkeypatch.setattr(env, "mobile_auth_enabled", False)
    mobile.advance(30 * 86400 + 1)
    assert _sessions_command(mobile).status_code == 200
    db.expire_all()
    assert db.query(MobileSession).count() == db.query(MobileRefreshToken).count() == 0
    assert db.query(MobileLogin).count() == 0
    assert db.query(User).count() == 1


def test_session_activity_is_live_but_does_not_extend_expiry(mobile, db):
    from app.models import MobileSession
    pair, _ = mobile.login()
    row = db.get(MobileSession, pair["session_id"])
    original_expiry = row.expires_at
    original_access_expiry = row.access_expires_at
    original_activity = row.last_used_at
    mobile.advance(61)
    result = mobile.client.get(PREFIX + "/sessions", headers=_bearer(pair))
    assert result.status_code == 200
    current = result.json()["sessions"][0]
    assert current["last_used_at"] == mobile.stamp > original_activity
    db.refresh(row)
    assert row.expires_at == original_expiry and row.access_expires_at == original_access_expiry
    mobile.advance(1)
    again = mobile.client.get(PREFIX + "/sessions", headers=_bearer(pair)).json()["sessions"][0]
    assert again["last_used_at"] == current["last_used_at"]


def test_refresh_budget_follows_family_across_ips_and_does_not_hide_reuse(mobile, db, monkeypatch):
    from app import mobile_auth
    from app.models import MobileRefreshToken
    monkeypatch.setattr(mobile_auth, "REFRESH_PER_MINUTE", 2)
    mobile.stamp = mobile.stamp // 60 * 60 + 1
    first, _ = mobile.login()
    second = _refresh(mobile.client, first).json()
    third_response = mobile.client.post(PREFIX + "/auth/refresh",
        json={"refresh_token": second["refresh_token"]}, headers={"X-Forwarded-For": "198.51.100.72"})
    assert third_response.status_code == 200
    third = third_response.json()
    before = db.query(MobileRefreshToken).count()
    limited = mobile.client.post(PREFIX + "/auth/refresh",
        json={"refresh_token": third["refresh_token"]}, headers={"X-Forwarded-For": "198.51.100.73"})
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
    assert db.query(MobileRefreshToken).count() == before
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(third)).status_code == 200
    # A replay revokes the family even while its successful-refresh budget is full.
    assert _refresh(mobile.client, first).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(third)).status_code == 401


def test_native_audit_records_lifecycle_without_credentials(mobile, db):
    from app.models import Log
    first, attempt = mobile.login()
    second = _refresh(mobile.client, first).json()
    assert _refresh(mobile.client, first).status_code == 401
    db.expire_all()
    records = db.query(Log).filter(Log.action.startswith("Android")).all()
    assert [row.action for row in records] == ["Android session created", "Android session revoked"]
    assert records[1].level == "warn" and "refresh_reuse" in records[1].details
    text = json.dumps([{key: getattr(row, key) for key in ("action", "actor", "details")} for row in records])
    for secret in (attempt.verifier, first["access_token"], first["refresh_token"],
                   second["access_token"], second["refresh_token"]):
        assert secret not in text


def test_revoke_all_closes_only_owners_sessions_and_pending_consent(mobile):
    first, _ = mobile.login(7301)
    second, _ = mobile.login(7301)
    other, _ = mobile.login(7302)
    pending = mobile.start()
    mobile.open(pending, 7301)
    mobile.press(pending, 7301)
    result = mobile.client.delete(PREFIX + "/sessions", headers=_bearer(first))
    assert result.status_code == 200 and result.json() == {"ok": True, "revoked": 2}
    for pair in (first, second):
        assert mobile.client.get(PREFIX + "/me", headers=_bearer(pair)).status_code == 401
        assert _refresh(mobile.client, pair).status_code == 401
    assert mobile.exchange(pending).status_code == 410
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(other)).status_code == 200


def test_recovery_can_revoke_all_when_native_api_is_disabled(mobile, env, monkeypatch):
    first, _ = mobile.login(7301)
    other, _ = mobile.login(7302)
    monkeypatch.setattr(env, "mobile_auth_enabled", False)
    response = mobile.client.delete("/api/app/mobile/sessions", headers=tg(7301))
    assert response.status_code == 200 and response.json()["revoked"] == 1
    assert mobile.client.delete("/api/app/mobile/sessions", headers=tg(7301)).json()["revoked"] == 0
    monkeypatch.setattr(env, "mobile_auth_enabled", True)
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(first)).status_code == 401
    assert mobile.client.get(PREFIX + "/me", headers=_bearer(other)).status_code == 200


@pytest.mark.parametrize("upper_case", [False, True])
def test_upgrade_migrates_legacy_device_only_after_proved_confirmation(mobile, db, monkeypatch, upper_case):
    from app import access
    from app.models import Device, MobileLogin
    installation_id = "abcd0000-1234-4321-8765-abcdef000000"
    legacy_hwid = installation_id.upper() if upper_case else installation_id
    attempt = mobile.start(installation_id=legacy_hwid)
    mobile.open(attempt)
    user = _active_user(db, limit=1)
    device = Device(user_id=user.id, hwid=legacy_hwid, nickname="My existing phone", model="Old model",
                    os="Android", os_version="13", user_agent="FURAI/0.3.0", first_seen=17,
                    last_seen=23, last_import_at=29, blocked=False)
    db.add(device)
    db.commit()
    original = _rows(db, Device)[0]
    assert mobile.exchange(attempt).status_code == 202
    assert _rows(db, Device) == [original]
    mobile.press(attempt)
    invalid = mobile.client.post(PREFIX + "/auth/exchange", json={**attempt.proof, "code_verifier": "Z" * 43})
    assert invalid.status_code == 401
    assert _rows(db, Device) == [original]
    pair = mobile.exchange(attempt).json()
    bound_hwid = "furai:" + hashlib.sha256(installation_id.encode()).hexdigest()
    assert _rows(db, Device) == [{**original, "hwid": bound_hwid}]
    assert db.query(MobileLogin).one().state == "consumed"
    # Existing full device allocation still admits the same upgraded phone.
    link = "vless://00000000-0000-4000-8000-000000000000@vpn.example:443#upgraded"
    monkeypatch.setattr(access, "collect_links", lambda *a, **k: [link])
    response = mobile.client.get(PREFIX + "/subscription", headers=_bearer(pair))
    assert link in base64.b64decode(response.text).decode()
    db.expire_all()
    assert db.query(Device).filter_by(user_id=user.id).count() == 1
    assert db.query(Device).one().id == original["id"]
    assert user.device_limit == 1
    # A different installation is still a different device.
    second, _ = mobile.login()
    response = mobile.client.get(PREFIX + "/subscription", headers=_bearer(second))
    assert link not in base64.b64decode(response.text).decode()
    assert db.query(Device).filter_by(user_id=user.id).count() == 1


def test_upgrade_never_migrates_another_owners_device(mobile, db, monkeypatch):
    from app import access
    from app.models import Device
    installation_id = str(uuid4())
    assert mobile.client.get("/api/app/me", headers=tg(7302)).status_code == 200
    other = _active_user(db, 7302)
    db.add(Device(user_id=other.id, hwid=installation_id, blocked=True, nickname="Other account"))
    db.commit()
    original = _rows(db, Device)[0]
    pair, _ = mobile.login(installation_id=installation_id)
    owner = _active_user(db, limit=1)
    assert _rows(db, Device) == [original]
    link = "vless://00000000-0000-4000-8000-000000000000@vpn.example:443#owner"
    monkeypatch.setattr(access, "collect_links", lambda *a, **k: [link])
    response = mobile.client.get(PREFIX + "/subscription", headers=_bearer(pair))
    assert link in base64.b64decode(response.text).decode()
    db.expire_all()
    assert db.query(Device).filter_by(user_id=owner.id).one().hwid.startswith("furai:")
    assert [row for row in _rows(db, Device) if row["user_id"] == other.id] == [original]


def test_upgrade_preserves_removed_legacy_device(mobile, db, monkeypatch):
    from app import access
    from app.models import Device
    installation_id = str(uuid4())
    attempt = mobile.start(installation_id=installation_id)
    mobile.open(attempt)
    user = _active_user(db, limit=1)
    db.add(Device(user_id=user.id, hwid=installation_id, blocked=True, nickname="Removed phone"))
    db.commit()
    original = _rows(db, Device)[0]
    mobile.press(attempt)
    pair = mobile.exchange(attempt).json()
    assert _rows(db, Device) == [{**original, "hwid": "furai:" + hashlib.sha256(installation_id.encode()).hexdigest()}]
    link = "vless://00000000-0000-4000-8000-000000000000@vpn.example:443#removed"
    monkeypatch.setattr(access, "collect_links", lambda *a, **k: [link])
    response = mobile.client.get(PREFIX + "/subscription", headers=_bearer(pair))
    assert link not in base64.b64decode(response.text).decode()
    db.expire_all()
    assert db.query(Device).one().blocked is True


@pytest.mark.parametrize("legacy_blocked,native_blocked", [(False, False), (True, False), (False, True), (True, True)])
def test_upgrade_collision_keeps_both_rows_and_preserves_removal(mobile, db, legacy_blocked, native_blocked):
    from app.models import Device
    installation_id = str(uuid4())
    attempt = mobile.start(installation_id=installation_id)
    mobile.open(attempt)
    user = _active_user(db, limit=2)
    bound_hwid = "furai:" + hashlib.sha256(installation_id.encode()).hexdigest()
    db.add(Device(user_id=user.id, hwid=installation_id, blocked=legacy_blocked, nickname="Legacy"))
    db.add(Device(user_id=user.id, hwid=bound_hwid, blocked=native_blocked, nickname="Native"))
    db.commit()
    originals = sorted(_rows(db, Device), key=lambda row: row["id"])
    mobile.press(attempt)
    response = mobile.exchange(attempt)
    assert response.status_code == 200, response.text
    after = sorted(_rows(db, Device), key=lambda row: row["id"])
    assert after == [originals[0], {**originals[1], "blocked": legacy_blocked or native_blocked}]
    db.expire_all()
    assert user.device_limit == 2


def test_upgrade_refuses_ambiguous_legacy_uuid_rows_without_consuming_consent(mobile, db):
    from app.models import Device, MobileLogin, MobileSession
    installation_id = "abcd0000-1234-4321-8765-abcdef000000"
    attempt = mobile.start(installation_id=installation_id)
    mobile.open(attempt)
    user = _active_user(db, limit=2)
    db.add(Device(user_id=user.id, hwid=installation_id, blocked=False))
    db.add(Device(user_id=user.id, hwid=installation_id.upper(), blocked=True))
    db.commit()
    originals = _rows(db, Device)
    mobile.press(attempt)
    response = mobile.exchange(attempt)
    assert response.status_code == 409 and response.json()["detail"] == "device_migration_conflict"
    assert _rows(db, Device) == originals
    assert db.query(MobileSession).count() == 0
    assert db.query(MobileLogin).one().state == "approved"
