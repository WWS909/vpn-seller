"""A backup restore cannot undo native logout or revive a consumed login.

The database move is different: it copies the current state without rewinding it.
All credentials and Telegram identities here are synthetic and stay local.
"""

from __future__ import annotations

import json
import secrets
from uuid import uuid4
import zipfile

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from conftest import TEST_DB, tg


def _approved(db, who: int = 778001):
    from app import mobile_auth

    verifier = secrets.token_urlsafe(32)
    request = mobile_auth.create_login(
        db, code_challenge=mobile_auth.pkce_challenge(verifier), installation_id=str(uuid4()),
        device_name="Restore test Android", bot_username="shop_test_bot",
    )
    assert mobile_auth.open_login(db, request["login_id"], {
        "id": who, "first_name": "Restore customer", "language_code": "ru",
    }) is not None
    assert mobile_auth.confirm_login(db, request["login_id"], who, approve=True)
    return request["login_id"], verifier


def _native_tables():
    from app.models import MobileLogin, MobileRateLimit, MobileRefreshToken, MobileSession
    return (MobileLogin.__table__, MobileSession.__table__, MobileRefreshToken.__table__,
            MobileRateLimit.__table__)


def _snapshot(db):
    return {
        table.name: sorted(
            [dict(row) for row in db.execute(select(table)).mappings()],
            key=lambda row: str(row[next(iter(table.primary_key.columns)).name]),
        ) for table in _native_tables()
    }


def test_restore_does_not_revive_logout_or_approved_login(client, env, db, monkeypatch):
    from app import backup, mobile_auth
    from app.db import SessionLocal
    from app.models import Plan, User, now

    monkeypatch.setattr(env, "mobile_auth_enabled", True)
    login_id, verifier = _approved(db)
    pair, status = mobile_auth.exchange(db, login_id, verifier)
    assert status == 200
    pending_id, pending_verifier = _approved(db)
    user = db.query(User).filter_by(tg_id=778001).one()
    user.plan = db.query(Plan).filter(Plan.is_trial.is_(False)).first()
    user.expires_at = now() + 86400
    user.ref_balance = 42
    db.commit()
    saved_subscription = (user.expires_at, user.sub_token, user.plan_id, user.ref_balance)
    plans = db.query(Plan).count()
    mobile_auth.rate_limit(db, "restore-test", "synthetic-subject", 2)
    archive = backup.make(db)
    with zipfile.ZipFile(archive) as saved:
        tables = json.loads(saved.read("db.json"))["tables"]
        assert all(tables[t.name] for t in _native_tables())
        assert any(row["state"] == "approved" for row in tables["mobile_logins"])
        assert tables["mobile_sessions"][0]["revoked_at"] == 0

    headers = {"Authorization": "Bearer " + pair["access_token"]}
    assert client.get("/api/mobile/me", headers=headers).status_code == 200
    assert client.post("/api/mobile/auth/logout", json={
        "refresh_token": pair["refresh_token"],
    }).status_code == 200
    assert client.get("/api/mobile/me", headers=headers).status_code == 401
    mobile_auth.cancel_login(db, pending_id, pending_verifier)
    db.close()  # restore reconfigures SessionLocal; release the old engine connection

    counts = backup.restore(str(archive), force=True)
    assert all(counts[t.name] == 0 for t in _native_tables())
    with SessionLocal() as restored:
        assert not any(_snapshot(restored).values())
        user = restored.query(User).filter_by(tg_id=778001).one()
        assert (user.expires_at, user.sub_token, user.plan_id, user.ref_balance) == saved_subscription
        assert restored.query(Plan).count() == plans
    assert client.get("/api/mobile/me", headers=headers).status_code == 401
    assert client.post("/api/mobile/auth/refresh", json={
        "refresh_token": pair["refresh_token"],
    }).status_code == 401
    assert client.post("/api/mobile/auth/exchange", json={
        "login_id": pending_id, "code_verifier": pending_verifier,
    }).status_code == 401
    # The existing Telegram identity and paid customer state still work normally.
    profile = client.get("/api/app/me", headers=tg(778001))
    assert profile.status_code == 200 and profile.json()["active"] is True
    assert profile.json()["ref_balance"] == 42


@pytest.mark.skipif(bool(TEST_DB), reason="database move starts from SQLite")
def test_database_move_preserves_current_native_state(client, env, db, monkeypatch, tmp_path):
    from app import dbmove, mobile_auth

    monkeypatch.setattr(env, "mobile_auth_enabled", True)
    login_id, verifier = _approved(db)
    first, status = mobile_auth.exchange(db, login_id, verifier)
    assert status == 200
    current = mobile_auth.refresh(db, first["refresh_token"])
    pending_id, pending_verifier = _approved(db)
    mobile_auth.rate_limit(db, "move-test", "synthetic-subject", 2)
    before = _snapshot(db)
    db.rollback()

    destination = f"sqlite:///{tmp_path}/native-move-target.db"
    copied = dbmove.copy(env.database_url, destination)
    assert copied["ok"] is True
    engine = create_engine(destination)
    try:
        with Session(engine) as moved:
            assert _snapshot(moved) == before
            assert mobile_auth.authenticate(moved, "Bearer " + current["access_token"]).user.tg_id == 778001
            assert mobile_auth.exchange(moved, pending_id, pending_verifier)[1] == 200
    finally:
        engine.dispose()
