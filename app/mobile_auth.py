"""Native authentication, independent of Mini App and admin credentials.

Telegram identifies the approver through the existing secret-protected webhook.
The Android installation proves possession of a fresh S256 verifier. Confirmation,
redemption and refresh rotation are database compare-and-swap operations, including
across workers/restarts. This is a custom protocol, not an OAuth/OIDC provider.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import settings as env
from .models import Device, Log, MobileLogin, MobileRateLimit, MobileRefreshToken, MobileSession, User, now

LOGIN_TTL = 300
ACCESS_TTL = 900
SESSION_TTL = 30 * 86400             # absolute lifetime; refresh never extends it
POLL_INTERVAL = 3
MAX_SESSIONS = 20
REFRESH_PER_MINUTE = 10
ACTIVITY_INTERVAL = 60
START_PREFIX = "furai_"
CALLBACK_PREFIX = "fma:"
_LOGIN_ID = re.compile(r"[A-Za-z0-9_-]{32}\Z")
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}\Z")
_ACCESS = re.compile(r"fma_[A-Za-z0-9_-]{43}\Z")
_REFRESH = re.compile(r"fmr_[A-Za-z0-9_-]{43}\Z")


def configured() -> bool:
    """Local readiness only: discovery must not contact Telegram or expose keys."""
    try:
        url = urlsplit(env.public_url)
        return bool(url.scheme == "https" and url.hostname and not url.username and not url.password
                    and not url.query and not url.fragment and url.path in ("", "/")
                    and (url.port is None or 1 <= url.port <= 65535)
                    and env.bot_token and len(env.secret_key) >= 32)
    except ValueError:
        return False


def configuration() -> dict:
    ready = configured()
    enabled = bool(env.mobile_auth_enabled)
    return {"protocol_version": 1, "enabled": enabled, "configured": ready,
            "status": "disabled" if not enabled else ("ready" if ready else "not_configured"),
            "login_ttl": LOGIN_TTL, "access_ttl": ACCESS_TTL, "session_ttl": SESSION_TTL,
            "poll_interval": POLL_INTERVAL, "max_sessions": MAX_SESSIONS}


def ensure_enabled() -> None:
    if not env.mobile_auth_enabled:
        raise HTTPException(404, "not_found")
    if not configured():
        raise HTTPException(503, "mobile_auth_not_configured")


def _digest(purpose: str, value: str) -> str:
    return hmac.new(env.secret_key.encode(), ("mobile:" + purpose + ":" + value).encode(),
                    hashlib.sha256).hexdigest()


def pkce_challenge(verifier: str) -> str:
    if not _VERIFIER.fullmatch(verifier):
        raise HTTPException(401, "invalid_login_proof")
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")


def clean_device_name(value: str) -> str:
    # Display text only, never identity. Drop controls/bidi overrides before HTML.
    return " ".join("".join(c for c in value if not unicodedata.category(c).startswith("C")).split())[:64] or "FURAI Android"


def rate_limit(db: Session, scope: str, subject: str, limit: int, seconds: int = 60) -> None:
    """Durable fixed-window budget, with no raw IPs and no process-local bypass.

    Run before the operation's transaction. Both INSERT races and counter updates
    are handled in SQL; a rejected request does not roll back previously paid budgets.
    """
    stamp = now()
    until = (stamp // seconds + 1) * seconds
    key = _digest("rate", f"{scope}:{subject}:{stamp // seconds}")
    # Even traffic made exclusively of invalid exchange/refresh requests must
    # not retain an unbounded history of counters. The indexed delete shares
    # the transaction already needed to update the budget.
    db.execute(delete(MobileRateLimit).where(MobileRateLimit.expires_at <= stamp))
    created = False

    def increment() -> int:
        return db.execute(update(MobileRateLimit).where(
            MobileRateLimit.key == key, MobileRateLimit.count < limit,
        ).values(count=MobileRateLimit.count + 1).execution_options(synchronize_session=False)).rowcount

    if not increment():
        if db.get(MobileRateLimit, key) is not None:
            db.rollback()
            raise HTTPException(429, "rate_limited", headers={"Retry-After": str(max(1, until - stamp))})
        try:
            with db.begin_nested():
                db.add(MobileRateLimit(key=key, count=1, expires_at=until))
                db.flush()
                created = True
        except IntegrityError:
            if not increment():
                db.rollback()
                raise HTTPException(429, "rate_limited", headers={"Retry-After": str(max(1, until - stamp))})
    if created and scope.endswith(":all"):
        # One winner per global operation window also prunes old authentication
        # records. Bot recovery gets such a shared budget even when login is off.
        _prune_expired(db, stamp)
    db.commit()


def cleanup(db: Session) -> None:
    """Prune native state only. Expiry checks do not depend on this maintenance."""
    _prune_expired(db, now())
    db.commit()


def _prune_expired(db: Session, stamp: int) -> None:
    db.execute(delete(MobileLogin).where(MobileLogin.expires_at < stamp - 3600))
    db.execute(delete(MobileRateLimit).where(MobileRateLimit.expires_at <= stamp))
    db.execute(delete(MobileSession).where(MobileSession.expires_at <= stamp))
    # Refresh hashes follow their session through the database ON DELETE CASCADE.


def _audit(db: Session, action: str, user_id: int, details: str, *, warning: bool = False) -> None:
    """Append in the caller's transaction. Never log credentials or proof bytes."""
    db.add(Log(action=action, actor="system", details=f"user:{user_id}; {details}"[:2000],
               level="warn" if warning else "info"))


def _installation_hwid(installation_id: str) -> str:
    return "furai:" + hashlib.sha256(installation_id.encode()).hexdigest()


def _migrate_legacy_device(db: Session, user_id: int, bound_hwid: str) -> None:
    """Keep the device row when an existing Android 0.3.0 installation upgrades.

    Called only after proved, approved consent, while the owner's User row is
    locked just as it is for access.register_device. No raw installation UUID
    enters native auth storage. Only this owner's existing UUID rows are eligible;
    their nickname, removal flag, history and occupied slots are preserved.
    """
    devices = db.query(Device.id, Device.hwid, Device.blocked).filter(
        Device.user_id == user_id).order_by(Device.id).all()
    target = next((row for row in devices if row.hwid == bound_hwid), None)
    legacy = []
    for row in devices:
        if not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", row.hwid):
            continue
        # StartBody uses the same canonicalization before binding the proof.
        if hmac.compare_digest(_installation_hwid(str(UUID(row.hwid))), bound_hwid):
            legacy.append(row)
    if not legacy:
        return
    if target is None:
        if len(legacy) != 1:
            # Do not choose which of several old representations to replace.
            # Consent stays usable after the existing device list is corrected.
            db.rollback()
            raise HTTPException(409, "device_migration_conflict")
        source = legacy[0]
        changed = db.execute(update(Device).where(
            Device.id == source.id, Device.user_id == user_id, Device.hwid == source.hwid,
        ).values(hwid=bound_hwid).execution_options(synchronize_session=False)).rowcount
        if changed:
            _audit(db, "Android device migrated", user_id, f"device:{source.id}")
    elif any(row.blocked for row in legacy):
        # Existing duplicates keep their slots. A removed legacy identity must
        # not become active through a pre-existing native representation.
        changed = db.execute(update(Device).where(
            Device.id == target.id, Device.user_id == user_id, Device.blocked.isnot(True),
        ).values(blocked=True).execution_options(synchronize_session=False)).rowcount
        if changed:
            _audit(db, "Android device removal preserved", user_id, f"device:{target.id}")


def create_login(db: Session, *, code_challenge: str, installation_id: str,
                 device_name: str, bot_username: str) -> dict:
    ensure_enabled()
    # Exactly one canonical S256 digest, with no plain/downgrade alternative.
    try:
        raw = base64.urlsafe_b64decode(code_challenge + "=")
    except (ValueError, TypeError):
        raw = b""
    if len(raw) != 32 or base64.urlsafe_b64encode(raw).decode().rstrip("=") != code_challenge:
        raise HTTPException(422, "invalid_code_challenge")
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", bot_username):
        raise HTTPException(503, "bot_unavailable")
    cleanup(db)
    stamp = now()
    login_id = secrets.token_urlsafe(24)
    code = f"{secrets.randbelow(100_000_000):08d}"
    db.add(MobileLogin(request_hash=_digest("login", login_id), code_challenge=code_challenge,
                       device_hwid=_installation_hwid(installation_id),
                       device_name=clean_device_name(device_name), verification_code=code,
                       created_at=stamp, expires_at=stamp + LOGIN_TTL, state="pending", next_poll_at=0))
    db.commit()
    return {"login_id": login_id, "telegram_url": f"https://t.me/{bot_username}?start={START_PREFIX}{login_id}",
            "verification_code": code, "expires_in": LOGIN_TTL, "expires_at": stamp + LOGIN_TTL,
            "interval": POLL_INTERVAL}


def _login(db: Session, login_id: str) -> MobileLogin | None:
    if not _LOGIN_ID.fullmatch(login_id):
        return None
    return db.get(MobileLogin, _digest("login", login_id), populate_existing=True)


def open_login(db: Session, login_id: str, sender: dict) -> MobileLogin | None:
    """Only the bot calls this, after checking a private chat and its sender.

    Merely opening the link binds the approver, but cannot create a session.
    Other Telegram accounts cannot replace the first bound account.
    """
    ensure_enabled()
    row = _login(db, login_id)
    if row is None or row.expires_at <= now() or row.state not in ("pending", "opened"):
        return None
    uid = sender.get("id")
    if not isinstance(uid, int) or isinstance(uid, bool) or not 0 < uid < 2**63 or sender.get("is_bot"):
        return None
    if row.user_id is not None:
        user = db.get(User, row.user_id, populate_existing=True)
        return row if user and user.tg_id == uid and not user.is_blocked else None
    from .routers.app_api import current_user
    user = current_user(db, sender)
    if user.is_blocked:
        return None
    won = db.execute(update(MobileLogin).where(
        MobileLogin.request_hash == row.request_hash, MobileLogin.state == "pending",
        MobileLogin.user_id.is_(None), MobileLogin.expires_at > now(),
    ).values(state="opened", user_id=user.id).execution_options(synchronize_session=False)).rowcount
    db.commit()
    row = _login(db, login_id)
    return row if row and (won or row.user_id == user.id) and row.state == "opened" else None


def confirm_login(db: Session, login_id: str, tg_id: int, *, approve: bool) -> bool:
    """Exactly one explicit decision by the bound Telegram account."""
    ensure_enabled()
    row = _login(db, login_id)
    if row is None or row.user_id is None:
        return False
    user = db.get(User, row.user_id, populate_existing=True)
    if user is None or user.tg_id != tg_id or user.is_blocked:
        return False
    won = db.execute(update(MobileLogin).where(
        MobileLogin.request_hash == row.request_hash, MobileLogin.state == "opened",
        MobileLogin.user_id == user.id, MobileLogin.expires_at > now(),
    ).values(state="approved" if approve else "denied").execution_options(synchronize_session=False)).rowcount
    db.commit()
    return bool(won)


def _proved_login(db: Session, login_id: str, verifier: str) -> MobileLogin:
    challenge = pkce_challenge(verifier)
    row = _login(db, login_id)
    if row is None or not hmac.compare_digest(row.code_challenge, challenge):
        # No state, Telegram id or account existence is exposed without the proof.
        raise HTTPException(401, "invalid_login_proof")
    if row.expires_at <= now() or row.state in ("denied", "cancelled", "consumed"):
        raise HTTPException(410, "login_unavailable")
    return row


def _new_pair() -> tuple[str, str]:
    return "fma_" + secrets.token_urlsafe(32), "fmr_" + secrets.token_urlsafe(32)


def _tokens(session: MobileSession, access_token: str, refresh_token: str, stamp: int) -> dict:
    return {"token_type": "Bearer", "access_token": access_token, "refresh_token": refresh_token,
            "expires_in": min(ACCESS_TTL, session.expires_at - stamp),
            "refresh_expires_in": session.expires_at - stamp, "session_id": session.id}


def exchange(db: Session, login_id: str, verifier: str) -> tuple[dict, int]:
    ensure_enabled()
    row = _proved_login(db, login_id, verifier)
    stamp = now()
    if row.state != "approved":
        won = db.execute(update(MobileLogin).where(
            MobileLogin.request_hash == row.request_hash, MobileLogin.expires_at > stamp,
            MobileLogin.state.in_(("pending", "opened")), MobileLogin.next_poll_at <= stamp,
        ).values(next_poll_at=stamp + POLL_INTERVAL).execution_options(synchronize_session=False)).rowcount
        db.commit()
        if not won:
            # A concurrent approval/denial is observed on the next bounded poll.
            raise HTTPException(429, "slow_down", headers={"Retry-After": str(POLL_INTERVAL)})
        return {"status": "pending", "interval": POLL_INTERVAL,
                "expires_in": max(0, row.expires_at - stamp)}, 202
    user = db.get(User, row.user_id, populate_existing=True)
    if user is None or user.is_blocked:
        raise HTTPException(403, "account_unavailable")
    # The user row serializes concurrent grants and protects the per-account cap.
    # It also rechecks a block/delete committed since the initial SELECT.
    account = db.execute(update(User).where(User.id == user.id, User.is_blocked.is_(False))
                         .values(last_settings_at=User.last_settings_at)
                         .execution_options(synchronize_session=False)).rowcount
    if not account:
        db.rollback()
        raise HTTPException(403, "account_unavailable")
    stamp = now()
    count = db.query(MobileSession).filter(MobileSession.user_id == user.id,
                                          MobileSession.revoked_at == 0, MobileSession.expires_at > stamp).count()
    if count >= MAX_SESSIONS:
        db.rollback()
        raise HTTPException(409, "session_limit_reached")
    access_token, refresh_token = _new_pair()
    # Consumption and token insertion commit together; a crash cannot consume a
    # grant without its session, or mint two sessions for one confirmation.
    won = db.execute(update(MobileLogin).where(
        MobileLogin.request_hash == row.request_hash, MobileLogin.state == "approved",
        MobileLogin.user_id == user.id, MobileLogin.expires_at > stamp,
    ).values(state="consumed").execution_options(synchronize_session=False)).rowcount
    if not won:
        db.rollback()
        raise HTTPException(410, "login_unavailable")
    _migrate_legacy_device(db, user.id, row.device_hwid)
    session = MobileSession(id=secrets.token_hex(16), user_id=user.id,
                            device_hwid=row.device_hwid, device_name=row.device_name,
                            created_at=stamp, last_used_at=stamp, expires_at=stamp + SESSION_TTL,
                            access_hash=_digest("access", access_token), access_expires_at=stamp + ACCESS_TTL,
                            refresh_hash=_digest("refresh", refresh_token), revoked_at=0)
    db.add(session)
    db.flush()
    db.add(MobileRefreshToken(token_hash=session.refresh_hash, session_id=session.id, created_at=stamp))
    _audit(db, "Android session created", user.id, f"session:{session.id}; {session.device_name}")
    db.commit()
    return _tokens(session, access_token, refresh_token, stamp), 200


def cancel_login(db: Session, login_id: str, verifier: str) -> None:
    ensure_enabled()
    row = _proved_login(db, login_id, verifier)
    changed = db.execute(update(MobileLogin).where(
        MobileLogin.request_hash == row.request_hash, MobileLogin.expires_at > now(),
        MobileLogin.state.in_(("pending", "opened", "approved")),
    ).values(state="cancelled").execution_options(synchronize_session=False)).rowcount
    db.commit()
    if not changed:
        raise HTTPException(410, "login_unavailable")


def _unauthorized() -> HTTPException:
    return HTTPException(401, "invalid_session", headers={"WWW-Authenticate": "Bearer"})


def _revoke(db: Session, session_id: str, reason: str) -> None:
    session = db.get(MobileSession, session_id)
    changed = db.execute(update(MobileSession).where(MobileSession.id == session_id, MobileSession.revoked_at == 0)
                         .values(revoked_at=now(), revoked_reason=reason)
                         .execution_options(synchronize_session=False)).rowcount
    if changed and session is not None:
        _audit(db, "Android session revoked", session.user_id, f"session:{session_id}; reason:{reason}",
               warning=reason == "refresh_reuse")
    db.commit()


def refresh(db: Session, refresh_token: str) -> dict:
    ensure_enabled()
    if not _REFRESH.fullmatch(refresh_token):
        raise _unauthorized()
    digest = _digest("refresh", refresh_token)
    record = db.get(MobileRefreshToken, digest, populate_existing=True)
    session = db.get(MobileSession, record.session_id, populate_existing=True) if record else None
    stamp = now()
    if session is None or session.revoked_at or session.expires_at <= stamp:
        raise _unauthorized()
    if record.used_at or not hmac.compare_digest(session.refresh_hash, digest):
        _revoke(db, session.id, "refresh_reuse")
        raise _unauthorized()
    # A valid refresh can otherwise generate arbitrarily many retained spent
    # hashes by moving between IPs. Replay detection above is never throttled.
    rate_limit(db, "refresh-session", session.id, REFRESH_PER_MINUTE)
    user = db.get(User, session.user_id, populate_existing=True)
    if user is None or user.is_blocked:
        _revoke(db, session.id, "account_unavailable")
        raise _unauthorized()
    session_id = session.id
    account = db.execute(update(User).where(User.id == user.id, User.is_blocked.is_(False))
                         .values(last_settings_at=User.last_settings_at)
                         .execution_options(synchronize_session=False)).rowcount
    if not account:
        db.rollback()
        _revoke(db, session_id, "account_unavailable")
        raise _unauthorized()
    stamp = now()
    access_token, new_refresh = _new_pair()
    new_hash = _digest("refresh", new_refresh)
    won = db.execute(update(MobileSession).where(
        MobileSession.id == session_id, MobileSession.refresh_hash == digest,
        MobileSession.revoked_at == 0, MobileSession.expires_at > stamp,
    ).values(refresh_hash=new_hash, access_hash=_digest("access", access_token),
             access_expires_at=min(stamp + ACCESS_TTL, session.expires_at), last_used_at=stamp)
        .execution_options(synchronize_session=False)).rowcount
    if not won:
        # Strict rotation: two callers with the same refresh cannot fork a family.
        # Android must serialize refresh and must not retry an uncertain response.
        db.rollback()
        _revoke(db, session_id, "refresh_reuse")
        raise _unauthorized()
    db.execute(update(MobileRefreshToken).where(MobileRefreshToken.token_hash == digest)
               .values(used_at=stamp).execution_options(synchronize_session=False))
    db.add(MobileRefreshToken(token_hash=new_hash, session_id=session_id, created_at=stamp))
    result = _tokens(session, access_token, new_refresh, stamp)
    db.commit()
    return result


@dataclass(frozen=True)
class Principal:
    user: User
    session: MobileSession


def authenticate(db: Session, authorization: str) -> Principal:
    ensure_enabled()
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not _ACCESS.fullmatch(token):
        raise _unauthorized()
    stamp = now()
    session = db.query(MobileSession).filter(
        MobileSession.access_hash == _digest("access", token), MobileSession.revoked_at == 0,
        MobileSession.expires_at > stamp, MobileSession.access_expires_at > stamp,
    ).populate_existing().first()
    user = db.get(User, session.user_id, populate_existing=True) if session else None
    if session is None or user is None:
        raise _unauthorized()
    if user.is_blocked:
        _revoke(db, session.id, "account_unavailable")
        raise _unauthorized()
    if session.last_used_at <= stamp - ACTIVITY_INTERVAL:
        # Session lists show real API activity, without a write per request and
        # without extending either access or the absolute session lifetime.
        touched = db.execute(update(MobileSession).where(
            MobileSession.id == session.id, MobileSession.access_hash == _digest("access", token),
            MobileSession.revoked_at == 0, MobileSession.expires_at > stamp,
            MobileSession.access_expires_at > stamp, MobileSession.last_used_at <= stamp - ACTIVITY_INTERVAL,
        ).values(last_used_at=stamp).execution_options(synchronize_session=False)).rowcount
        db.commit()
        if touched:
            db.refresh(session)
    return Principal(user, session)


def logout(db: Session, refresh_token: str) -> None:
    """An expired access token must not prevent logout. Invalid tokens are a no-op.

    A spent refresh may still revoke its own family, never another person's.
    """
    ensure_enabled()
    if _REFRESH.fullmatch(refresh_token):
        record = db.get(MobileRefreshToken, _digest("refresh", refresh_token))
        if record:
            _revoke(db, record.session_id, "logout")


def sessions(db: Session, user_id: int, current: str = "") -> dict:
    stamp = now()
    # A sign-in exists before its first VPN import, and several sign-ins can
    # share a slot. Never expose the installation identifier to either client.
    rows = db.query(MobileSession, Device.id).outerjoin(Device, (
        (Device.user_id == MobileSession.user_id) & (Device.hwid == MobileSession.device_hwid)
    )).filter(
        MobileSession.user_id == user_id, MobileSession.revoked_at == 0, MobileSession.expires_at > stamp,
    ).order_by(MobileSession.created_at.desc(), MobileSession.id).all()
    return {"max_sessions": MAX_SESSIONS,
            "sessions": [{"id": row.id, "device_id": device_id, "device_name": row.device_name, "created_at": row.created_at,
                          "last_used_at": row.last_used_at, "expires_at": row.expires_at,
                          "current": row.id == current} for row, device_id in rows]}


def recovery_sessions(db: Session, user_id: int) -> dict:
    """Telegram also lets the owner cancel outstanding requests before exchange."""
    result = sessions(db, user_id)
    result["pending_count"] = db.query(MobileLogin).filter(
        MobileLogin.user_id == user_id, MobileLogin.state.in_(("opened", "approved")),
        MobileLogin.expires_at > now(),
    ).count()
    return result


def revoke_session(db: Session, user_id: int, session_id: str) -> None:
    # Owner scope is in the UPDATE itself; another customer's id is never enough.
    if not re.fullmatch(r"[0-9a-f]{32}", session_id):
        raise HTTPException(404, "session_not_found")
    known = db.query(MobileSession.id).filter_by(id=session_id, user_id=user_id).first()
    if not known:
        raise HTTPException(404, "session_not_found")
    changed = db.execute(update(MobileSession).where(
        MobileSession.id == session_id, MobileSession.user_id == user_id, MobileSession.revoked_at == 0,
    ).values(revoked_at=now(), revoked_reason="user_revoked").execution_options(synchronize_session=False)).rowcount
    if changed:
        _audit(db, "Android session revoked", user_id, f"session:{session_id}; reason:user_revoked")
    db.commit()


def revoke_all(db: Session, user_id: int) -> int:
    """Revoke this owner's sessions and already-bound pending consents atomically."""
    exists = db.execute(update(User).where(User.id == user_id)
                        .values(last_settings_at=User.last_settings_at)
                        .execution_options(synchronize_session=False)).rowcount
    if not exists:
        db.rollback()
        raise _unauthorized()
    stamp = now()
    count = db.execute(update(MobileSession).where(
        MobileSession.user_id == user_id, MobileSession.revoked_at == 0, MobileSession.expires_at > stamp,
    ).values(revoked_at=stamp, revoked_reason="user_revoked_all")
        .execution_options(synchronize_session=False)).rowcount
    cancelled = db.execute(update(MobileLogin).where(
        MobileLogin.user_id == user_id, MobileLogin.state.in_(("opened", "approved")),
    ).values(state="cancelled").execution_options(synchronize_session=False)).rowcount
    if count or cancelled:
        _audit(db, "Android sessions revoked", user_id, f"sessions:{count}; pending logins:{cancelled}")
    db.commit()
    return count
