"""API of the admin panel. Everything except /login requires a token."""

from __future__ import annotations

import datetime as dt
import html
import json
import re
import threading
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import BigInteger, and_, exists, func, literal, or_, update
from sqlalchemy.orm import Session

from .. import access, auth, billing, clients, core, fleet, loyalty, monitor, notify, operations, payments
from ..config import settings as env
from ..db import contains_text, get_db
from ..models import (AccessPool, AdminBatch, PoolLocation, GB, Broadcast, CustomerEvent, SupportMessage, Device, Gift, Log, Payout, Plan, Promo, Review,
                      Receipt, SavedStyle, Server, Source, Transaction, User, now)
from ..vip import FOREVER
from ..providers import KINDS, TAG_KINDS, PanelError, drop_session, normalize_url, panel_for
from ..providers import node as nodes

router = APIRouter(prefix="/api/admin", tags=["admin"])
A = Depends(auth.admin_required)


# ================================================================ login
class LoginBody(BaseModel):
    login: str = Field(..., max_length=128)
    password: str = Field(..., max_length=256)


def _tell_admins(text: str) -> None:
    """A note to the admins about sign-ins. Sent aside, so neither the owner
    nor someone hammering the form waits for Telegram longer than a moment."""
    th = threading.Thread(target=notify.admins, args=(text,), daemon=True)
    th.start()
    th.join(timeout=0.5)


def _sign_in_notes(ip: str, ua: str) -> dict[str, str]:
    where = html.escape(ip or "?") + (f" ({html.escape(auth.device(ua))})" if auth.device(ua) else "")
    mins = auth.LOCK_SECONDS // 60
    return {
        "new": f"Вход в панель по паролю с нового адреса: {where}.\n"
               "Если это были не вы — смените пароль: на сервере <code>vpn-seller</code> → «Сменить токен, ID или пароль».\n\n"
               f"Panel sign-in with the password from a new address: {where}.\n"
               "If it was not you, change the password on the server: <code>vpn-seller</code> → Change token, IDs or password.",
        "ip": f"Кто-то подбирает пароль к панели: {auth.MAX_ATTEMPTS} неверных попыток подряд с {where}. "
              f"Этот адрес закрыт на {mins} минут.\n\n"
              f"Someone is guessing the panel password: {auth.MAX_ATTEMPTS} wrong tries in a row from {where}. "
              f"The address is shut for {mins} minutes.",
        "all": f"Много неверных паролей к панели с разных адресов ({auth.MAX_ALL} за {mins} минут). "
               f"Вход по паролю закрыт для всех на {mins} минут; из бота (/admin) войти можно.\n\n"
               f"Many wrong panel passwords from different addresses ({auth.MAX_ALL} in {mins} minutes). "
               f"Password sign-in is shut for everyone for {mins} minutes; signing in from the bot (/admin) still works.",
    }


@router.post("/login")
def login(body: LoginBody, request: Request, db: Session = Depends(get_db)):
    ip = auth.client_ip(request)
    ua = request.headers.get("user-agent", "")
    left = auth.locked(ip)
    if left:
        raise HTTPException(429, f"too many attempts, wait {left // 60 + 1} min")
    if not auth.check_credentials(body.login, body.password):
        shut = auth.failed(ip)
        core.audit(db, "Admin login failed", ip, body.login[:64], level="warn")
        if shut:                                   # told once, when the address (or everyone) is shut
            _tell_admins(_sign_in_notes(ip, ua)[shut])
        raise HTTPException(401, "wrong login or password")
    if len(env.secret_key) < 32:
        raise HTTPException(503, "SECRET_KEY is not set on the server")
    auth.succeeded(ip)
    # A new address: the password was used before, but never from here (the
    # log keeps half a year). The very first sign-in after install is not news.
    seen = (db.query(Log.actor).filter(Log.action == "Admin login").distinct().limit(500).all())
    known = {a for (a,) in seen}
    core.audit(db, "Admin login", ip, body.login[:64] + (f" · {auth.device(ua)}" if auth.device(ua) else ""))
    if known and ip[:64] not in known:
        _tell_admins(_sign_in_notes(ip, ua)["new"])
    return {"token": auth.create_token(body.login)}


@router.post("/tg-login")
def tg_login(request: Request, db: Session = Depends(get_db)):
    """The panel opened from the bot: Telegram's signature proves who it is,
    so an admin from ADMIN_TELEGRAM_IDS gets in without a password."""
    ip = auth.client_ip(request)
    if auth.locked(ip, password=False):
        raise HTTPException(429, "too many attempts")
    # A fresh signature only: an initData copied from somewhere old is refused.
    user = auth.verify_init_data(request.headers.get("x-init-data", ""), max_age=3600)
    from .. import team
    member = None if int(user["id"]) in env.admin_telegram_ids else team.member(db, int(user["id"]))
    if int(user["id"]) not in env.admin_telegram_ids and member is None:
        auth.failed(ip, password=False)
        core.audit(db, "Panel from Telegram refused", f"tg:{user['id']}", "not an admin", level="warn")
        raise HTTPException(403, "not an admin")
    if len(env.secret_key) < 32:
        raise HTTPException(503, "SECRET_KEY is not set on the server")
    name = "@" + user["username"] if user.get("username") else f"tg:{user['id']}"
    if member is not None:
        name = (member.name or name)[:40] + f" (tg:{user['id']})"
        core.audit(db, "Team member signed in", name, ip)
        return {"token": auth.create_token(name, team_tg=int(user["id"])), "name": name}
    core.audit(db, "Admin login via Telegram", name, ip)
    return {"token": auth.create_token(name, owner_tg=int(user["id"])), "name": name}


@router.get("/me")
def whoami(authorization: str = Header(default=""), db: Session = Depends(get_db), name=A):
    """Who is signed in and which sections they may open (the menu shows only those)."""
    from .. import team
    claims = auth.token_claims(authorization)
    if claims.get("team"):
        m = team.member(db, int(claims["team"]))
        return {"name": name, "owner": False, "sections": (m.sections or "").split(",") if m else []}
    return {"name": name, "can_test_cast": bool(claims.get("owner_tg") in env.admin_telegram_ids), "owner": True, "sections": list(team.SECTIONS)}


# ================================================================ team (the owner only)
class TeamBody(BaseModel):
    tg_id: int = Field(..., ge=1)
    name: str = Field("", max_length=64)
    sections: list[str] = Field(default_factory=list)
    enabled: bool = True


@router.get("/team")
def team_list(db: Session = Depends(get_db), _=A):
    from .. import team
    from ..models import TeamMember
    return {"members": [team.out(m) for m in db.query(TeamMember).order_by(TeamMember.id).all()],
            "sections": list(team.SECTIONS), "owners": sorted(env.admin_telegram_ids)}


@router.post("/team")
def team_save(body: TeamBody, db: Session = Depends(get_db), admin=A):
    from .. import team
    from ..models import TeamMember
    if body.tg_id in env.admin_telegram_ids:
        raise HTTPException(400, "this account is an owner already (ADMIN_TELEGRAM_IDS)")
    m = db.query(TeamMember).filter(TeamMember.tg_id == body.tg_id).first() or TeamMember(tg_id=body.tg_id)
    m.name = body.name.strip()
    m.sections = team.clean_sections(body.sections)
    m.enabled = body.enabled
    db.add(m)
    db.commit()
    core.audit(db, "Team member saved", admin, f"tg:{m.tg_id} {m.name}: {m.sections or '—'}"
               + ("" if m.enabled else " (off)"))
    return team.out(m)


@router.delete("/team/{tg_id}")
def team_delete(tg_id: int, db: Session = Depends(get_db), admin=A):
    from ..models import TeamMember
    n = db.query(TeamMember).filter(TeamMember.tg_id == tg_id).delete()
    db.commit()
    if n:
        core.audit(db, "Team member removed", admin, f"tg:{tg_id}")
    return {"removed": n}


@router.post("/logout")
def logout(authorization: str = Header(default="")):
    """Sign out: the token of this browser stops working right away."""
    if authorization.startswith("Bearer "):
        auth.revoke(authorization[7:])
    return {"ok": True}


# ================================================================ overview
def _day(ts: int) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _period_start(ts: int, days: int) -> int:
    """Midnight at the start of the first local calendar day, including today."""
    first = dt.datetime.fromtimestamp(ts).date() - dt.timedelta(days=days - 1)
    return int(dt.datetime.combine(first, dt.time.min).timestamp())


def _active_customers(ts: int):
    # Match User.is_active, excluding permanent owner/team access from sales figures.
    return and_(User.expires_at > ts, User.expires_at < FOREVER,
                User.is_blocked.is_(False), User.traffic_blocked.is_(False))


@router.get("/analytics")
def analytics(days: int = 30, db: Session = Depends(get_db), _=A):
    """The sales funnel of the people who came in the period, and where the
    money came from."""
    days = max(1, min(int(days), 3650))
    t = now()
    start = _period_start(t, days)
    paid = (Transaction.status == "success") & (Transaction.amount > 0)

    per_user = (db.query(Transaction.user_id, func.count(Transaction.id).label("n"),
                         func.min(Transaction.paid_at).label("first"))
                .filter(paid).group_by(Transaction.user_id).subquery())
    cohort = db.query(User).filter(User.created_at >= start)
    started = cohort.count()
    opened = cohort.filter(User.app_opened_at > 0).count()
    trial = cohort.filter(User.trial_used.is_(True)).count()
    connected = cohort.filter(User.first_import_at > 0).count()
    paid_c = cohort.join(per_user, per_user.c.user_id == User.id).count()
    renewed = cohort.join(per_user, per_user.c.user_id == User.id).filter(per_user.c.n >= 2).count()
    trial_paid = (cohort.filter(User.trial_used.is_(True))
                  .join(per_user, per_user.c.user_id == User.id).count())
    referred = cohort.filter(User.referrer_id.isnot(None)).count()
    referred_paid = (cohort.filter(User.referrer_id.isnot(None))
                     .join(per_user, per_user.c.user_id == User.id).count())

    txs = db.query(Transaction).filter(paid, Transaction.paid_at >= start, Transaction.paid_at <= t)
    by_gateway: dict[str, dict] = {}
    by_plan: dict[str, dict] = {}
    by_kind: dict[str, dict] = {}
    plans = {p.id: p.name for p in db.query(Plan).all()}
    revenue = 0.0
    payers = set()
    for tx in txs.all():
        revenue += tx.amount
        payers.add(tx.user_id)
        for store, key in ((by_gateway, tx.gateway or tx.method or "other"),
                           (by_kind, tx.kind),
                           (by_plan, plans.get(tx.plan_id, "—") if tx.kind in ("purchase", "gift") else None)):
            if key is None:
                continue
            row = store.setdefault(key, {"name": key, "amount": 0.0, "count": 0})
            row["amount"] += tx.amount
            row["count"] += 1
    new_payers = db.query(per_user).filter(per_user.c.first >= start).count()

    ever_paid = db.query(per_user.c.user_id)
    churned = (db.query(User).filter(User.id.in_(ever_paid), User.expires_at >= start,
                                     User.expires_at <= t).count())
    active_paying = db.query(User).filter(User.id.in_(ever_paid), _active_customers(t)).count()
    total_rev = float(db.query(func.coalesce(func.sum(Transaction.amount), 0)).filter(paid).scalar() or 0)
    total_payers = db.query(per_user).count()

    def rows(store):
        return sorted(({**r, "amount": round(r["amount"], 2)} for r in store.values()),
                      key=lambda r: -r["amount"])

    def pct(a, b):
        return round(100 * a / b, 1) if b else 0

    from .. import support
    return {
        "days": days,
        "funnel": [{"key": "started", "n": started}, {"key": "opened", "n": opened},
                   {"key": "trial", "n": trial}, {"key": "connected", "n": connected},
                   {"key": "paid", "n": paid_c}, {"key": "renewed", "n": renewed}],
        "conversion": {"to_paid": pct(paid_c, started), "trial_to_paid": pct(trial_paid, trial),
                       "repeat": pct(renewed, paid_c), "referred": referred,
                       "referred_paid": referred_paid},
        "revenue": round(revenue, 2), "orders": txs.count(), "payers": len(payers),
        "new_payers": new_payers, "arppu": round(revenue / len(payers), 2) if payers else 0,
        "ltv": round(total_rev / total_payers, 2) if total_payers else 0,
        "churn": {"ended": churned, "active": active_paying, "rate": pct(churned, churned + active_paying)},
        "support_waiting": support.waiting(db),
        "by_gateway": rows(by_gateway), "by_plan": rows(by_plan), "by_kind": rows(by_kind),
        "currency": env.currency, "symbol": env.currency_symbol,
    }


# ---------------------------------------------------------------------------
#  Source links: which video or blogger brings customers and money
# ---------------------------------------------------------------------------
class SourceBody(BaseModel):
    plan_id: int | None = Field(None, ge=0)
    style_id: int | None = Field(None, ge=0)
    name: str = Field(..., min_length=1, max_length=80)
    code: str = Field("", max_length=40)
    cost: float = Field(0, ge=0, le=100_000_000)


def _offer_parts(db: Session, plan_id: int | None, style_id: int | None) -> tuple[int, int]:
    if not plan_id:
        return 0, 0
    plan = db.get(Plan, plan_id)
    if not plan or not plan.enabled or plan.is_trial:
        raise HTTPException(400, "Plan is unavailable")
    if style_id and not db.get(SavedStyle, style_id):
        raise HTTPException(400, "Style is unavailable")
    return plan_id, style_id or 0


@router.get("/sources")
def sources_report(days: int = 0, db: Session = Depends(get_db), _=A):
    from .. import sources
    since = now() - max(1, min(int(days), 3650)) * 86400 if days else 0
    return {"items": sources.report(db, since), "bot": notify.username(), "prefix": sources.PREFIX,
            "plans": [{"id": p.id, "name": p.name} for p in db.query(Plan).filter_by(enabled=True, is_trial=False).order_by(Plan.sort, Plan.id)],
            "styles": [{"id": s.id, "name": s.name} for s in db.query(SavedStyle).order_by(SavedStyle.id)],
            "currency": env.currency, "symbol": env.currency_symbol}


@router.post("/sources")
def create_source(body: SourceBody, db: Session = Depends(get_db), admin=A):
    from .. import sources
    try:
        s = sources.create(db, body.name, body.code, body.cost, *_offer_parts(db, body.plan_id, body.style_id))
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.audit(db, "Source link created", admin, f"{s.code} {s.name}")
    return {"id": s.id, "code": s.code, "name": s.name, "cost": s.cost, "link": sources.link(s.code)}


@router.put("/sources/{source_id}")
def update_source(source_id: int, body: SourceBody, db: Session = Depends(get_db), admin=A):
    from ..models import Source
    s = db.get(Source, source_id)
    if not s:
        raise HTTPException(404, "not found")
    if body.plan_id is not None or body.style_id is not None:
        s.offer_plan_id, s.offer_style_id = _offer_parts(db, body.plan_id if body.plan_id is not None else s.offer_plan_id,
                                                      body.style_id if body.style_id is not None else s.offer_style_id)
    s.name, s.cost = body.name.strip()[:80], body.cost   # the code stays: links are already out
    db.commit()
    return {"ok": True}


@router.delete("/sources/{source_id}")
def delete_source(source_id: int, db: Session = Depends(get_db), admin=A):
    """The label goes; people who came through it keep their code."""
    from ..models import Source
    s = db.get(Source, source_id)
    if not s:
        raise HTTPException(404, "not found")
    db.delete(s)
    db.commit()
    core.audit(db, "Source link deleted", admin, s.code)
    return {"ok": True}


# ---------------------------------------------------------------------------
#  Support chat
# ---------------------------------------------------------------------------
class SupportReply(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    last_id: int | None = Field(None, ge=0, le=2**63 - 1)


def _support_user(db: Session, tg_id: int) -> User:
    user = db.query(User).filter(User.tg_id == tg_id).first()
    if not user:
        raise HTTPException(404, "user not found")
    return user


@router.get("/support")
def support_threads(db: Session = Depends(get_db), _=A, q: str = "", unanswered: bool = False,
                    limit: int = 100, offset: int = 0):
    from .. import support, support_ai
    size = max(1, min(limit, 100))
    offset = min(max(0, offset), 2**31 - 1)
    rows = support.threads(db, size + 1, offset=offset, search=q[:128], unanswered=unanswered)
    return {"enabled": support.enabled(db), "waiting": support.waiting(db),
            "threads": rows[:size], "has_more": len(rows) > size,
            "ai": {"configured": support_ai.configured(), "on": support_ai.enabled(db),
                   "model": env.ai_model if support_ai.configured() else "",
                   "name": core.get(db, "ai_name"), "prompt": core.get(db, "ai_prompt")}}


class AISettings(BaseModel):
    on: bool = False
    name: str = Field("", max_length=40)
    prompt: str = Field("", max_length=3000)


@router.post("/support/ai")
def support_ai_save(body: AISettings, db: Session = Depends(get_db), admin=A):
    from .. import support_ai
    if body.on and not support_ai.configured():
        raise HTTPException(400, "AI_API_KEY is not set on the server")
    core.put(db, "ai_enabled", "1" if body.on else "0")
    core.put(db, "ai_name", body.name.strip())
    core.put(db, "ai_prompt", body.prompt.strip())
    core.audit(db, "AI helper " + ("on" if body.on else "off"), admin, env.ai_model if body.on else "")
    return {"ok": True}


@router.post("/support/ai/check")
def support_ai_check(_=A):
    from .. import support_ai
    if not support_ai.configured():
        raise HTTPException(400, "AI_API_KEY is not set on the server")
    try:
        support_ai.check()
    except support_ai.AIError as e:
        raise HTTPException(502, str(e))
    return {"ok": True, "model": env.ai_model}


def _support_page(db: Session, user: User, before_id: int | None = None) -> dict:
    """Fetch one extra row to distinguish a full page from a truncated one."""
    from .. import support
    history = support.history(db, user, 201, before_id=before_id)
    return {"messages": history[-200:], "has_more": len(history) > 200}


@router.get("/support/{tg_id}")
def support_thread(tg_id: int, db: Session = Depends(get_db), _=A, last_id: int | None = None,
                   before_id: int | None = Query(None, gt=0, le=2**63 - 1)):
    from .. import support
    user = _support_user(db, tg_id)
    if before_id is None and support.unchanged(db, user, last_id):
        return {"unchanged": True}
    return {"user": {"tg_id": user.tg_id, "name": user.first_name, "username": user.username,
                     "expires_at": user.expires_at or 0, "bot_blocked": bool(user.bot_blocked)},
            **_support_page(db, user, before_id)}


@router.post("/support/{tg_id}")
def support_reply(tg_id: int, body: SupportReply, db: Session = Depends(get_db), admin: str = A):
    from .. import support
    user = _support_user(db, tg_id)
    if not body.text.strip():
        raise HTTPException(400, "empty message")
    if body.last_id is not None and not support.unchanged(db, user, body.last_id):
        raise HTTPException(409, "thread_changed")
    if not support.answer(db, user, text=body.text, source="panel", last_id=body.last_id):
        if user.bot_blocked:
            raise HTTPException(409, "not delivered: the customer blocked the bot")
        raise HTTPException(502, "delivery_failed")
    core.audit(db, "Support answer", admin, f"tg:{tg_id}")
    return {"ok": True, **_support_page(db, user)}


@router.post("/support/{tg_id}/close")
def support_close(tg_id: int, db: Session = Depends(get_db), _=A,
                  last_id: int | None = Query(None, ge=0, le=2**63 - 1)):
    from .. import support
    if not support.close(db, _support_user(db, tg_id), last_id):
        raise HTTPException(409, "thread_changed")
    return {"ok": True}


@router.get("/overview")
def overview(db: Session = Depends(get_db), _=A):
    from .. import nalog
    t = now()
    day0 = _period_start(t, 1)
    month0 = _period_start(t, 30)
    paid = (db.query(Transaction)
            .filter(Transaction.status == "success", Transaction.amount > 0))
    # Use the same calendar boundaries for the total, each point and analytics.
    # Read just two columns without materializing entire transaction objects.
    today = dt.datetime.fromtimestamp(t).date()
    days = [(today - dt.timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
    series = {day: {"day": day, "amount": 0.0, "orders": 0} for day in days}
    for at, amount in (paid.filter(Transaction.paid_at >= month0, Transaction.paid_at <= t)
                       .with_entities(Transaction.paid_at, Transaction.amount).yield_per(500)):
        point = series[_day(at)]
        point["amount"] += amount
        point["orders"] += 1
    for point in series.values():
        point["amount"] = round(point["amount"], 2)
    orders_month = sum(point["orders"] for point in series.values())
    revenue_month = sum(point["amount"] for point in series.values())
    revenue_today = series[days[-1]]["amount"]

    by_plan = (db.query(Plan.name, func.count(User.id)).select_from(User)
               .outerjoin(Plan, User.plan_id == Plan.id)
               .filter(_active_customers(t))
               .group_by(Plan.name).all())

    prev0 = _period_start(t, 60)
    in_prev = paid.filter(Transaction.paid_at >= prev0, Transaction.paid_at < month0)
    revenue_prev = in_prev.with_entities(func.coalesce(func.sum(Transaction.amount), 0)).scalar() or 0
    orders_prev = in_prev.count()
    new_month = db.query(User).filter(User.created_at >= month0).count()
    new_prev = db.query(User).filter(User.created_at >= prev0, User.created_at < month0).count()
    # Of those who took the trial, how many paid afterwards.
    payers = db.query(Transaction.user_id).filter(Transaction.status == "success", Transaction.amount > 0)
    tried = db.query(User).filter(User.trial_used.is_(True)).count()
    tried_paid = db.query(User).filter(User.trial_used.is_(True), User.id.in_(payers)).count()
    # Churn: subscriptions that ended in these 30 days and were not renewed,
    # against everyone who had one at their start.
    ended = db.query(User).filter(User.expires_at > month0, User.expires_at <= t).count()
    had = db.query(User).filter(User.expires_at > month0, User.expires_at < FOREVER).count()
    recent = (db.query(Transaction, User).join(User, User.id == Transaction.user_id)
              .filter(Transaction.status == "success", Transaction.amount > 0)
              .order_by(Transaction.paid_at.desc()).limit(6).all())
    names = {p.id: p.name for p in db.query(Plan).all()}
    return {
        "revenue_prev": round(float(revenue_prev), 2),
        "avg_prev": round(float(revenue_prev) / orders_prev, 2) if orders_prev else 0,
        "new_month": new_month, "new_prev": new_prev,
        "trial_conv": round(tried_paid / tried * 100, 1) if tried else None,
        "churn": round(ended / had * 100, 1) if had else None,
        "recent": [{"id": tx.id, "tg_id": u.tg_id,
                    "who": ("@" + u.username) if u.username else (u.first_name or str(u.tg_id)),
                    "kind": tx.kind, "plan": names.get(tx.plan_id, ""), "devices": tx.devices or 0,
                    "qty": tx.qty or 0, "gb": tx.gb or tx.bypass_gb or 0,
                    "gateway": tx.gateway or tx.method or "", "amount": round(float(tx.amount), 2),
                    "at": tx.paid_at or 0} for tx, u in recent],
        "users": db.query(User).count(),
        "active": sum(count for _, count in by_plan),
        "expiring": db.query(User).filter(_active_customers(t), User.expires_at <= t + 3 * 86400).count(),
        "new_today": db.query(User).filter(User.created_at >= day0).count(),
        "revenue_month": round(float(revenue_month), 2),
        "revenue_today": round(float(revenue_today), 2),
        "orders_month": orders_month,
        "avg_check": round(float(revenue_month) / orders_month, 2) if orders_month else 0,
        "traffic_bytes": int(db.query(func.coalesce(func.sum(User.traffic_used), 0)).scalar() or 0),
        "stuck_orders": db.query(Transaction).filter(Transaction.status == "paid").count(),
        "receipts_attention": db.query(Receipt).filter(nalog.attention_receipts()).count(),
        "payouts_waiting": db.query(Payout).filter(Payout.status == "pending").count(),
        "support_waiting": db.query(User).filter(User.support_at > User.support_answered_at).count(),
        "sync_errors": db.query(User).filter(User.sync_error != "",
                                             User.expires_at > t).count(),
        "revenue_days": list(series.values()),
        "plans": [{"name": n or "", "count": c} for n, c in by_plan],
        "servers": [_server_out(s) for s in access.servers(db, include_disabled=True)],
        "problems": env.problems() + _problems(db),
        "currency": env.currency, "symbol": env.currency_symbol,
        "setup": _setup_steps(db),
        "setup_hidden": core.get(db, "setup_hidden") == "1",
        "bot": notify.username(),
    }


_hook_cache: dict = {"at": 0.0, "info": {}}


def _webhook_info() -> dict:
    """What Telegram itself says about our webhook (asked at most once a minute)."""
    import time as _time
    if _time.time() - _hook_cache["at"] > 60:
        res = notify.call("getWebhookInfo", timeout=6)
        _hook_cache.update(at=_time.time(),
                           info=res.get("result") if isinstance(res.get("result"), dict) else {})
    return _hook_cache["info"]


def _setup_steps(db: Session) -> list[dict]:
    """
    The launch checklist: what the shop needs before it can sell
    ("required") and what makes it better ("recommended"), in order.
    Every tick comes from a fact, never from "the page was opened":
    a panel answered, a plan exists, a payment method is configured, the
    documents are written. (The bot's webhook is checked by the installer
    and "vpn-seller status"; a broken one shows as a problem on the overview.)
    """
    from .. import legal, referral
    from ..models import Campaign, Setting
    plans = db.query(Plan).filter(Plan.enabled.is_(True), Plan.is_trial.is_(False), Plan.price > 0).count()
    methods = [m["gateway"] for m in payments.methods()]
    faq = core.get_json(db, "faq_json", [])
    ref_on = referral.enabled(db)
    ref_gap = ref_on and referral.mode(db) == "money" and not referral.payout_methods(db)
    warm_touched = (db.query(Setting).filter(Setting.key.like("warm\\_%", escape="\\"),
                                             Setting.value != "").first() is not None
                    or db.query(Campaign).first() is not None
                    or core.get_int(db, "sale_percent", 0) > 0)
    tunnel = "trycloudflare.com" in env.public_url

    def step(id_: str, group: str, done: bool, note: str = "") -> dict:
        return {"id": id_, "group": group, "done": bool(done), "note": note}

    return [
        step("server", "required", any(s.last_ok_at and not s.last_error for s in access.servers(db))),
        step("plans", "required", plans, str(plans) if plans else ""),
        step("pay", "required", methods, ", ".join(methods)),
        step("docs", "required", legal.complete(db)),
        step("brand", "recommended", core.get(db, "brand_name") != core.DEFAULTS["brand_name"]),
        step("logo", "recommended", core.get(db, "logo")),
        step("trial", "recommended", billing.trial_info(db)["enabled"]),
        step("contacts", "recommended", core.get(db, "legal_owner").strip()
             and (core.get(db, "legal_contact").strip() or core.get(db, "support_url").strip())),
        step("bot_texts", "recommended", core.get(db, "bot_about_ru") or core.get(db, "bot_about_en")),
        step("faq", "recommended", isinstance(faq, list) and len(faq) > 0),
        step("referral", "recommended", ref_on and not ref_gap, "methods" if ref_gap else ""),
        step("warm", "recommended", warm_touched),
        step("domain", "recommended", env.https and not tunnel, "tunnel" if tunnel else ""),
        step("backup", "recommended", core.get(db, "backup_enabled") == "1"),
    ]


@router.get("/setup")
def setup(db: Session = Depends(get_db), _=A):
    return {"steps": _setup_steps(db), "hidden": core.get(db, "setup_hidden") == "1",
            "bot": notify.username()}


def _problems(db: Session) -> list[dict]:
    out = []
    if not access.servers(db):
        out.append({"code": "no_servers",
                    "text": "No enabled servers — nothing to sell. Add a 3x-ui server."})
    if not payments.methods():
        out.append({"code": "no_methods", "text": "No payment method is configured."})
    if env.bot_token:
        info = _webhook_info()
        want = f"{env.public_url}/api/bot/webhook"
        if info and info.get("url") != want:
            out.append({"code": "bot_hook", "text": "The bot is not connected to the shop: Telegram sends its "
                        "messages elsewhere. On the server: vpn-seller → Status."})
        elif info and info.get("last_error_message") and now() - int(info.get("last_error_date") or 0) < 3600:
            out.append({"code": "bot_hook_err", "arg": str(info["last_error_message"])[:120],
                        "text": f"Telegram cannot deliver messages to the shop: {info['last_error_message']}"})
    if env.card_gateway and env.card_gateway != "off" and not payments.card_gateway():
        out.append({"code": "card_keys",
                    "text": f"CARD_GATEWAY={env.card_gateway}, but its keys are not set.",
                    "arg": env.card_gateway})
    from .. import emergency
    if emergency.is_on(db):
        out.append({"code": "emergency", "text": "Emergency mode is on."})
    if env.crypto_gateway and env.crypto_gateway != "off" and not payments.crypto_gateway():
        out.append({"code": "crypto_keys",
                    "text": f"CRYPTO_GATEWAY={env.crypto_gateway}, but its keys are not set.",
                    "arg": env.crypto_gateway})
    delivery = core.get_json(db, "backup_delivery_json", {})
    if core.get(db, "backup_enabled") == "1" and isinstance(delivery, dict):
        try:
            if int(delivery.get("targets") or 0) > int(delivery.get("sent") or 0):
                out.append({"code": "backup_delivery", "text": "Delivery of the latest backup to every administrator is not confirmed. Check Backups in Settings."})
        except (TypeError, ValueError):
            pass
    return out


# Shared monitoring reads only cached samples. Client identities require People access.
def _period(days: int, server_id: int = 0):
    if days not in (1, 7, 30) or not 0 <= server_id < 2**31:
        raise HTTPException(400, "Invalid period or location")


@router.get("/servers/monitor")
def monitor_network(days: int = 7, server_id: int = 0, db: Session = Depends(get_db), _=A):
    _period(days, server_id)
    servers = access.servers(db, include_disabled=True)
    if server_id and all(s.id != server_id for s in servers):
        raise HTTPException(404, "Location not found")
    health = monitor.latest(db, servers)
    agg = monitor.usage(db, days)
    totals = agg["by_server"]
    return {"at": now(), "usage":monitor.usage(db, days, sid=server_id) if server_id else agg,
            "latest_agent":nodes.agent_release()[0],
            "items":[{"id":s.id, "name":s.name, "country":s.country, "enabled":bool(s.enabled),
                      "kind":s.kind, "capacity":s.capacity or access.DEFAULT_CAPACITY,
                      "online":s.online if access.load_of(s) else None, "sample_at":s.online_at,
                      "down":bool(s.incident or s.vpn_down_at or s.last_error), "checked":s.last_ok_at,
                      "maintenance":fleet.maintenance(s, now()), "bypass":bool(s.bypass),
                      "health":health.get(s.id), "bytes":totals.get(s.id,0)} for s in servers]}


@router.get("/servers/monitor/{server_id}/samples")
def network_samples(server_id: int, db: Session = Depends(get_db), _=A):
    if not 0 < server_id < 2**31 or db.get(Server, server_id) is None:
        raise HTTPException(404, "Location not found")
    return monitor.samples(db, server_id)


@router.get("/users/usage/rank")
def usage_rank(days: int = 7, server_id: int = 0, db: Session = Depends(get_db), _=A):
    _period(days, server_id)
    return {"items": monitor.ranking(db, days, server_id)}


@router.get("/users/{tg_id}/usage")
def usage_detail(tg_id: int, days: int = 7, db: Session = Depends(get_db), _=A):
    _period(days)
    u = _get_user(db, tg_id)
    data = monitor.usage(db, days, uid=u.id)
    names = {s.id:s.name for s in db.query(Server.id, Server.name)}
    data["locations"] = [{"id":sid, "name":names.get(sid,"—"), "bytes":used}
                         for sid,used in sorted(data["by_server"].items(), key=lambda p:-p[1])]
    return data


@router.get("/servers/groups")
def access_pools(db: Session = Depends(get_db), _=A):
    return {"items":operations.pools(db),
            "servers":[{"id":s.id, "name":s.name, "country":s.country} for s in access.servers(db) if not s.bypass]}


class NewPool(BaseModel, strict=True, extra="forbid"):
    name: str = Field(min_length=1, max_length=64)
    ids: list[int] = Field(min_length=1, max_length=500)


@router.post("/servers/groups")
def add_pool(body: NewPool, db: Session = Depends(get_db), admin=A):
    from sqlalchemy.exc import IntegrityError
    name = body.name.strip()
    if (not name or len(set(body.ids)) != len(body.ids) or any(not 0 < i < 2**31 for i in body.ids)
            or any(p.name.casefold() == name.casefold() for p in db.query(AccessPool.name))):
        raise HTTPException(400, "Проверьте имя и список серверов / Check name and selection")
    found = (db.query(Server).filter(Server.id.in_(body.ids), Server.enabled.is_(True),
                                    Server.bypass.isnot(True)).with_for_update().all())
    if len(found) != len(body.ids):
        raise HTTPException(409, "Список локаций изменился / Locations have changed")
    pool = AccessPool(name=name)
    try:
        db.add(pool)
        db.flush()
        db.add_all(PoolLocation(pool_id=pool.id, server_id=sid) for sid in body.ids)
        core.audit(db, "Access group created", admin, f"{pool.name} ({len(body.ids)})")
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Group already exists or server list changed")
    return {"code":pool.code, "name":pool.name}


@router.delete("/servers/groups/{code}")
def delete_pool(code: str, db: Session = Depends(get_db), admin=A):
    pool = db.query(AccessPool).filter_by(code=code).with_for_update().first()
    if not pool:
        raise HTTPException(404, "Group not found")
    if db.query(User.id).filter_by(pool_code=code).first():
        raise HTTPException(409, "Сначала перенесите клиентов / Reassign customers first")
    db.delete(pool)
    core.audit(db, "Access group deleted", admin, pool.name)
    return {"ok":True}


class BatchBody(BaseModel, strict=True, extra="forbid"):
    action: str = Field(max_length=20)
    customers: list[int] = Field(min_length=1, max_length=100)
    value: int = Field(0, ge=0, le=1000000)
    code: str = Field("", max_length=32)


def _actor(request: Request, admin: str, action: str = "") -> str:
    if action == "pool" and request.state.sections is not None and "system" not in request.state.sections:
        raise HTTPException(403, "Server management required")
    return f"staff:{request.state.staff_id}" if request.state.staff_id else f"owner:{admin}"[:128]


@router.post("/users/batches/preview")
def batch_preview(body: BatchBody, request: Request, db: Session = Depends(get_db), admin=A):
    if any(not 0 < uid < 2**63 for uid in body.customers):
        raise HTTPException(400, "Invalid customer")
    actor = _actor(request, admin, body.action)
    return operations.status(operations.review(db, actor, body.customers, body.action, body.value, body.code))


@router.get("/users/batches/recent")
def recent_batches(request: Request, db: Session = Depends(get_db), admin=A):
    recent = (db.query(AdminBatch).filter_by(actor=_actor(request,admin)).filter(AdminBatch.state != "preview")
              .order_by(AdminBatch.id.desc()).limit(12))
    return {"items":[operations.status(b, compact=True) for b in recent]}


def _batch(db: Session, request: Request, admin: str, token: str):
    row = db.query(AdminBatch).filter_by(token=token, actor=_actor(request, admin)).first()
    if row is None:
        raise HTTPException(404, "Unknown operation")
    _actor(request, admin, row.action)
    return row


@router.get("/users/batches/{token}")
def batch_status(token: str, request: Request, db: Session = Depends(get_db), admin=A):
    return operations.status(_batch(db, request, admin, token))


@router.post("/users/batches/{token}/confirm")
def confirm_batch(token: str, request: Request, tasks: BackgroundTasks, db: Session = Depends(get_db), admin=A):
    batch = _batch(db, request, admin, token)
    operations.apply(db, batch)
    data = operations.status(batch)
    db.commit()
    if data["state"] == "sync":
        tasks.add_task(operations.drain)
    return data



class ManualCustomer(BaseModel, extra="forbid"):
    tg_id: int = Field(gt=0, lt=2**52, strict=True)
    name: str = Field("", max_length=100)
    days: int = Field(ge=1, le=3650, strict=True)
    devices: int = Field(ge=0, le=1000, strict=True)
    gb: int = Field(ge=0, le=1000000, strict=True)
    code: str = Field("", max_length=32)


@router.post("/users/manual/create")
def create_manual(body: ManualCustomer, request: Request, db: Session = Depends(get_db), admin=A):
    """Create a new Telegram customer with explicit access, outside billing."""
    from sqlalchemy.exc import IntegrityError
    if request.state.sections is not None and "sales" not in request.state.sections:
        raise HTTPException(403, "Sales access required")
    actor = _actor(request, admin, "pool" if body.code else "")
    if body.tg_id in env.admin_telegram_ids or db.query(User.id).filter_by(tg_id=body.tg_id).first():
        raise HTTPException(409, "Этот ID уже используется / This ID is already in use")
    operations.validate_pool(db, body.code)
    if not any(not s.bypass for s in access.servers(db)):
        raise HTTPException(409, "Сначала включите сервер / Enable a standard location first")
    expires = now()+body.days*86400
    if expires >= FOREVER:
        raise HTTPException(400, "Уменьшите срок / Shorten the term")
    u = User(tg_id=body.tg_id, first_name=body.name.strip(), expires_at=expires,
             device_limit=body.devices, traffic_limit=body.gb*GB, pool_code=body.code,
             source="manual", sync_error="Pending panel sync")
    try:
        db.add(u)
        db.flush()
        loyalty.event(db, u, "manual", str(body.days))
        core.audit(db, "Manual customer", actor, f"tg:{u.tg_id} days:{body.days}")
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "ID already in use")
    result = access.push(db, u)
    return {"tg_id":u.tg_id, "synced":bool(result["ok"] and not result["failed"])}


# ================================================================ users
def _user_row(u: User, db: Session | None = None) -> dict:
    return {"tg_id": u.tg_id, "username": u.username, "first_name": u.first_name,
            "lang": u.lang, "expires_at": u.expires_at or 0, "active": u.is_active,
            "pool_code":u.pool_code or "", "active_at":u.last_node_activity or 0, "plan_id":u.plan_id or 0,
            "last_import":u.last_settings_at or u.first_import_at or 0,
            "blocked": bool(u.is_blocked), "traffic_blocked": bool(u.traffic_blocked),
            "plan": u.plan.name if u.plan else "", "device_limit": u.device_limit or 0,
            "traffic_used": u.traffic_used or 0, "traffic_limit": u.traffic_limit or 0,
            "bypass_used": u.bypass_used or 0, "bypass_limit": u.bypass_limit or 0,
            "created_at": u.created_at, "sync_error": u.sync_error or "",
            "bot_blocked": bool(u.bot_blocked), "grace_until": access.grace_until(db, u) if db else 0}


@router.get("/users")
def users(q: str = "", status: str = "", limit: int = 50, offset: int = 0,
          plan: int = 0, pool: str = "", activity: str = "", sort: str = "",
          db: Session = Depends(get_db), _=A):
    t = now()
    query = db.query(User)
    if q:
        term = q.strip().lstrip("@")
        conds = [contains_text(db, User.username, term), contains_text(db, User.first_name, term)]
        if term.isascii() and term.isdigit() and len(term) <= 19 and int(term) <= 2**63 - 1:
            conds.append(User.tg_id == int(term))
        query = query.filter(or_(*conds))
    if not 0 <= plan < 2**31:
        raise HTTPException(400, "Invalid plan")
    if plan:
        query = query.filter(User.plan_id == plan)
    if pool:
        query = query.filter(User.pool_code == ("" if pool == "all-access" else pool))
    if activity == "recent":
        query = query.filter(User.last_node_activity >= t-600)
    elif activity == "quota":
        query = query.filter(User.traffic_limit > 0, User.traffic_used >= User.traffic_limit * .8)
    elif activity == "waiting":
        query = query.filter(_active_customers(t), User.first_import_at == 0)
    elif activity == "limit":
        query = query.filter(User.traffic_blocked.is_(True))
    elif activity:
        raise HTTPException(400, "Invalid activity filter")
    order = {"expiry":User.expires_at.asc(), "usage":User.traffic_used.desc(),
             "activity":User.last_node_activity.desc(), "joined":User.created_at.desc(),
             "import":User.last_settings_at.desc()}
    if sort:
        if sort not in order:
            raise HTTPException(400, "Invalid sort")
        query = query.order_by(order[sort])
    if status in ("active", "expiring"):
        query = query.filter(_active_customers(t))
        if status == "expiring":
            query = query.filter(User.expires_at <= t + 3 * 86400).order_by(User.expires_at)
    elif status == "expired":
        query = query.filter(User.expires_at > 0, User.expires_at <= t)
    elif status == "never":
        query = query.filter(User.expires_at == 0)
    elif status == "blocked":
        query = query.filter(User.is_blocked.is_(True))
    elif status == "errors":
        query = query.filter(User.sync_error != "")
    elif status == "sync":
        query = query.filter(User.sync_error != "", User.expires_at > t)
    total = query.count()
    rows = query.order_by(User.id.desc()).offset(max(0, offset)).limit(max(1, min(200, limit))).all()
    return {"total": total, "items": [_user_row(u, db) for u in rows],
            "pools":[{"code":p.code,"name":p.name} for p in db.query(AccessPool).order_by(AccessPool.name)],
            "plans":[{"id":p.id,"name":p.name} for p in db.query(Plan.id, Plan.name).order_by(Plan.sort)]}


def _get_user(db: Session, tg_id: int) -> User:
    user = db.query(User).filter(User.tg_id == tg_id).first()
    if not user:
        raise HTTPException(404, "user not found")
    return user


def _customer_order_summary(db: Session, user_id: int) -> dict:
    """Full history, including delivery work older than the 30 most recent orders."""
    tx = Transaction
    rows = (db.query(tx.status, tx.currency, func.count(tx.id), func.sum(tx.amount), func.max(tx.paid_at))
            .filter(tx.user_id == user_id, or_(
                tx.status.in_(("paid", "processing")),
                and_(tx.status == "success", tx.amount > 0, tx.gateway.is_distinct_from("test"),
                     tx.method.is_distinct_from("test"), tx.receipt_hold.is_not(True))))
            .group_by(tx.status, tx.currency).order_by(tx.currency).all())
    summary = {"payments": [], "waiting": 0, "processing": 0}
    for status, currency, count, amount, completed_at in rows:
        if status == "success":
            summary["payments"].append({"currency": currency, "amount": round(amount, 2),
                                        "count": count, "completed_at": completed_at or 0})
        else:
            summary["waiting" if status == "paid" else "processing"] += count
    return summary


@router.get("/users/{tg_id}")
def user_card(tg_id: int, db: Session = Depends(get_db), _=A):
    user = _get_user(db, tg_id)
    orders = (db.query(Transaction).filter(Transaction.user_id == user.id,
                                           Transaction.status.notin_(UNPAID))
              .order_by(Transaction.id.desc()).limit(30).all())
    pool = db.query(AccessPool).filter_by(code=user.pool_code).first() if user.pool_code else None
    return {**_user_row(user, db), "account": loyalty.account(db, user), "pool_name":pool.name if pool else "",
            "bypass_servers": len(access.bypass_servers(db)),
            "sub_url": f"{env.public_url}/sub/{user.sub_token}",
            "email": access.email_for(user),
            "devices": access.devices(db, user),
            "orders": [_tx_out(t) for t in orders],
            "order_summary": _customer_order_summary(db, user.id),
            # Legacy scalar for older clients. The panel uses order_summary by currency.
            "spent": round(db.query(func.sum(Transaction.amount)).filter(
                Transaction.user_id == user.id, Transaction.status == "success").scalar() or 0, 2),
            "synced_at": user.synced_at or 0,
            "support": db.query(SupportMessage).filter(SupportMessage.user_id == user.id).count(),
            "connected_at": user.connected_at or 0, "first_import_at": user.first_import_at or 0,
            "source": user.source or "",
            "blacklisted": _bl_out(db, user)}


def _bl_out(db: Session, user: User) -> dict | None:
    from .. import blacklist
    e = blacklist.entry(db, user.tg_id)
    return {"source": e.source, "reason": e.reason, "action": blacklist.action(db)} if e else None


# Device/import history is intentionally separate from raw logs and connection credentials.
class CustomerNote(BaseModel):
    note: str = Field(max_length=2000)
    previous: str | None = Field(None, max_length=2000)


@router.put("/users/{tg_id}/note")
def customer_note(tg_id: int, body: CustomerNote, db: Session = Depends(get_db), admin=A):
    u = _get_user(db, tg_id)
    change = update(User).where(User.id == u.id)
    if body.previous is not None:
        change = change.where(func.coalesce(User.admin_note, "") == body.previous)
    if not db.execute(change.values(admin_note=body.note.strip())
                      .execution_options(synchronize_session=False)).rowcount:
        raise HTTPException(409, "Customer note changed")
    loyalty.event(db, u, "note")
    core.audit(db, "Customer note updated", admin, f"tg:{tg_id}")
    return {"ok": True}


@router.get("/users/{tg_id}/events")
def customer_events(tg_id: int, before: int = 0, db: Session = Depends(get_db), _=A):
    from sqlalchemy import String, cast, literal, select, union_all
    from ..models import Device
    user = _get_user(db, tg_id)
    events = [
        select(CustomerEvent.at.label("stamp"), CustomerEvent.kind.label("kind"),
               CustomerEvent.detail.label("detail"), CustomerEvent.id.label("key_id"))
        .where(CustomerEvent.user_id == user.id),
        select(func.coalesce(func.nullif(Transaction.paid_at, 0), Transaction.created_at), literal("order"),
               literal("#") + cast(Transaction.id, String) + " · " + cast(Transaction.amount, String)
               + " " + Transaction.currency + " · " + Transaction.status, Transaction.id)
        .where(Transaction.user_id == user.id),
        select(Device.last_import_at, literal("last"), func.coalesce(func.nullif(Device.nickname, ""), Device.model), Device.id)
        .where(Device.user_id == user.id, Device.last_import_at > 0),
    ]
    for label, stamp in (("signup", user.created_at), ("opened", user.app_opened_at), ("first", user.first_import_at)):
        if stamp:
            events.append(select(literal(stamp), literal(label), literal(""), literal(0)))
    rows = union_all(*events).subquery()
    pos = min(max(before, 0), 2**31 - 32)
    entries = db.execute(select(rows).order_by(rows.c.stamp.desc(), rows.c.kind, rows.c.key_id.desc())
                         .offset(pos).limit(31)).all()
    return {"items": [{"at": e.stamp, "kind": e.kind, "detail": e.detail} for e in entries[:30]],
            "next": pos+30 if len(entries) > 30 else 0}


class CustomerDeal(BaseModel):
    plan_id: int = Field(0, ge=0, lt=2**63)
    price: float = Field(0, ge=0, le=100000000, allow_inf_nan=False)
    currency: str = Field(max_length=8)


@router.put("/users/{tg_id}/deal")
def customer_deal(tg_id: int, body: CustomerDeal, db: Session = Depends(get_db), admin=A):
    u = _get_user(db, tg_id)
    plan = db.get(Plan, body.plan_id) if body.plan_id else None
    if (body.currency != env.currency or (body.plan_id and (not plan or not plan.enabled or plan.is_trial
            or not 0 < body.price < plan.price or round(body.price, 2) != body.price))
            or (not body.plan_id and body.price)):
        raise HTTPException(400, "Invalid plan, price or currency")
    u.private_plan_id = body.plan_id
    u.private_cents = round(body.price * 100)
    u.private_currency = body.currency
    loyalty.event(db, u, "price", f"{plan.name} · {body.price:g} {body.currency}" if plan else "—")
    core.audit(db, "Customer plan updated", admin, f"tg:{tg_id} plan:{body.plan_id}")
    return {"ok": True}


class VipStyle(BaseModel):
    enabled: bool


@router.put("/users/{tg_id}/vip-style")
def customer_vip_style(tg_id: int, body: VipStyle, db: Session = Depends(get_db), admin=A):
    user = _get_user(db, tg_id)
    user.vip_style = body.enabled
    loyalty.event(db, user, "vip_on" if body.enabled else "vip_off")
    core.audit(db, "Customer VIP style", admin, f"tg:{tg_id} enabled={body.enabled}")
    return body


class CustomerOffer(BaseModel):
    percent: int = Field(ge=1, le=50)
    days: int = Field(ge=1, le=365)


@router.post("/users/{tg_id}/offer")
def customer_offer(tg_id: int, body: CustomerOffer, db: Session = Depends(get_db), admin=A):
    from .. import marketing
    u = _get_user(db, tg_id)
    old = marketing.best_offer(db, u)
    offer = marketing.give_offer(db, u, body.percent, body.days, "manual")
    if offer is not old:
        loyalty.event(db, u, "offer", f"{offer.percent}%")
        core.audit(db, "Personal offer created", admin, f"tg:{tg_id} {offer.percent}%")
    return {"ok": True, "kept": offer is old}


class Tier(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    threshold: int = Field(ge=0, le=100000000)
    percent: int = Field(ge=0, le=50)


class Rewards(BaseModel):
    enabled: bool
    currency: str = Field(max_length=8)
    levels: list[Tier] = Field(min_length=2, max_length=8)


@router.get("/sale/loyalty")
def get_loyalty(db: Session = Depends(get_db), _=A):
    return loyalty.settings(db)


@router.put("/sale/loyalty")
def put_loyalty(body: Rewards, db: Session = Depends(get_db), admin=A):
    levels = body.levels
    names = set()
    for i, item in enumerate(levels):
        item.name = item.name.strip()
        if (not item.name or item.name.casefold() in names or body.currency != env.currency
                or (not i and (item.threshold or item.percent))
                or (i and (item.threshold <= levels[i-1].threshold or item.percent < levels[i-1].percent))):
            raise HTTPException(400, "Invalid loyalty levels")
        names.add(item.name.casefold())
    core.put(db, "loyalty_levels", body.model_dump_json())
    core.audit(db, "Loyalty levels updated", admin, f"{len(levels)} levels, active={body.enabled}")
    return body


@router.get("/servers/history")
def server_history(days: int = 1, db: Session = Depends(get_db), _=A):
    if days not in (1, 7, 30):
        raise HTTPException(400, "Use 1, 7 or 30 days")
    return fleet.history(db, days)


class BalancePolicy(BaseModel):
    enabled: bool


@router.put("/servers/balance")
def server_balance(body: BalancePolicy, db: Session = Depends(get_db), admin=A):
    core.put(db, "balance_new_imports", "1" if body.enabled else "0")
    core.audit(db, "First import balancing", admin, str(body.enabled))
    return body


class Window(BaseModel):
    start: int = Field(ge=0, le=2**31-1)
    end: int = Field(ge=0, le=2**31-1)


@router.put("/servers/{server_id}/maintenance")
def server_window(server_id: int, body: Window, db: Session = Depends(get_db), admin=A):
    if not 0 < server_id < 2**63 or not (row := db.get(Server, server_id)):
        raise HTTPException(404, "Server not found")
    if (body.start or body.end) and (not 0 < body.start < body.end or body.end <= now()):
        raise HTTPException(400, "Invalid maintenance window")
    row.maintenance_from, row.maintenance_until = body.start, body.end
    core.audit(db, "Server maintenance", admin, f"#{row.id} {body.start}–{body.end}")
    return {"ok": True}



class UserAction(BaseModel):
    action: str
    days: int = 0
    gb: int = 0
    devices: int = 0
    plan_id: int | None = None
    text: str = Field("", max_length=4000)


@router.post("/users/{tg_id}/action")
def user_action(tg_id: int, body: UserAction, db: Session = Depends(get_db), admin=A):
    user = _get_user(db, tg_id)
    a = body.action
    result: dict = {"ok": True}
    if a == "extend":
        if not body.days:
            raise HTTPException(400, "days required")
        base = max(now(), user.expires_at or 0) if body.days > 0 else (user.expires_at or now())
        user.expires_at = max(0, base + body.days * 86400)
        if body.plan_id:
            user.plan_id = body.plan_id
        if body.devices:
            user.device_limit = body.devices
        db.commit()
        result["sync"] = access.push(db, user)
    elif a == "block":
        user.is_blocked = True
        db.commit()
        result["sync"] = access.push(db, user)
    elif a == "unblock":
        user.is_blocked = False
        db.commit()
        result["sync"] = access.push(db, user)
    elif a == "devices":
        user.device_limit = max(0, body.devices)
        db.commit()
        result["sync"] = access.push(db, user)
    elif a == "traffic":
        user.traffic_limit = max(0, body.gb) * GB
        user.traffic_extra = 0            # the admin sets the whole number
        user.traffic_blocked = bool(user.traffic_limit and user.traffic_used >= user.traffic_limit)
        db.commit()
        result["sync"] = access.push(db, user)
    elif a == "reset_traffic":
        user.traffic_used = 0
        user.traffic_blocked = False
        # the panels' counters go to zero on the bypass servers too: what is left stays
        user.bypass_limit = access.bypass_left(user)
        user.bypass_used = 0
        db.commit()
        result["sync"] = access.push(db, user, reset_traffic=True)
    elif a == "bypass":
        # The admin sets how many bypass gigabytes are left from now on.
        user.bypass_limit = int(user.bypass_used or 0) + max(0, body.gb) * GB if body.gb > 0 else 0
        db.commit()
        result["sync"] = access.push(db, user)
    elif a == "sync":
        result["sync"] = access.push(db, user)
    elif a == "reissue":
        result["sync"] = access.reissue(db, user)
        if result["sync"].get("reverted"):
            raise HTTPException(503, "no server took the new key — the old link stays: "
                                + "; ".join(result["sync"].get("errors") or [])[:300])
    elif a == "clear_devices":
        db.query(Device).filter(Device.user_id == user.id).delete()
        db.commit()
    elif a == "message":
        if not body.text.strip():
            raise HTTPException(400, "empty message")
        try:
            result["delivered"] = notify.send(user.tg_id, body.text.strip())
        except notify.Blocked:
            user.bot_blocked = True
            db.commit()
            result["delivered"] = False
    else:
        raise HTTPException(400, "unknown action")
    loyalty.event(db, user, a, str(body.days or body.gb or body.devices or ""))
    core.audit(db, f"Admin: {a}", admin, f"tg:{tg_id} {body.days or ''}{body.gb or ''}".strip())
    return result


# ================================================================ plans
class PlanBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    name_en: str = Field("", max_length=64)
    days: int = Field(30, ge=1, le=3650)
    price: float = Field(0, ge=0)
    old_price: float = Field(0, ge=0)
    badge: str = Field("", max_length=24)
    devices: int = Field(3, ge=0, le=100)
    traffic_gb: int = Field(0, ge=0)
    bypass_gb: int = Field(0, ge=0, le=100000)      # whitelist-bypass GB included
    is_trial: bool = False
    enabled: bool = True
    sort: int = 0


def _plan_out(p: Plan) -> dict:
    return {c: getattr(p, c) for c in ("id", "name", "name_en", "days", "price", "old_price",
                                       "badge", "devices", "traffic_gb", "bypass_gb", "is_trial",
                                       "enabled", "sort")}


@router.get("/plans")
def plans(db: Session = Depends(get_db), _=A):
    """Paid plans. The trial has its own card: /trial."""
    return [_plan_out(p) for p in db.query(Plan).filter(Plan.is_trial.is_(False))
            .order_by(Plan.sort, Plan.id).all()]


class TrialBody(BaseModel):
    enabled: bool = True
    days: int = Field(3, ge=1, le=90)
    devices: int = Field(1, ge=0, le=100)
    traffic_gb: int = Field(0, ge=0, le=100000)


@router.get("/trial")
def get_trial(db: Session = Depends(get_db), _=A):
    info = billing.trial_info(db)
    t = now()
    info["used"] = db.query(User).filter(User.trial_used.is_(True)).count()
    info["used_week"] = (db.query(Transaction)
                         .join(Plan, Plan.id == Transaction.plan_id)
                         .filter(Plan.is_trial.is_(True), Transaction.status == "success",
                                 Transaction.created_at >= t - 7 * 86400).count())
    return info


@router.put("/trial")
def put_trial(body: TrialBody, db: Session = Depends(get_db), admin=A):
    info = billing.set_trial(db, **body.model_dump())
    core.audit(db, "Trial changed", admin,
               f"{'on' if info['enabled'] else 'off'}, {info['days']} d, {info['devices']} dev, "
               f"{info['traffic_gb'] or '∞'} GB")
    return info


@router.post("/plans")
def create_plan(body: PlanBody, db: Session = Depends(get_db), admin=A):
    # The free trial is not made here — it has its own setting (/trial).
    plan = Plan(**{**body.model_dump(), "is_trial": False})
    db.add(plan)
    db.commit()
    core.audit(db, "Plan created", admin, plan.name)
    return _plan_out(plan)


@router.put("/plans/{plan_id}")
def update_plan(plan_id: int, body: PlanBody, db: Session = Depends(get_db), admin=A):
    plan = db.get(Plan, plan_id)
    if not plan:
        raise HTTPException(404, "plan not found")
    for k, v in body.model_dump().items():
        if k != "is_trial":
            setattr(plan, k, v)
    db.commit()
    core.audit(db, "Plan updated", admin, plan.name)
    return _plan_out(plan)


@router.delete("/plans/{plan_id}")
def delete_plan(plan_id: int, db: Session = Depends(get_db), admin=A):
    plan = db.get(Plan, plan_id)
    if not plan:
        raise HTTPException(404, "plan not found")
    # Keep history intact: a plan somebody bought is hidden, not deleted.
    if db.query(Transaction).filter(Transaction.plan_id == plan_id).first():
        plan.enabled = False
        db.commit()
        core.audit(db, "Plan hidden", admin, plan.name)
        return {"ok": True, "hidden": True}
    db.query(Source).filter_by(offer_plan_id=plan_id).update({"offer_plan_id": 0, "offer_style_id": 0})
    db.delete(plan)
    db.commit()
    core.audit(db, "Plan deleted", admin, plan.name)
    return {"ok": True, "hidden": False}


# ================================================================ servers
class ServerBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    country: str = Field("", max_length=2)
    url: str = Field(..., min_length=3, max_length=255)
    username: str = Field("", max_length=128)
    password: str | None = Field(None, max_length=255)     # None = keep the stored one
    api_token: str | None = Field(None, max_length=1024)
    inbound_ids: str = Field("", max_length=1024)
    tg_inbounds: str = Field("", max_length=1024)       # the "Telegram only" inbounds / squads
    sub_url: str = Field("", max_length=255)
    verify_tls: bool = True
    enabled: bool = True
    sort: int = 0
    kind: str = "3xui"                  # 3xui | marzban | remnawave | node
    capacity: int = Field(0, ge=0, le=100000)         # people online the server is meant for, 0 = default
    incident: bool | None = None
    alternate_id: int = Field(0, ge=0)
    bypass: bool = False                # gets through whitelists; its traffic is sold by the GB


def _server_out(s: Server) -> dict:
    return {"id": s.id, "name": s.name, "country": s.country, "url": s.url,
            "maintenance_from": s.maintenance_from, "maintenance_until": s.maintenance_until,
            "incident": bool(s.incident), "alternate_id": s.alternate_id or 0,
            "username": s.username, "has_password": bool(s.password),
            "has_token": bool(s.api_token), "inbound_ids": s.inbound_ids,
            "sub_url": s.sub_url, "verify_tls": s.verify_tls, "enabled": s.enabled,
            "sort": s.sort, "api_version": s.api_version, "last_ok_at": s.last_ok_at,
            "last_error": s.last_error, "clients_count": s.clients_count, "kind": s.kind or "3xui",
            "capacity": s.capacity or 0, "capacity_default": access.DEFAULT_CAPACITY,
            "online": s.online if s.online is not None else -1, "online_at": s.online_at or 0,
            "load": access.load_of(s),
            "endpoints": s.endpoints or "", "vpn_down_at": s.vpn_down_at or 0, "vpn_ok_at": s.vpn_ok_at or 0,
            "vpn_fails": s.vpn_fails or 0, "tg_inbounds": s.tg_inbounds or "", "bypass": bool(s.bypass)}


def _apply_server(s: Server, body: ServerBody) -> None:
    if body.kind not in KINDS:
        raise PanelError("unknown panel type")
    if body.incident is not None:
        s.incident = body.incident
        s.alternate_id = body.alternate_id if body.incident and body.alternate_id != s.id else 0
    s.kind = body.kind
    s.name = body.name.strip()
    s.country = body.country.strip().upper()
    s.url, pasted_token = _url_and_token(body)
    s.username = body.username.strip()
    if body.password is not None:
        s.password = body.password
    if body.api_token is not None:
        s.api_token = body.api_token.strip()
    if pasted_token:
        s.api_token = pasted_token          # the vsnode://TOKEN@… line of a VPN Seller Node
    def clean(raw: str) -> str:
        if body.kind in TAG_KINDS:          # inbound tags / internal squad uuids
            return ",".join(t.strip() for t in raw.split(",") if t.strip())
        return ",".join(str(i) for i in [int(x) for x in raw.replace(" ", "").split(",") if x.isdigit()])
    s.inbound_ids = clean(body.inbound_ids)
    s.tg_inbounds = clean(body.tg_inbounds)
    if set(s.tg_inbounds.split(",")) & set(s.inbound_ids.split(",")) - {""}:
        # The Telegram-only client must never land on a full-VPN inbound.
        raise PanelError("the Telegram-only inbounds must be other than the customers' inbounds")
    s.sub_url = body.sub_url.strip()
    if s.kind == "node" and not body.verify_tls and "#" not in s.url:
        raise PanelError("enable TLS verification or use the pinned vsnode:// line")
    s.verify_tls = body.verify_tls
    s.enabled = body.enabled
    s.sort = body.sort
    s.capacity = body.capacity
    s.bypass = body.bypass
    s.api_version = ""          # re-detect with the new settings


def _url_and_token(body: ServerBody) -> tuple[str, str | None]:
    """The address to store and, for a VPN Seller Node, the token that came in
    the pasted vsnode://TOKEN@host:port#fingerprint line."""
    if body.kind == "node":
        return nodes.parse_connect(body.url)
    return normalize_url(body.url, body.kind), None


def _check_tg_inbounds(s: Server) -> None:
    """The "Telegram only" inbounds must exist on the panel: a wrong number
    (an example copied from the form) would quietly leave people without
    the Telegram fallback. Checked only when the panel answers."""
    want = [x for x in (s.tg_inbounds or "").split(",") if x]
    if not want:
        return
    from types import SimpleNamespace
    snap = SimpleNamespace(id=-(s.id or 1) - 2000, url=s.url, username=s.username, password=s.password,
                           api_token=s.api_token, inbound_ids=s.inbound_ids, sub_url=s.sub_url,
                           verify_tls=s.verify_tls, api_version="", kind=s.kind)
    try:
        have = {str(i.get("id")) for i in panel_for(snap, timeout=8).test().get("inbounds", [])}
    except PanelError:
        return
    finally:
        drop_session(snap.id)
    missing = [x for x in want if x not in have]
    if missing:
        raise HTTPException(400, "«Только Telegram»: в панели нет " + ", ".join(missing)
                            + " — исправьте или оставьте поле пустым. / “Telegram only”: the panel has no "
                            + ", ".join(missing) + " — fix it or leave the field empty.")


@router.get("/servers")
def list_servers(db: Session = Depends(get_db), _=A):
    return [_server_out(s) for s in access.servers(db, include_disabled=True)]


@router.post("/servers/test")
def test_server(body: ServerBody, server_id: int | None = None,
                db: Session = Depends(get_db), _=A):
    """Try the connection with the entered settings BEFORE saving them."""
    from types import SimpleNamespace
    stored = db.get(Server, server_id) if server_id else None
    try:
        url, pasted_token = _url_and_token(body)
        token = body.api_token if body.api_token is not None else (stored.api_token if stored else "")
        snap = SimpleNamespace(
            id=-(server_id or 1) - 1000, url=url, username=body.username,
            password=body.password if body.password is not None else (stored.password if stored else ""),
            api_token=pasted_token or token, name=body.name, country=body.country,
            inbound_ids=body.inbound_ids, sub_url=body.sub_url, verify_tls=body.verify_tls,
            api_version="", kind=body.kind)
        res = panel_for(snap, timeout=12).test()
        drop_session(snap.id)
    except PanelError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, **res}


def _refuse_same_panel(db: Session, s: Server) -> None:
    """One panel, one server. The panel keeps one account per customer:
    two server rows would overwrite each other's settings on it and count
    its traffic twice. Locations inside one panel (Remnawave or Marzban
    nodes, several 3x-ui inbounds) are chosen within the one server."""
    key = access.panel_key(s)
    for other in db.query(Server).filter(Server.id != (s.id or 0)).all():
        if access.panel_key(other) == key:
            raise HTTPException(409, f"Эта панель уже добавлена как «{other.name}». Выберите нужные "
                                     f"входы/сквады в нём — одна панель, один сервер. / This panel is "
                                     f"already added as “{other.name}”: pick its inbounds there.")


@router.post("/servers")
def create_server(body: ServerBody, db: Session = Depends(get_db), admin=A):
    s = Server()
    try:
        _apply_server(s, body)
    except PanelError as e:
        raise HTTPException(400, str(e))
    _refuse_same_panel(db, s)
    _check_tg_inbounds(s)
    db.add(s)
    db.commit()
    core.audit(db, "Server added", admin, f"{s.name} {s.url}")
    return _server_out(s)


@router.put("/servers/{server_id}")
def update_server(server_id: int, body: ServerBody, db: Session = Depends(get_db), admin=A):
    s = db.get(Server, server_id)
    if not s:
        raise HTTPException(404, "server not found")
    try:
        _apply_server(s, body)
    except PanelError as e:
        raise HTTPException(400, str(e))
    try:
        memberships = db.query(PoolLocation).filter_by(server_id=s.id).all()
        if memberships and s.bypass:
            raise HTTPException(409, "Локация входит в группу / Location belongs to a group")
        if not s.enabled:
            for item in memberships:
                other = (db.query(PoolLocation).join(Server).filter(
                    PoolLocation.pool_id == item.pool_id, Server.id != s.id, Server.enabled.is_(True),
                    Server.bypass.isnot(True)).first())
                if not other:
                    raise HTTPException(409, "В группе не останется локаций / Last enabled location in group")
        _refuse_same_panel(db, s)
        _check_tg_inbounds(s)
    except HTTPException:
        db.rollback()
        raise
    db.commit()
    drop_session(s.id)
    core.audit(db, "Server updated", admin, s.name)
    return _server_out(s)


@router.delete("/servers/{server_id}")
def delete_server(server_id: int, db: Session = Depends(get_db), admin=A):
    s = db.get(Server, server_id)
    if not s:
        raise HTTPException(404, "server not found")
    if db.query(PoolLocation).filter_by(server_id=s.id).first():
        raise HTTPException(409, "Локация входит в группу / Location belongs to a group")
    pending = False
    if s.kind == "node":
        if not _chain_change.acquire(blocking=False):
            raise HTTPException(409, "another route change is in progress")
        try:
            others = db.query(Server).filter(Server.kind == "node", Server.id != s.id).all()
            pending = not nodes.cleanup_chain(s, others)
            db.delete(s)
            db.commit()
        finally:
            _chain_change.release()
    else:
        db.delete(s)
        db.commit()
    drop_session(server_id)
    core.audit(db, "Server deleted", admin, s.name + (" (check exit credentials)" if pending else ""))
    return {"ok": True, "cleanup_pending": pending}


@router.post("/servers/{server_id}/check")
def check_server(server_id: int, db: Session = Depends(get_db), _=A):
    s = db.get(Server, server_id)
    if not s:
        raise HTTPException(404, "server not found")
    try:
        panel = panel_for(s, timeout=12)
        res = panel.test()
        if s.kind == "node" and res.get("node"):
            _learn_node(db, s, panel, res["node"])
        s.last_ok_at, s.last_error = now(), ""
        wanted = set(s.inbounds)
        s.clients_count = res["clients"] if "clients" in res else \
            sum(i["clients"] for i in res["inbounds"] if i["id"] in wanted)
        db.commit()
        access.refresh_load(db, [s])
        from .. import vpncheck
        vpn = None
        if s.endpoints:
            vpn = any(vpncheck.reachable(e) for e in s.endpoints.split(",") if e)
        return {"ok": True, **res, "online": s.online, "vpn": vpn}
    except PanelError as e:
        s.last_error = str(e)[:250]
        db.commit()
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------- VPN Seller Node
WS_KEYS = {"ws_mode", "ws_host", "ws_path"}
NODE_KEYS = WS_KEYS | {"sni", "target", "fp", "new_keys", "tcp_enabled", "tcp_port", "xhttp_enabled",
             "xhttp_port", "xhttp_path", "xhttp_mode", "block_torrent", "ru_direct",
             "block_private", "host"}


def _node(db: Session, server_id: int) -> Server:
    s = db.get(Server, server_id)
    if not s:
        raise HTTPException(404, "server not found")
    if s.kind != "node":
        raise HTTPException(400, "это не VPN Seller Node / not a VPN Seller Node")
    return s


def _keys_changed(server_id: int) -> None:
    """The server's keys changed: subscriptions must fetch them anew, not
    serve the cached ones for another minute and a half."""
    with access._links_lock:
        for k in [k for k in access._links_cache if k[0] == server_id]:
            access._links_cache.pop(k, None)


def _learn_node(db, s, panel, info):
    """Populate probe targets before the first customer imports a subscription."""
    from .. import vpncheck
    from ..models import ProbeResult
    # The placeholder is never provisioned. learn() extracts endpoint and SNI only.
    links = panel.entry_links(info, "00000000-0000-0000-0000-000000000000")
    if not links:
        s.endpoints, s.vpn_sni = "", ""
    if not links or vpncheck.learn(s, links):
        db.query(ProbeResult).filter_by(server_id=s.id).delete()
        s.vpn_ok_at = s.vpn_down_at = s.vpn_fails = 0


def _node_reachability(db: Session, s: Server, info: dict) -> list[dict]:
    """Current inlet only. A different port, SNI or stale probe is not evidence."""
    from .. import probe
    from ..models import ProbeResult
    from urllib.parse import urlsplit
    host = urlsplit(s.url).hostname
    if not host:
        return []
    host = f"[{host}]" if ":" in host else host
    known = dict(item.split("=", 1) for item in (s.vpn_sni or "").split(",") if "=" in item)
    selected = set(s.inbounds)
    rows = (db.query(ProbeResult).filter_by(server_id=s.id)
            .filter(ProbeResult.at > now()-probe.STALE, ProbeResult.at <= now()).all())
    result = []
    for ib in info.get("inbounds", []):
        if not ib.get("enable") or (selected and ib["id"] not in selected):
            continue
        address = ib.get("host") if ib["id"] == "vless-ws" else host
        endpoint = f"{address}:{ib['port']}"
        reports = [r for r in rows if r.endpoint == endpoint and endpoint in (s.endpoints or "").split(",")
                   and known.get(endpoint) and known[endpoint] == ib.get("sni")]
        ok = [r for r in reports if r.tcp_ok and r.tls_ok]
        result.append({"network": ib["network"], "port": ib["port"], "total": len(reports),
                       "ok": len(ok), "at": max((r.at for r in reports), default=0)})
    return result


@router.get("/servers/{server_id}/node")
def node_info(server_id: int, db: Session = Depends(get_db), _=A):
    s = _node(db, server_id)
    others = [{"id": o.id, "name": o.name, "country": o.country, "enabled": o.enabled}
              for o in db.query(Server).filter(Server.kind == "node", Server.id != s.id).all()]
    try:
        info = panel_for(s, timeout=10).info(fresh=True)
    except PanelError as e:
        return {"ok": False, "error": str(e), "others": others}
    latest = nodes.agent_release()[0]
    return {"ok": True, "info": info, "others": others, "latest": latest,
            "reachability": _node_reachability(db, s, info),
            "outdated": nodes.older(info.get("agent", ""), latest)}


@router.post("/servers/{server_id}/node/update")
def node_update(server_id: int, db: Session = Depends(get_db), admin=A):
    """The node takes the agent from this shop and restarts itself (a few
    seconds; Xray and customers are not touched)."""
    s = _node(db, server_id)
    if not env.public_url:
        raise HTTPException(400, "PUBLIC_URL is not set")
    try:
        version = panel_for(s, timeout=40).update_agent(env.public_url)
    except PanelError as e:
        raise HTTPException(400, str(e))
    core.audit(db, "Node agent updated", admin, f"{s.name} → {version}")
    return {"ok": True, "version": version}


@router.post("/servers/{server_id}/node/settings")
def node_settings(server_id: int, body: dict, db: Session = Depends(get_db), admin=A):
    s = _node(db, server_id)
    clean = {k: v for k, v in body.items() if k in NODE_KEYS}
    if not clean:
        raise HTTPException(400, "nothing to change")
    try:
        panel = panel_for(s, timeout=40)
        changes_ws = bool(clean.keys() & WS_KEYS)
        if changes_ws or (s.inbounds and clean.keys() & {"tcp_enabled", "xhttp_enabled"}):
            current = panel.info(fresh=True)
            if changes_ws and not current.get("ws"):
                raise PanelError("Сначала обновите агент узла / Update the node agent first")
            # Do not silently drop all of a server's explicitly selected transports.
            if s.inbounds and any(ib["enable"] and ib["id"] in s.inbounds for ib in current["inbounds"]):
                enabled = {ib["id"]: ib["enable"] for ib in current["inbounds"]}
                for net in ("tcp", "xhttp"):
                    if net + "_enabled" in clean:
                        enabled["vless-" + net] = clean[net + "_enabled"]
                if changes_ws:
                    enabled["vless-ws"] = clean.get("ws_mode", current["ws"]["mode"]) == "live"
                if not any(enabled.get(tag) for tag in s.inbounds):
                    raise PanelError("Проверьте выбор входов сервера / Check server inbound selection")
        info = panel.settings(clean)
    except PanelError as e:
        raise HTTPException(400, str(e))
    if clean.keys() & (WS_KEYS | {"sni", "tcp_port", "xhttp_port", "tcp_enabled", "xhttp_enabled", "new_keys"}):
        from ..models import ProbeResult
        db.query(ProbeResult).filter_by(server_id=s.id).delete()
        _learn_node(db, s, panel, info)
        s.vpn_ok_at = s.vpn_down_at = s.vpn_fails = 0
        db.commit()
    _keys_changed(s.id)
    core.audit(db, "Node settings", admin, f"{s.name}: {', '.join(sorted(clean))}")
    return {"ok": True, "info": info}


@router.post("/servers/{server_id}/node/ws-test/{action}")
def node_ws_test(server_id: int, action: str, response: Response, db: Session = Depends(get_db), admin=A):
    if action not in ("issue", "status", "revoke"):
        raise HTTPException(404, "unknown test action")
    s = _node(db, server_id)
    try:
        result = panel_for(s, timeout=20).ws_test(action)
    except PanelError as e:
        raise HTTPException(400, str(e))
    if action != "status":
        core.audit(db, f"Node WSS test {action}", admin, s.name)
    response.headers["Cache-Control"] = "no-store"
    return result


class ChainBody(BaseModel):
    # Requiring an explicit null keeps an empty or misspelled request from
    # switching a live bridge to a direct exit.
    exit_id: int | None = Field(..., gt=0, strict=True)
    backup_id: int | None = Field(None, gt=0, strict=True)


_chain_change = threading.Lock()


@router.post("/servers/{server_id}/node/chain")
def node_chain(server_id: int, body: ChainBody, db: Session = Depends(get_db), admin=A):
    """Same ID twice selects two transports on one machine."""
    if body.backup_id and not body.exit_id:
        raise HTTPException(400, "select an exit first")
    if not _chain_change.acquire(blocking=False):
        raise HTTPException(409, "another route change is in progress")
    try:
        s = _node(db, server_id)
        others = db.query(Server).filter(Server.kind == "node", Server.id != s.id).all()
        by_id = {o.id: o for o in others}
        chosen = {k for k in (body.exit_id, body.backup_id) if k is not None}
        if not chosen.issubset(by_id):
            raise HTTPException(404, "exit server not found")
        if body.exit_id is None:
            info = nodes.unlink_chain(s, others, timeout=40)
            what = "off"
        else:
            x, backup = by_id[body.exit_id], by_id.get(body.backup_id)
            info = nodes.link_chain(s, x, timeout=40, backup=backup, shop_url=env.public_url)
            if not nodes.cleanup_chain(s, [o for o in others if o.id not in chosen]):
                info["cleanup_pending"] = True
            what = f"→ {x.name}" + (f" / {backup.name}" if backup else "")
        if info.get("cleanup_pending"):
            what += " (check old exit credentials)"
        core.audit(db, "Node chain", admin, f"{s.name} {what}")
        return {"ok": True, "info": info}
    except PanelError as e:
        raise HTTPException(400, str(e))
    finally:
        _chain_change.release()


@router.post("/servers/{server_id}/node/restart")
def node_restart(server_id: int, db: Session = Depends(get_db), admin=A):
    s = _node(db, server_id)
    try:
        panel_for(s, timeout=40).restart()
    except PanelError as e:
        raise HTTPException(400, str(e))
    core.audit(db, "Node restarted", admin, s.name)
    return {"ok": True}


_server_sync: dict[int, dict] = {}


def _sync_worker(server_id: int, name: str, admin: str) -> None:
    from ..db import SessionLocal
    state = _server_sync[server_id]
    db = SessionLocal()
    try:
        users = [u.id for u in db.query(User).filter(User.expires_at > access.sync_floor(db))
                 .order_by(User.id).all()]
        state["total"] = len(users)
        for uid in users:
            user = db.get(User, uid)
            if user is not None:
                res = access.push(db, user, only=[server_id])
                state["errors"] += 1 if res["failed"] else 0
            state["done"] += 1
        core.audit(db, "Server synced", admin,
                   f"{name}: {state['done']} customers, {state['errors']} with errors")
    except Exception as e:  # noqa: BLE001
        state["error"] = str(e)[:200]
        core.log.exception("server sync failed")
    finally:
        state["running"] = False
        db.close()


@router.post("/servers/{server_id}/sync")
def sync_server(server_id: int, db: Session = Depends(get_db), admin=A):
    """Push every current customer to this server — after adding it. Runs
    in the background (thousands of customers take minutes); progress is
    read with GET."""
    import threading
    s = db.get(Server, server_id)
    if not s:
        raise HTTPException(404, "server not found")
    state = _server_sync.get(server_id)
    if state and state["running"]:
        return state
    state = {"running": True, "done": 0, "total": 0, "errors": 0, "error": ""}
    _server_sync[server_id] = state
    threading.Thread(target=_sync_worker, args=(server_id, s.name, admin), daemon=True).start()
    return state


@router.get("/servers/{server_id}/sync")
def sync_progress(server_id: int, _=A):
    return _server_sync.get(server_id) or {"running": False, "done": 0, "total": 0,
                                           "errors": 0, "error": ""}


# ================================================================ orders
def _tx_out(t: Transaction) -> dict:
    return {"id": t.id, "tg_id": t.user.tg_id if t.user else None,
            "username": t.user.username if t.user else "", "kind": t.kind,
            "plan_id": t.plan_id, "amount": t.amount, "currency": t.currency,
            "method": t.method, "gateway": t.gateway, "status": t.status,
            "external_id": t.stars_charge_id or t.external_id, "error": t.error, "created_at": t.created_at,
            "paid_at": t.paid_at, "money_at": t.money_at or 0, "tries": t.tries or 0,
            "next_try_at": t.next_try_at or 0, "receipt_hold": bool(t.receipt_hold),
            "devices": t.devices, "qty": t.qty,
            "gb": t.gb or (t.bypass_gb if t.kind == "bypass" else 0)}


# ================================================================ payment gateways
class PayEnvBody(BaseModel):
    values: dict[str, str | None] = {}


@router.get("/payments")
def payments_view(db: Session = Depends(get_db), _=A):
    from .. import paycfg
    return paycfg.view(db)


@router.post("/payments")
def payments_save(body: PayEnvBody, db: Session = Depends(get_db), admin=A):
    from .. import paycfg
    try:
        changed = paycfg.save(db, body.values)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if changed:
        # names only: the values are secrets
        core.audit(db, "Payment settings changed", admin, ", ".join(sorted(changed))[:250], level="warn")
    return paycfg.view(db)


# ================================================================ updates (the owner only)
class AutoUpdateBody(BaseModel):
    auto: bool = False
    hour: int = Field(1, ge=0, le=23)


@router.get("/updates")
def updates_view(db: Session = Depends(get_db), _=A):
    from .. import updates
    return updates.view(db)


@router.post("/updates/check")
def updates_check(db: Session = Depends(get_db), _=A):
    from .. import updates
    return updates.check(db)


@router.post("/updates/run")
def updates_run(expected: str | None = Query(None, max_length=20), db: Session = Depends(get_db), admin=A):
    from .. import updates
    try:
        return updates.request(db, admin, expected)
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/updates/auto")
def updates_auto(body: AutoUpdateBody, db: Session = Depends(get_db), admin=A):
    from .. import updates
    core.put_many(db, {"auto_update": "1" if body.auto else "0", "auto_update_hour": str(body.hour)})
    core.audit(db, "Auto update " + ("on" if body.auto else "off"), admin, f"{body.hour}:00")
    return updates.view(db)


# ================================================================ moving customers in (the owner only)
class ImportBody(BaseModel):
    names: list[str] = Field(default_factory=list, max_length=20000)
    devices: int = 3
    never_days: int = 30


def _import_server(db: Session, server_id: int) -> Server:
    s = db.get(Server, server_id)
    if not s:
        raise HTTPException(404, "server not found")
    if (s.kind or "3xui") not in ("3xui", "marzban", "remnawave"):
        # the shop's own servers only ever have the shop's customers
        raise HTTPException(400, "this server has nobody to move in")
    return s


@router.get("/import/links")
def import_links(db: Session = Depends(get_db), _=A):
    from .. import importer
    return importer.claims(db)


@router.delete("/import/links/{claim_id}")
def import_link_delete(claim_id: int, db: Session = Depends(get_db), _=A):
    from ..models import ImportClaim
    c = db.get(ImportClaim, claim_id)
    if c and not c.claimed_by:
        db.delete(c)
        db.commit()
    return {"ok": True}


@router.get("/import/{server_id}")
def import_preview(server_id: int, db: Session = Depends(get_db), _=A):
    from .. import importer
    s = _import_server(db, server_id)
    try:
        return {"server": s.name, **importer.read(db, s)}
    except PanelError as e:
        raise HTTPException(502, f"panel: {e}")


@router.post("/import/{server_id}")
def import_run(server_id: int, body: ImportBody, db: Session = Depends(get_db), admin=A):
    from .. import importer
    s = _import_server(db, server_id)
    if not body.names:
        raise HTTPException(400, "nothing chosen")
    try:
        return importer.run(db, s, [str(n)[:128] for n in body.names], body.devices, body.never_days, admin)
    except PanelError as e:
        raise HTTPException(502, f"panel: {e}")


# ================================================================ database (the owner only)
@router.get("/database")
def database_view(db: Session = Depends(get_db), _=A):
    from .. import dbswitch
    return dbswitch.view(db)


@router.post("/database/postgres")
def database_postgres(db: Session = Depends(get_db), admin=A):
    from .. import dbswitch
    try:
        return dbswitch.request(db, admin)
    except ValueError as e:
        raise HTTPException(409, str(e))


UNPAID = ("pending", "failed", "cancelled")


@router.get("/orders")
def orders(status: str = "", limit: int = 100, offset: int = 0, order_id: int | None = None,
           db: Session = Depends(get_db), _=A, paid_day: dt.date | None = None, tg_id: int | None = None):
    # By default only what was paid: a tap on a plan makes an order too, and
    # those unpaid ones are kept apart ("unpaid") so they do not look like sales.
    q = db.query(Transaction)
    if paid_day is not None:
        # Mirror the dashboard: successful non-zero purchases, server calendar time.
        # Construct both midnights separately so 23 and 25 hour days work too.
        if not 1970 <= paid_day.year <= 9998:
            raise HTTPException(422, "Invalid calendar day")
        start = dt.datetime.combine(paid_day, dt.time.min)
        end = start + dt.timedelta(days=1)
        q = q.filter(Transaction.status == "success", Transaction.amount > 0,
                     Transaction.paid_at >= int(start.timestamp()), Transaction.paid_at < int(end.timestamp()),
                     Transaction.paid_at <= now())
    if tg_id is not None:
        if not 0 < tg_id < 2**63:
            return {"total": 0, "items": []}
        q = q.join(User, User.id == Transaction.user_id).filter(User.tg_id == tg_id)
    if order_id is not None:
        if not 0 < order_id < 2**63:
            return {"total": 0, "items": []}
        # The API accepts 64-bit input. Bind it as such even on PostgreSQL
        # installations where the order primary key is still INTEGER.
        q = q.filter(Transaction.id == literal(order_id, BigInteger()))
    if status == "unpaid":
        q = q.filter(Transaction.status.in_(UNPAID))
    elif status == "all":
        pass
    elif status:
        q = q.filter(Transaction.status == status)
    else:
        q = q.filter(Transaction.status.notin_(UNPAID))
    result = {}
    if paid_day is not None:
        total, amount = q.with_entities(func.count(Transaction.id), func.sum(Transaction.amount)).one()
        result["revenue"] = round(float(amount or 0), 2)
    else:
        total = q.count()
    offset = max(0, offset)
    if offset >= total:
        return {**result, "total": total, "items": []}
    rows = q.order_by(Transaction.id.desc()).offset(offset).limit(max(1, min(300, limit))).all()
    items = [_tx_out(tx) for tx in rows]
    if paid_day is not None:
        for item, tx in zip(items, rows):
            item["shop_time"] = dt.datetime.fromtimestamp(tx.paid_at).strftime("%d.%m, %H:%M")
    return {**result, "total": total, "items": items}


@router.post("/orders/{order_id}/retry")
def retry_order(order_id: int, db: Session = Depends(get_db), admin=A):
    tx = db.get(Transaction, order_id)
    if not tx:
        raise HTTPException(404, "order not found")
    try:
        done = billing.finish(db, tx, paid_only=True)
    except billing.OrderError as e:
        raise HTTPException(409, core.t("en", e.args[0])) from e
    except access.AccessError as e:
        raise HTTPException(503, f"access not granted: {e}")
    if not done:
        if tx.status == "success":
            return {"ok": True, "already": True}
        raise HTTPException(409, "only an order waiting for delivery can be retried")
    core.audit(db, "Admin retried order delivery", admin, f"#{tx.id}")
    return {"ok": True}


@router.post("/orders/{order_id}/grant")
def grant_order(order_id: int, db: Session = Depends(get_db), admin=A):
    """Give what an order contains — e.g. money arrived but the notification
    did not. The admin takes responsibility; it is written to the log."""
    tx = db.get(Transaction, order_id)
    if not tx:
        raise HTTPException(404, "order not found")
    if tx.status == "success":
        return {"ok": True, "already": True}
    if tx.status == "processing":
        raise HTTPException(409, "the order is being processed right now")
    try:
        done = billing.finish(db, tx, confirmed=True, manual=True)
    except billing.OrderError as e:
        raise HTTPException(409, core.t("en", e.args[0])) from e
    except access.AccessError as e:
        raise HTTPException(503, f"access not granted: {e}")
    if not done:
        raise HTTPException(409, "the order was closed by someone else meanwhile")
    core.audit(db, "Admin granted an order", admin, f"#{tx.id}", level="warn")
    return {"ok": True}


# ================================================================ receipts («Мой налог»)
@router.get("/receipts")
def receipts(status: str = "", limit: int = 200, db: Session = Depends(get_db), _=A):
    from .. import nalog
    q = db.query(Receipt)
    if status:
        q = q.filter(Receipt.status == status)
    rows = q.order_by(nalog.attention_receipts().desc(), Receipt.id.desc()).limit(max(1, min(limit, 500))).all()
    counts = dict(db.query(Receipt.status, func.count(Receipt.id)).group_by(Receipt.status).all())
    return {"on": nalog.configured(), "paused": nalog.paused(db), "gateways": list(env.nalog_gateways),
            "attention": db.query(Receipt).filter(nalog.attention_receipts()).count(),
            "counts": counts, "items": [nalog.out(r) for r in rows]}


class ReceiptDecision(BaseModel):
    status: str                    # sent | skipped | pending
    uuid: str = Field("", max_length=64)


def _receipt(db: Session, rid: int):
    r = db.get(Receipt, rid)
    if not r:
        raise HTTPException(404, "receipt not found")
    return r


@router.post("/receipts/{rid}/retry")
def receipt_retry(rid: int, db: Session = Depends(get_db), admin=A):
    """Send again a receipt FNS refused for sure. Never for an uncertain
    one: that could make a second receipt — see /resolve."""
    from sqlalchemy import update as _upd
    r = _receipt(db, rid)
    done = db.execute(_upd(Receipt).where(Receipt.id == r.id, Receipt.status == "failed")
                      .values(status="pending", next_try_at=0, error="", updated_at=now())).rowcount
    db.commit()
    if not done:
        raise HTTPException(409, "only a refused receipt can be sent again")
    core.audit(db, "Receipt resent", admin, f"tx:{r.tx_id}")
    return {"ok": True}


@router.post("/receipts/{rid}/resolve")
def receipt_resolve(rid: int, body: ReceiptDecision, db: Session = Depends(get_db), admin=A):
    """The admin looked in «Мой налог»: the receipt is there (sent), it is
    not there and should be made (pending), or it is not needed (skipped)."""
    from sqlalchemy import update as _upd
    r = _receipt(db, rid)
    allowed = {"uncertain": ("sent", "pending", "skipped"), "failed": ("skipped",),
               "pending": ("skipped",)}.get(r.status, ())
    if r.status == "skipped":
        from .. import nalog
        allowed = ("pending", "skipped") if r.error in nalog.HOLD_NOTES else ("pending",)
    if body.status not in allowed:
        raise HTTPException(409, f"a {r.status} receipt cannot become {body.status}")
    values = {"status": body.status, "next_try_at": 0,
              "updated_at": now()}
    if body.status in ("sent", "pending") or r.status == "skipped":
        values["error"] = ""
    if body.status == "sent":
        values["uuid"] = body.uuid.strip()
    done = db.execute(_upd(Receipt).where(Receipt.id == r.id, Receipt.status == r.status, Receipt.error == r.error)
                      .values(**values)).rowcount
    db.commit()
    if not done:
        raise HTTPException(409, "the receipt changed meanwhile")
    core.audit(db, f"Receipt marked {body.status}", admin, f"tx:{r.tx_id} {body.uuid}".strip(), level="warn")
    return {"ok": True}


@router.post("/receipts/check")
def receipt_check(db: Session = Depends(get_db), admin=A):
    """Try to sign in to «Мой налог» with the keys from the server settings."""
    from .. import nalog
    if not nalog.configured():
        raise HTTPException(400, "NALOG_INN and NALOG_PASSWORD are not set")
    try:
        nalog.login(env.nalog_inn, env.nalog_password, force=True)
    except nalog.AuthError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)[:200])
    resumed = nalog.paused(db)
    if resumed:
        core.put(db, "nalog_paused", "")          # the password works again: the queue goes on
        core.audit(db, "Receipts resumed", admin, "")
    return {"ok": True, "resumed": resumed}


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: int, db: Session = Depends(get_db), admin=A):
    cancelled = db.execute(update(Transaction).where(Transaction.id == order_id,
                           Transaction.status.in_(("pending", "failed"))).values(status="cancelled")).rowcount
    db.commit()
    if not cancelled:
        raise HTTPException(400, "only unpaid orders can be cancelled")
    core.audit(db, "Order cancelled", admin, f"#{order_id}")
    return {"ok": True}


# ================================================================ promos
class PromoBody(BaseModel):
    code: str = Field(..., min_length=2, max_length=32)
    kind: str = "percent"
    value: float = Field(0, ge=0)
    limit: int = Field(0, ge=0)
    new_only: bool = False
    expires_at: int = 0
    enabled: bool = True


def _promo_out(p: Promo) -> dict:
    return {c: getattr(p, c) for c in ("id", "code", "kind", "value", "limit", "used",
                                       "new_only", "expires_at", "enabled")}


@router.get("/promos")
def promos(db: Session = Depends(get_db), _=A):
    return [_promo_out(p) for p in db.query(Promo).order_by(Promo.id.desc()).all()]


@router.post("/promos")
def create_promo(body: PromoBody, db: Session = Depends(get_db), admin=A):
    if body.kind not in ("percent", "amount", "days"):
        raise HTTPException(400, "kind must be percent, amount or days")
    code = body.code.strip().upper()
    if db.query(Promo).filter(Promo.code == code).first():
        raise HTTPException(400, "such a code already exists")
    p = Promo(**{**body.model_dump(), "code": code})
    db.add(p)
    db.commit()
    core.audit(db, "Promo created", admin, code)
    return _promo_out(p)


@router.put("/promos/{promo_id}")
def update_promo(promo_id: int, body: PromoBody, db: Session = Depends(get_db), admin=A):
    p = db.get(Promo, promo_id)
    if not p:
        raise HTTPException(404, "promo not found")
    if body.kind not in ("percent", "amount", "days"):
        raise HTTPException(400, "kind must be percent, amount or days")
    code = body.code.strip().upper()
    if db.query(Promo).filter(Promo.code == code, Promo.id != promo_id).first():
        raise HTTPException(400, "such a code already exists")
    for k, v in body.model_dump().items():
        setattr(p, k, v.strip().upper() if k == "code" else v)
    db.commit()
    return _promo_out(p)


@router.delete("/promos/{promo_id}")
def delete_promo(promo_id: int, db: Session = Depends(get_db), admin=A):
    p = db.get(Promo, promo_id)
    if not p:
        raise HTTPException(404, "promo not found")
    db.delete(p)
    db.commit()
    core.audit(db, "Promo deleted", admin, p.code)
    return {"ok": True}


# ================================================================ gifts
@router.get("/gifts")
def gifts(db: Session = Depends(get_db), _=A):
    rows = db.query(Gift).order_by(Gift.id.desc()).limit(200).all()
    return [{"code": g.code, "plan": g.plan.name if g.plan else "", "amount": g.amount,
             "buyer_id": g.buyer_id, "used": bool(g.used_by_id), "created_at": g.created_at,
             "used_at": g.used_at} for g in rows]


# ================================================================ reviews
@router.get("/reviews")
def reviews(status: str = "", db: Session = Depends(get_db), _=A):
    q = db.query(Review)
    if status:
        q = q.filter(Review.status == status)
    rows = q.add_columns((Review.photo != "").label("has_photo")).order_by(Review.id.desc()).limit(200)
    return [{"id": r.id, "stars": r.stars, "text": r.text, "status": r.status,
             "created_at": r.created_at, "tg_id": r.user.tg_id if r.user else None,
             "name": (r.user.username or r.user.first_name) if r.user else "",
             "has_photo": bool(has_photo), "photo_published": bool(r.photo_published)}
            for r, has_photo in rows.all()]


@router.get("/reviews/page")
def review_page(request: Request, status: Literal["", "pending", "published", "rejected"] = "pending",
                q: str = Query("", max_length=120), stars: int = Query(0, ge=0, le=5),
                photos: Literal["all", "with", "without"] = "all",
                sort: Literal["newest", "oldest"] = "newest",
                page: int = Query(1, ge=1, le=1_000_000),
                limit: int = Query(25, ge=1, le=100), db: Session = Depends(get_db), _=A):
    """Moderation queue, independent of the unrelated system/settings section."""
    from .. import reviews as reviews_mod

    counts = {k: 0 for k in ("pending", "published", "rejected")}
    for key, count in db.query(Review.status, func.count(Review.id)).group_by(Review.status).all():
        if key in counts:
            counts[key] = count
    has_photo = func.coalesce(Review.photo, "") != ""
    rows = db.query(Review.id, Review.stars, Review.text, Review.status, Review.created_at,
                    User.tg_id, User.username, User.first_name,
                    has_photo.label("has_photo"), Review.photo_published
                    ).outerjoin(User, User.id == Review.user_id)
    if status:
        rows = rows.filter(Review.status == status)
    if stars:
        rows = rows.filter(Review.stars == stars)
    if photos != "all":
        rows = rows.filter(has_photo if photos == "with" else ~has_photo)
    term = q.strip()
    if term:
        name = term[1:] if term.startswith("@") and len(term) > 1 else term
        matches = [contains_text(db, Review.text, term), contains_text(db, User.username, name),
                   contains_text(db, User.first_name, name)]
        if term.isascii() and term.isdecimal() and len(term) <= 19 and int(term) <= 2**63 - 1:
            matches.append(User.tg_id == int(term))
        rows = rows.filter(or_(*matches))
    total = int(rows.with_entities(func.count(Review.id)).scalar() or 0)
    page = min(page, max(1, (total + limit - 1) // limit))
    direction = Review.id.asc() if sort == "oldest" else Review.id.desc()
    items = [{"id": r.id, "stars": r.stars, "text": r.text, "status": r.status,
              "created_at": r.created_at, "tg_id": r.tg_id, "name": r.username or r.first_name or "",
              "has_photo": bool(r.has_photo), "photo_published": bool(r.photo_published)}
             for r in rows.order_by(direction).offset((page - 1) * limit).limit(limit).all()]
    sections = request.state.sections
    return {"items": items, "total": total, "page": page, "limit": limit, "counts": counts,
            "reward_days": reviews_mod.reward_days(db),
            "can_edit_reward": sections is None or "system" in sections}


@router.get("/reviews/{review_id}/photo")
def moderation_photo(review_id: int, db: Session = Depends(get_db), _=A):
    """Admin-only; a pending photo cannot be fetched through the public route."""
    r = db.get(Review, review_id)
    if not r or not r.photo:
        raise HTTPException(404, "photo not found")
    return Response(json.dumps({"photo": r.photo}), media_type="application/json",
                    headers={"Cache-Control": "no-store"})


@router.post("/reviews/{review_id}/{decision}")
def moderate(review_id: int, decision: str, db: Session = Depends(get_db), admin=A):
    r = db.get(Review, review_id)
    if not r:
        raise HTTPException(404, "review not found")
    if decision in ("published", "published_with_photo"):
        with_photo = decision == "published_with_photo"
        if with_photo and not r.photo:
            raise HTTPException(400, "no photo")
        from .. import reviews as reviews_mod
        days = reviews_mod.publish(db, r, with_photo=with_photo)
        return {"ok": True, "reward_days": days}
    if decision == "delete":
        db.delete(r)
    elif decision == "hide_photo":
        r.photo_published = False
    elif decision in ("rejected", "pending"):
        r.status = decision
        r.photo_published = False
    else:
        raise HTTPException(400, "unknown decision")
    db.commit()
    return {"ok": True, "reward_days": 0}


# ================================================================ broadcasts
AUDIENCES = ("all", "active", "expiring", "inactive", "never")


def audience_query(db: Session, audience: str):
    t = now()
    q = db.query(User).filter(User.bot_blocked.is_(False))
    if audience == "active":
        q = q.filter(User.expires_at > t)
    elif audience == "expiring":
        q = q.filter(User.expires_at.between(t, t + 3 * 86400))
    elif audience == "inactive":
        q = q.filter(User.expires_at > 0, User.expires_at <= t)
    elif audience == "never":
        q = q.filter(User.expires_at == 0)
    return q


@router.get("/audiences")
def audiences(db: Session = Depends(get_db), _=A):
    return {a: audience_query(db, a).count() for a in AUDIENCES}


class CastBody(BaseModel):
    scheduled_at: int = Field(0, ge=0, le=253402300799)
    text: str = Field(..., min_length=1, max_length=4000)
    audience: str = "all"
    button: bool = True


@router.post("/broadcasts/preview")
def preview_broadcast(body: CastBody, authorization: str = Header(default=""), db: Session = Depends(get_db), _=A):
    claims = auth.token_claims(authorization)
    recipient = claims.get("team") or claims.get("owner_tg")
    if not recipient or not claims.get("team") and recipient not in env.admin_telegram_ids:
        raise HTTPException(403, "Open the admin panel from Telegram")
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Empty message")
    user = db.query(User).filter_by(tg_id=recipient).first()
    try:
        sent = notify.send(recipient, text, core.t(user.lang if user and user.lang else "ru", "open_app") if body.button else "")
    except notify.Blocked:
        sent = False
    if not sent:
        raise HTTPException(502, "Could not deliver the preview in Telegram")
    return {"ok": True}


@router.post("/broadcasts")
def create_broadcast(body: CastBody, db: Session = Depends(get_db), admin=A):
    if body.audience not in AUDIENCES:
        raise HTTPException(400, "unknown audience")
    if not env.bot_token:
        raise HTTPException(400, "BOT_TOKEN is not set")
    if not body.text.strip():
        raise HTTPException(400, "Empty message")
    if body.scheduled_at and body.scheduled_at <= now():
        raise HTTPException(400, "Choose a future delivery time")
    cast = Broadcast(text=body.text.strip(), audience=body.audience,
                     scheduled_at=body.scheduled_at, status="scheduled" if body.scheduled_at else "sending",
                     button_text="1" if body.button else "",
                     total=audience_query(db, body.audience).count())
    db.add(cast)
    db.commit()
    core.audit(db, "Broadcast scheduled" if body.scheduled_at else "Broadcast started", admin,
               f"{body.audience}: {cast.total}")
    return {"id": cast.id, "total": cast.total}


@router.get("/broadcasts")
def list_broadcasts(db: Session = Depends(get_db), _=A):
    return [{"id": b.id, "text": b.text, "audience": b.audience, "sent": b.sent,
             "failed": b.failed, "total": b.total, "status": b.status,
             "created_at": b.created_at, "scheduled_at": b.scheduled_at or 0}
            for b in db.query(Broadcast).filter(Broadcast.status != "draft")
            .order_by((Broadcast.status == "scheduled").desc(), Broadcast.id.desc()).limit(50).all()]


@router.post("/broadcasts/{cast_id}/cancel")
def cancel_broadcast(cast_id: int, db: Session = Depends(get_db), admin=A):
    db.query(Broadcast).filter(Broadcast.id == cast_id, Broadcast.status.in_(("scheduled", "sending"))).update(
        {"status": "cancelled"}, synchronize_session=False)
    db.commit()
    return {"ok": True}


# ================================================================ Android APK (owner only)
class AndroidReleaseBody(BaseModel):
    version: str = Field("", max_length=32)
    url: str = Field("", max_length=1024)


@router.get("/android-release")
def android_release_status(db: Session = Depends(get_db), _=A):
    from .. import android_release
    return android_release.status(db)


@router.post("/android-release")
def android_release_save(body: AndroidReleaseBody, db: Session = Depends(get_db), admin=A):
    from .. import android_release
    try:
        return android_release.set_url(db, body.version, body.url, admin)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/android-release")
def android_release_disable(db: Session = Depends(get_db), admin=A):
    from .. import android_release
    return android_release.disable(db, admin)


# ================================================================ settings
# Kept by the server for itself: never shown, never set through the settings form.
PRIVATE_SETTINGS = ("probe_token", "dpi_uuid", "dpi_sub", "dpi_last_json", "blacklist_status_json",
                    "emergency_auto_on", "emergency_since",
                    # updates are the owner's: changed only through /updates
                    "update_info", "update_notified", "update_announced", "auto_update", "auto_update_hour",
                    "auto_update_tried", "report_sent")


@router.get("/settings")
def get_settings(db: Session = Depends(get_db), _=A):
    return {"values": {k: core.get(db, k) for k in core.DEFAULTS if k not in PRIVATE_SETTINGS},
            "env": {
                "public_url": env.public_url, "currency": env.currency,
                "default_lang": env.default_lang, "card_gateway": env.card_gateway,
                "methods": payments.methods(), "test_mode": env.payments_test_mode,
                "bot": notify.username(), "email_prefix": env.xui_email_prefix,
                "admin_ids": sorted(env.admin_telegram_ids),
                "nalog": {"on": bool(env.nalog_inn and env.nalog_password),
                          "gateways": list(env.nalog_gateways)},
                "webhooks": {
                    "yookassa": f"{env.public_url}/api/pay/yookassa",
                    "freekassa": f"{env.public_url}/api/pay/freekassa",
                    "platega": f"{env.public_url}/api/pay/platega",
                    "paypalych": f"{env.public_url}/api/pay/paypalych",
                    "cryptobot": f"{env.public_url}/api/pay/cryptobot",
                    "lava": f"{env.public_url}/api/pay/lava",
                    "wata": f"{env.public_url}/api/pay/wata",
                    "heleket": f"{env.public_url}/api/pay/heleket",
                    "tribute": f"{env.public_url}/api/pay/tribute",
                    "cloudpayments": f"{env.public_url}/api/pay/cloudpayments",
                    "mulenpay": f"{env.public_url}/api/pay/mulenpay",
                    "lavepay": f"{env.public_url}/api/pay/lavepay",
                },
                "problems": env.problems() + _problems(db)},
            "tg_servers": len(access.tg_servers(db)),
            "apps": [{"id": k, "name": a["name"], "hwid": a["hwid"]} for k, a in clients.APPS.items()]}


@router.post("/settings")
def save_settings(data: dict, db: Session = Depends(get_db), admin=A):
    from .. import referral, theme
    changed = []
    for key, value in data.items():
        if key not in core.DEFAULTS or key in ("logo", "logo_info", "art_image", "art_info") or key in PRIVATE_SETTINGS:
            continue
        value = "" if value is None else str(value)
        if key == "theme_accent" and not theme.HEX.match(value):
            raise HTTPException(400, "theme_accent: a colour like #F2B441")
        if key == "theme_surface" and value not in theme.SURFACES:
            raise HTTPException(400, "theme_surface: " + " | ".join(theme.SURFACES))
        if key == "theme_preset" and value not in theme.PRESETS and value != "custom":
            raise HTTPException(400, "theme_preset: unknown theme")
        if key == "theme_mode" and value not in theme.MODES:
            raise HTTPException(400, "theme_mode: " + " | ".join(theme.MODES))
        if key == "font" and value not in theme.FONTS and value != "custom":
            raise HTTPException(400, "font: " + " | ".join(theme.FONTS) + " | custom")
        if key == "font_custom":
            value = " ".join(value.split())
            if value and not theme.CUSTOM_FONT.match(value):
                raise HTTPException(400, "font_custom: a Google Fonts family name, like PT Sans")
        if key == "radius" and value not in theme.RADII:
            raise HTTPException(400, "radius: " + " | ".join(theme.RADII))
        for opt, allowed in (("backdrop", theme.BACKDROPS), ("icons", theme.ICONS),
                             ("motion", theme.MOTIONS), ("effect", theme.EFFECTS),
                             ("cards", theme.CARDS), ("layout", theme.LAYOUTS), ("home", theme.HOMES), ("splash", ("0", "1")),
                             ("home_locations", ("0", "1")), ("home_shortcuts", ("0", "1")),
                             ("enter", theme.ENTERS), ("navbar", theme.NAVBARS), ("top", theme.TOPS), ("art", theme.ARTS), ("buttons", theme.BUTTONS),
                             ("celebrate", theme.CELEBRATES), ("haptics", ("0", "1")),
                             ("splash_kind", theme.SPLASHES), *theme.SPLASH_OPTS.items()):
            if key == opt and value not in allowed:
                raise HTTPException(400, f"{opt}: " + " | ".join(allowed))
        if key == "connect_apps":
            try:
                value = clients.clean(value)
            except ValueError as e:
                raise HTTPException(400, str(e))
        if key == "top_color":
            value = value.strip().upper()
            if value and not theme.HEX.match(value):
                raise HTTPException(400, "top_color: a colour like #1E6BFF")
        if key == "splash_color":
            value = value.strip()
            if value not in ("style", "logo") and not theme.HEX.match(value):
                raise HTTPException(400, "splash_color: style | logo | #RRGGBB")
            value = value.upper() if value.startswith("#") else value
        if key in ("splash_text_ru", "splash_text_en"):
            value = value.strip()[:60]
        if key in ("bot_about_ru", "bot_about_en"):
            value = value.strip()[:120]           # Telegram's limit for the short description
        if key in ("bot_desc_ru", "bot_desc_en"):
            value = value.strip()[:512]           # and for the description
        if key == "channel_mode" and value not in ("off", "trial", "all"):
            raise HTTPException(400, "channel_mode: off | trial | all")
        if key == "channel_id":
            value = value.strip()
            if value and not re.fullmatch(r"@[A-Za-z0-9_]{4,64}|-100\d{5,20}", value):
                raise HTTPException(400, "channel_id: @username or -100…")
        if key == "channels_json":
            from .. import channel
            try:
                value = json.dumps(channel.clean(json.loads(value or "[]")), ensure_ascii=False)
            except ValueError as e:
                raise HTTPException(400, str(e))
        if key == "grace_days":
            value = value.strip() or "0"
            if not (value.isdigit() and 0 <= int(value) <= access.GRACE_MAX):
                raise HTTPException(400, f"grace_days: 0–{access.GRACE_MAX}")
        if key == "tg_only_hours":
            value = value.strip() or "0"
            if not (value.isdigit() and 0 <= int(value) <= access.TG_MAX_HOURS):
                raise HTTPException(400, f"tg_only_hours: 0–{access.TG_MAX_HOURS}")
        if key.startswith("emergency"):
            continue        # the emergency mode has its own route: it audits and re-syncs
        if key in ("backup_hour", "report_hour") and not (value.isdigit() and 0 <= int(value) <= 23):
            raise HTTPException(400, f"{key}: 0–23")
        if key in ("top_period",) and value not in ("all", "month", "week"):
            raise HTTPException(400, "top_period: all | month | week")
        if key in ("top_type",) and value not in ("days", "paid", "invited"):
            raise HTTPException(400, "top_type: days | paid | invited")
        if key == "pay_labels":
            try:
                parsed = json.loads(value or "{}")
            except ValueError:
                raise HTTPException(400, "pay_labels: not valid JSON")
            if not isinstance(parsed, dict):
                raise HTTPException(400, "pay_labels: an object")
            value = json.dumps({m: {k: str((parsed.get(m) or {}).get(k) or "").strip()[:40 if k.startswith("title") else 60]
                                    for k in payments.LABEL_PARTS}
                                for m in payments.LABEL_METHODS if isinstance(parsed.get(m), dict)},
                               ensure_ascii=False)
        if key == "review_reward_days":
            value = value.strip() or "0"
            if not value.isdigit() or int(value) > 365:
                raise HTTPException(400, "review_reward_days: a whole number from 0 to 365")
        if key in ("ref_percent", "ref_days", "ref_friend_days", "ref_min_payout"):
            value = value.strip() or "0"
        if key == "ref_mode" and value not in ("days", "money"):
            raise HTTPException(400, "ref_mode: days | money")
        if key == "ref_percent" and not (value.isdigit() and 0 <= int(value) <= referral.MAX_PERCENT):
            raise HTTPException(400, f"ref_percent: 0–{referral.MAX_PERCENT}")
        if key in ("ref_days", "ref_friend_days") and not (value.isdigit() and int(value) <= 365):
            raise HTTPException(400, f"{key}: 0–365")
        if key == "ref_min_payout":
            try:
                if not 0 <= float(value or 0) <= 10_000_000:
                    raise ValueError
            except ValueError:
                raise HTTPException(400, "ref_min_payout: a number, 0 or more")
        if key == "ref_payout_methods":
            try:
                raw = json.loads(value or "[]")
            except ValueError:
                raise HTTPException(400, "ref_payout_methods: not valid JSON")
            value = json.dumps(referral.clean_methods(raw), ensure_ascii=False)
        if key in ("terms_ru", "terms_en", "privacy_ru", "privacy_en"):
            value = value.replace("\r\n", "\n").strip()
            if len(value) > 20000:
                raise HTTPException(400, f"{key}: at most 20000 characters")
        if key.endswith("_json") or key in ("traffic_packs", "bypass_packs"):
            try:
                json.loads(value or "null")
            except ValueError:
                raise HTTPException(400, f"{key}: not valid JSON")
        if core.get(db, key) != value:
            core.put(db, key, value[:20000])
            changed.append(key)
    # The older single-channel fields set on their own (scripts, an old panel
    # page): the list gives way to them, so they count again (app/channel.py).
    if any(k in data for k in ("channel_id", "channel_link")) and "channels_json" not in data and core.get(db, "channels_json"):
        core.put(db, "channels_json", "")
        changed.append("channels_json")
    bot = {}
    if any(k.startswith(("bot_about_", "bot_desc_")) for k in changed):
        bot = notify.set_descriptions(db)
    if "grace_days" in changed:
        # The end on the panels moves for everyone near it: send them again.
        from .. import emergency
        emergency.resync_soon()
    if changed:
        core.audit(db, "Settings changed", admin, ", ".join(changed))
    return {"ok": True, "changed": changed, "bot": bot}


# ================================================================ shared blacklists
class BlacklistBody(BaseModel):
    urls: list[str] = Field(default_factory=list, max_length=10)
    action: str = "trial"
    publish: bool = False


@router.get("/blacklist")
def blacklist_get(db: Session = Depends(get_db), _=A):
    from .. import blacklist
    return blacklist.info(db)


@router.post("/blacklist")
def blacklist_set(body: BlacklistBody, db: Session = Depends(get_db), admin=A):
    from .. import blacklist
    if body.action not in blacklist.ACTIONS:
        raise HTTPException(400, "action: " + " | ".join(blacklist.ACTIONS))
    clean = []
    for u in body.urls:
        u = u.strip()
        if not u:
            continue
        if not re.fullmatch(r"https://[^\s]{4,250}", u):
            raise HTTPException(400, f"not an https:// address: {u[:80]}")
        clean.append(u)
    core.put(db, "blacklist_urls", "\n".join(clean))
    core.put(db, "blacklist_action", body.action)
    core.put(db, "blacklist_publish", "1" if body.publish else "0")
    core.audit(db, "Blacklists changed", admin, f"{len(clean)} lists, {body.action}")
    status = blacklist.refresh(db)
    return {**blacklist.info(db), "refreshed": status}


@router.post("/blacklist/refresh")
def blacklist_refresh(db: Session = Depends(get_db), _=A):
    from .. import blacklist
    blacklist.refresh(db)
    return blacklist.info(db)


# ================================================================ reachability from Russia
@router.get("/probe")
def probe_status(db: Session = Depends(get_db), _=A):
    from .. import dpicheck, probe
    return {**probe.status(db), "dpi": {"on": dpicheck.configured(), "last": dpicheck.last(db)},
            "script_url": f"{env.public_url}/probe/ru-probe.py", "shop": env.public_url}


@router.post("/probe/token")
def probe_token_new(db: Session = Depends(get_db), admin=A):
    """A new token: the old one (and every checker using it) stops at once."""
    from .. import probe
    return {"token": probe.new_token(db, admin)}


@router.delete("/probe/token")
def probe_token_drop(db: Session = Depends(get_db), admin=A):
    from .. import probe
    probe.drop_token(db, admin)
    return {"ok": True}


class ProbeName(BaseModel):
    name: str = Field(..., max_length=60)


@router.post("/probe/forget")
def probe_forget(body: ProbeName, db: Session = Depends(get_db), admin=A):
    from .. import probe
    n = probe.forget(db, body.name)
    core.audit(db, "Russia checker forgotten", admin, body.name)
    return {"removed": n}


class DpiBody(BaseModel):
    server_id: int


@router.get("/dpicheck/account")
def dpi_account(_=A):
    from .. import dpicheck
    try:
        return dpicheck.account()
    except dpicheck.DpiError as e:
        raise HTTPException(502, str(e))


@router.post("/dpicheck/estimate")
def dpi_estimate(body: DpiBody, db: Session = Depends(get_db), _=A):
    from .. import dpicheck
    try:
        return dpicheck.estimate(db, body.server_id)
    except dpicheck.DpiError as e:
        raise HTTPException(502, str(e))


@router.post("/dpicheck/start")
def dpi_start(body: DpiBody, db: Session = Depends(get_db), admin=A):
    from .. import dpicheck
    try:
        return dpicheck.start(db, body.server_id, admin)
    except dpicheck.DpiError as e:
        raise HTTPException(502, str(e))


@router.get("/dpicheck/{check_id}")
def dpi_result(check_id: int, db: Session = Depends(get_db), _=A):
    from .. import dpicheck
    try:
        return dpicheck.result(db, check_id)
    except dpicheck.DpiError as e:
        raise HTTPException(502, str(e))


# ================================================================ emergency and diagnostics
class EmergencyBody(BaseModel):
    on: bool | None = None
    text_ru: str | None = Field(None, max_length=300)
    text_en: str | None = Field(None, max_length=300)
    stop_sales: bool | None = None
    keep_access: bool | None = None
    auto: bool | None = None
    auto_minutes: int | None = Field(None, ge=2, le=240)


@router.get("/emergency")
def emergency_get(db: Session = Depends(get_db), _=A):
    from .. import emergency
    return emergency.state(db)


@router.post("/emergency")
def emergency_set(body: EmergencyBody, db: Session = Depends(get_db), admin=A):
    from .. import emergency
    return emergency.update(db, admin, **body.model_dump())


@router.get("/diagnostics")
def diagnostics_last(_=A):
    from .. import diagnostics
    return diagnostics.LAST or None


@router.post("/diagnostics")
def diagnostics_run(db: Session = Depends(get_db), _=A):
    from .. import diagnostics
    return diagnostics.run(db)


# ================================================================ look
class StyleParts(BaseModel):
    parts: dict[str, str]


class StyleBody(StyleParts):
    name: str = Field(min_length=1, max_length=64)


def _style_choices() -> dict:
    """Same vocabulary for saved styles, local file import and the AI prompt."""
    from .. import theme
    return {"preset": (*theme.PRESETS, "custom"), "surface": theme.SURFACES, "layout": theme.LAYOUTS,
               "font": (*theme.FONTS, "custom"), "buttons": theme.BUTTONS, "backdrop": theme.BACKDROPS,
               "navbar": theme.NAVBARS, "cards": theme.CARDS, "icons": theme.ICONS,
               "home": theme.HOMES, "radius": theme.RADII,
               "motion": theme.MOTIONS, "enter": theme.ENTERS, "effect": theme.EFFECTS, "art": theme.ARTS,
               "top": theme.TOPS, "mode": theme.MODES, "celebrate": theme.CELEBRATES,
               "splashKind": theme.SPLASHES, **theme.SPLASH_OPTS,
               **{k: ("0", "1") for k in ("homeLocations", "homeShortcuts", "haptics", "splash")}}


def _checked_style(parts: dict[str, str]) -> str:
    from .. import theme
    allowed = _style_choices()
    if (set(parts) != set(allowed) | {"accent", "topColor", "fontCustom", "splash_color"}
            or any(parts[k] not in values for k, values in allowed.items())
            or (parts["splash_color"] not in ("style", "logo") and not theme.HEX.fullmatch(parts["splash_color"]))
            or not theme.HEX.fullmatch(parts["accent"])
            or (parts["topColor"] and not theme.HEX.fullmatch(parts["topColor"]))
            or (parts["fontCustom"] and not theme.custom_font(parts["fontCustom"]))):
        raise HTTPException(400, "invalid style")
    return json.dumps(parts)


@router.post("/theme/styles")
def save_style(body: StyleBody, db: Session = Depends(get_db), _=A):
    if not body.name.strip():
        raise HTTPException(400, "invalid style name")
    row = SavedStyle(name=body.name.strip(), parts=_checked_style(body.parts))
    db.add(row)
    db.commit()
    return {"id": row.id, "name": row.name, "parts": body.parts, "source_count": 0}


@router.put("/theme/styles/{style_id}")
def replace_style(style_id: int, body: StyleParts, db: Session = Depends(get_db), _=A):
    changed = db.query(SavedStyle).filter_by(id=style_id).update({"parts": _checked_style(body.parts)})
    if not changed:
        raise HTTPException(404, "style not found")
    db.commit()
    return {"ok": True}


@router.delete("/theme/styles/{style_id}")
def delete_style(style_id: int, db: Session = Depends(get_db), _=A):
    db.query(Source).filter_by(offer_style_id=style_id).update({"offer_style_id": 0})
    db.query(SavedStyle).filter_by(id=style_id).delete()
    db.commit()
    return {"ok": True}


@router.get("/theme")
def theme_info(db: Session = Depends(get_db), _=A):
    """Colour shortcuts with their computed colours, the parts and what is chosen now."""
    from .. import theme
    presets = []
    for key, p in theme.PRESETS.items():
        th = theme.resolve(p["accent"], p["surface"])
        presets.append({"id": key, "name": p["name"], "accent": th["fill"], "surface": p["surface"],
                        "ground": th["s_ground"], "card": th["s_card"], "on": th["on_fill"]})
    usage = dict(db.query(Source.offer_style_id, func.count(Source.id))
                 .filter(Source.offer_style_id > 0).group_by(Source.offer_style_id).all())
    return {"style_choices": {k: list(v) for k, v in _style_choices().items()},
            "saved_styles": [{"id": r.id, "name": r.name, "parts": json.loads(r.parts),
                              "source_count": usage.get(r.id, 0)}
                       for r in db.query(SavedStyle).order_by(SavedStyle.id)], "presets": presets, "surfaces": {k: v["card"] for k, v in theme.SURFACES.items()},
            "current": theme.current(db), "logo": theme.logo_url(db),
            "look": theme.look(db),
            "options": {"backdrop": theme.BACKDROPS, "icons": theme.ICONS, "layout": theme.LAYOUTS, "home": theme.HOMES,
                        "motion": theme.MOTIONS, "effect": theme.EFFECTS, "enter": theme.ENTERS, "navbar": theme.NAVBARS, "top": theme.TOPS,
                        "art": theme.ARTS, "buttons": theme.BUTTONS, "celebrate": theme.CELEBRATES,
                        "cards": theme.CARDS}}


@router.post("/theme/preview")
def theme_preview(body: dict, _=A):
    """Colours an accent would really get (after the contrast checks)."""
    from .. import theme
    if "font" in body:
        # The whole look for the live preview of the mini app.
        try:
            return theme.preview(body)
        except ValueError as e:
            raise HTTPException(400, str(e))
    accent = str(body.get("accent", ""))
    surface = str(body.get("surface", "black"))
    if not theme.HEX.match(accent) or surface not in theme.SURFACES:
        raise HTTPException(400, "bad colour or surface")
    return theme.resolve(accent, surface)


# ================================================================ backups
@router.get("/backups")
def backups(db: Session = Depends(get_db), _=A):
    from .. import backup
    return {"items": backup.listing(), "last": core.get_int(db, "backup_last", 0),
            "admins": len(env.admin_telegram_ids), "enabled": core.get(db, "backup_enabled") == "1",
            "delivery": core.get_json(db, "backup_delivery_json", {})}


@router.post("/backups")
def make_backup(db: Session = Depends(get_db), admin=A):
    """Make an archive now and send it to the admins."""
    from .. import backup
    path = backup.make(db)
    sent = backup.send(db, path)
    core.audit(db, "Backup on demand", admin, f"{path.name}, sent to {sent}")
    return {"name": path.name, "size": path.stat().st_size, "sent": sent}


@router.post("/updates/backup")
def local_backup(db: Session = Depends(get_db), admin=A):
    """Create a verified local copy without contacting Telegram or changing its schedule."""
    from .. import backup
    path = backup.make(db)
    stat = path.stat()
    core.audit(db, "Local backup on demand", admin, path.name)
    return {"name": path.name, "size": stat.st_size, "at": int(stat.st_mtime)}


@router.post("/backups/{name}/verify")
def verify_backup(name: str, _=A):
    """Check a stored archive without loading it into the shop database."""
    import zipfile
    from .. import backup
    path = backup.file_of(name)
    if not path:
        raise HTTPException(404, "no such backup")
    try:
        return backup.verify_archive(path)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile) as exc:
        raise HTTPException(400, "Backup integrity or table check failed") from exc


@router.get("/backups/{name}")
def download_backup(name: str, _=A):
    from fastapi.responses import FileResponse

    from .. import backup
    path = backup.file_of(name)
    if not path:
        raise HTTPException(404, "no such backup")
    return FileResponse(path, media_type="application/zip", filename=name)


@router.post("/brand/reset")
def reset_brand(db: Session = Depends(get_db), admin=A):
    from .. import theme
    theme.reset_brand(db)
    core.audit(db, "Brand reset", admin, "")
    return {"ok": True, "brand": core.get(db, "brand_name")}


@router.get("/theme/fonts")
def theme_fonts(_=A):
    from .. import theme
    return [{"id": k, "name": v["name"], "d": v["d"], "b": v["b"], "load": v["load"], "kind": v["kind"],
             "app_only": bool(v.get("app_only"))}
            for k, v in theme.FONTS.items()]


# ================================================================ warm-up
class SaleBody(BaseModel):
    percent: int = Field(0, ge=0, le=90)
    days: int = Field(0, ge=0, le=365)             # 0 = until turned off
    title_ru: str = Field("", max_length=60)
    title_en: str = Field("", max_length=60)


@router.get("/sale")
def get_sale(db: Session = Depends(get_db), _=A):
    from .. import marketing
    s = marketing.sale(db)
    t = now()
    sold = (db.query(Transaction).filter(Transaction.status == "success", Transaction.discount > 0,
                                         Transaction.offer_id.is_(None), Transaction.paid_at >= t - 30 * 86400))
    return {**s, "max": marketing.MAX_DISCOUNT, "orders_30d": sold.count(),
            "revenue_30d": round(sum(x.amount for x in sold.all()), 2)}


@router.put("/sale")
def put_sale(body: SaleBody, db: Session = Depends(get_db), admin=A):
    from .. import marketing
    s = marketing.set_sale(db, body.percent, body.days, body.title_ru, body.title_en)
    core.audit(db, "Sale changed", admin, f"{s['percent']}% until {s['until'] or '—'}")
    return s


def _trigger_out(db: Session, key: str) -> dict:
    from .. import marketing
    from ..models import Offer, WarmSent
    tr = marketing.trigger(db, key)
    t = now()
    week = t - 7 * 86400
    return {"key": key, **tr, "default_ru": marketing.TRIGGERS[key]["ru"],
            "default_en": marketing.TRIGGERS[key]["en"],
            "limits": marketing.PARAM_LIMITS[key],
            "sent_7d": db.query(WarmSent).filter(WarmSent.trigger == key, WarmSent.created_at >= week).count(),
            "bought_7d": _paid_after_reminder(db, week) if key == "unpaid" else
            db.query(Offer).filter(Offer.source == f"trigger:{key}", Offer.used_at >= week).count()}


def _paid_after_reminder(db: Session, since: int) -> int:
    """People reminded of an unfinished payment who then paid."""
    from ..models import WarmSent
    return (db.query(func.count(func.distinct(WarmSent.user_id)))
            .filter(WarmSent.trigger == "unpaid", WarmSent.created_at >= since,
                    exists().where(and_(Transaction.user_id == WarmSent.user_id, Transaction.status == "success",
                                        Transaction.created_at >= WarmSent.created_at)))
            .scalar() or 0)


@router.get("/warm")
def warm(db: Session = Depends(get_db), _=A):
    from .. import marketing
    return {"triggers": [_trigger_out(db, k) for k in marketing.TRIGGERS],
            "segments": {s: marketing.segment_query(db, s).count() for s in marketing.SEGMENTS}}


@router.put("/warm/{key}")
def put_warm(key: str, body: dict, db: Session = Depends(get_db), admin=A):
    from .. import marketing
    if key not in marketing.TRIGGERS:
        raise HTTPException(404, "unknown notice")
    try:
        marketing.set_trigger(db, key, body)
    except (TypeError, ValueError):
        raise HTTPException(400, "bad values")
    core.audit(db, "Warm-up notice changed", admin, key)
    return _trigger_out(db, key)


@router.post("/warm/{key}/reset")
def reset_warm(key: str, db: Session = Depends(get_db), admin=A):
    from .. import marketing
    if key not in marketing.TRIGGERS:
        raise HTTPException(404, "unknown notice")
    marketing.reset_trigger(db, key)
    return _trigger_out(db, key)


def _admin_chat(admin: str) -> int | None:
    """Where to send a test: the admin's own chat when they came from
    Telegram, otherwise the first admin from ADMIN_TELEGRAM_IDS."""
    if admin.startswith("tg:") and admin[3:].isdigit():
        return int(admin[3:])
    return sorted(env.admin_telegram_ids)[0] if env.admin_telegram_ids else None


@router.post("/report/send")
def report_send(db: Session = Depends(get_db), admin=A):
    """The day's results right now, to the admin who asked (or the owners)."""
    from .. import report
    chat = _admin_chat(admin)
    n = report.send(db, [chat] if chat else None)
    if not n:
        raise HTTPException(502, "Telegram did not take the message: check BOT_TOKEN and that you started the bot")
    return {"ok": True, "sent": n}


@router.post("/warm/{key}/test")
def test_warm(key: str, db: Session = Depends(get_db), admin=A):
    from .. import marketing
    if key not in marketing.TRIGGERS:
        raise HTTPException(404, "unknown notice")
    chat = _admin_chat(admin)
    if not chat:
        raise HTTPException(400, "set ADMIN_TELEGRAM_IDS to receive tests")
    return {"ok": marketing.preview_trigger(db, key, chat), "chat": chat}


class CampaignBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    segment: str = "all"
    text_ru: str = Field(..., min_length=1, max_length=3500)
    text_en: str = Field("", max_length=3500)
    percent: int = Field(0, ge=0, le=90)
    valid_days: int = Field(3, ge=1, le=30)
    start_at: int = 0


def _campaign_out(db: Session, c) -> dict:
    from .. import marketing
    return {"id": c.id, "name": c.name, "segment": c.segment, "text_ru": c.text_ru,
            "text_en": c.text_en, "percent": c.percent, "valid_days": c.valid_days,
            "start_at": c.start_at, "status": c.status, "total": c.total, "sent": c.sent,
            "failed": c.failed, "created_at": c.created_at, **marketing.campaign_stats(db, c)}


@router.get("/campaigns")
def campaigns(db: Session = Depends(get_db), _=A):
    from ..models import Campaign
    return [_campaign_out(db, c) for c in db.query(Campaign).order_by(Campaign.id.desc()).limit(50).all()]


@router.post("/campaigns")
def create_campaign(body: CampaignBody, db: Session = Depends(get_db), admin=A):
    from .. import marketing
    from ..models import Campaign
    if body.segment not in marketing.SEGMENTS:
        raise HTTPException(400, "unknown segment")
    if not env.bot_token:
        raise HTTPException(400, "BOT_TOKEN is not set")
    c = Campaign(name=body.name.strip(), segment=body.segment, text_ru=body.text_ru.strip(),
                 text_en=body.text_en.strip(), percent=body.percent, valid_days=body.valid_days,
                 start_at=max(0, body.start_at), status="scheduled",
                 total=marketing.segment_query(db, body.segment).count())
    db.add(c)
    db.commit()
    core.audit(db, "Campaign created", admin, f"#{c.id} {c.name}: {c.segment}, {c.percent}%")
    return _campaign_out(db, c)


@router.post("/campaigns/{cid}/cancel")
def cancel_campaign(cid: int, db: Session = Depends(get_db), admin=A):
    from ..models import Campaign
    c = db.get(Campaign, cid)
    if c and c.status in ("scheduled", "sending"):
        c.status = "cancelled"
        db.commit()
        core.audit(db, "Campaign cancelled", admin, f"#{c.id}")
    return {"ok": True}


# ================================================================ referrals
@router.get("/referrals")
def referrals_admin(db: Session = Depends(get_db), _=A):
    from .. import referral
    from ..models import Payout, RefReward
    t = now()

    def total(q) -> float:
        return round(float(q.scalar() or 0), 2)
    return {
        "top": referral.top(db, full=True),
        "mode": referral.mode(db),
        "invited": db.query(User).filter(User.referrer_id.isnot(None)).count(),
        "invited_30d": db.query(User).filter(User.referrer_id.isnot(None),
                                             User.created_at >= t - 30 * 86400).count(),
        "rewards": db.query(RefReward).count(),
        "days_given": int(db.query(func.coalesce(func.sum(RefReward.days), 0)).scalar() or 0),
        "money_given": total(db.query(func.sum(RefReward.money))),
        "revenue": round(float(db.query(func.coalesce(func.sum(RefReward.amount), 0)).scalar() or 0), 2),
        "pending_captcha": db.query(User).filter(User.ref_pending > 0).count(),
        "balances": total(db.query(func.sum(User.ref_balance)).filter(User.ref_balance > 0)),
        "payouts_waiting": db.query(Payout).filter(Payout.status == "pending").count(),
        "payouts_waiting_sum": total(db.query(func.sum(Payout.amount)).filter(Payout.status == "pending")),
        "paid_out": total(db.query(func.sum(Payout.amount)).filter(Payout.status == "paid")),
        "spent_from_balance": total(db.query(func.sum(Transaction.amount))
                                    .filter(Transaction.method == "balance", Transaction.status == "success")),
        "methods": referral.payout_methods(db, only_on=False),
        "kinds": list(referral.PAYOUT_KINDS),
    }


@router.get("/payouts")
def payouts(status: str = "", limit: int = 100, db: Session = Depends(get_db), _=A):
    from .. import referral
    from ..models import Payout
    q = db.query(Payout)
    if status:
        q = q.filter(Payout.status == status)
    # Waiting requests first, then the newest.
    rows = q.order_by((Payout.status != "pending"), Payout.id.desc()).limit(max(1, min(limit, 500))).all()
    return [referral.payout_out(p, full=True) for p in rows]


class PayoutDecision(BaseModel):
    note: str = Field("", max_length=255)


@router.post("/payouts/{payout_id}/paid")
def payout_paid(payout_id: int, db: Session = Depends(get_db), admin=A):
    from .. import referral
    p = referral.decide(db, payout_id, True, admin)
    if not p:
        raise HTTPException(409, "the request is already decided")
    return referral.payout_out(p, full=True)


@router.post("/payouts/{payout_id}/reject")
def payout_reject(payout_id: int, body: PayoutDecision, db: Session = Depends(get_db), admin=A):
    from .. import referral
    p = referral.decide(db, payout_id, False, admin, body.note)
    if not p:
        raise HTTPException(409, "the request is already decided")
    return referral.payout_out(p, full=True)


# ================================================================ templates
@router.get("/templates")
def templates(_=A):
    """Starting points the owner may take: plans with suggested prices,
    the two documents, the trial. Nothing here is applied by itself."""
    from .. import legal, starter
    return {"plans": starter.plan_templates(), "currency": env.currency, "symbol": env.currency_symbol,
            "docs": legal.TEMPLATES, "trial": starter.TRIAL_HINT}


# ================================================================ channel
@router.post("/channel/check")
def channel_check_admin(db: Session = Depends(get_db), _=A):
    from .. import channel
    return channel.check_setup(db)


@router.post("/brand/logo")
async def upload_logo(request: Request, db: Session = Depends(get_db), admin=A):
    from .. import theme
    form = await request.form()
    file = form.get("file")
    if file is None or not hasattr(file, "read"):
        raise HTTPException(400, "no file")
    data = await file.read(theme.LOGO_MAX + 1)
    try:
        name = theme.save_logo(db, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.audit(db, "Logo uploaded", admin, name)
    return {"ok": True, "logo": f"/brand/{name}", "logo_info": theme.logo_info(db)}


@router.post("/brand/art")
async def upload_art(request: Request, db: Session = Depends(get_db), admin=A):
    """The owner's picture for the header and the top of the home screen."""
    from .. import theme
    form = await request.form()
    file = form.get("file")
    if file is None or not hasattr(file, "read"):
        raise HTTPException(400, "no file")
    data = await file.read(theme.ART_MAX + 1)
    try:
        name = theme.save_art(db, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    core.audit(db, "Picture uploaded", admin, name)
    return {"ok": True, "art_image": f"/brand/{name}", "art_info": theme.art_info(db)}


@router.delete("/brand/art")
def delete_art(db: Session = Depends(get_db), admin=A):
    from .. import theme
    theme.remove_art(db)
    core.audit(db, "Picture removed", admin, "")
    return {"ok": True}


@router.delete("/brand/logo")
def delete_logo(db: Session = Depends(get_db), admin=A):
    from .. import theme
    theme.remove_logo(db)
    core.audit(db, "Logo removed", admin, "")
    return {"ok": True}


@router.post("/bot/setup")
def bot_setup(db: Session = Depends(get_db), admin=A):
    """Register the webhook and the menu button again (after changing domain)."""
    res = notify.setup(db)
    core.audit(db, "Bot setup", admin, "; ".join(res))
    return {"result": res, "webhook": notify.call("getWebhookInfo").get("result", {})}


# ================================================================ log
@router.get("/logs")
def logs(limit: int = 200, level: str = "", db: Session = Depends(get_db), _=A):
    q = db.query(Log)
    if level:
        q = q.filter(Log.level == level)
    return [{"id": r.id, "level": r.level, "action": r.action, "actor": r.actor,
             "details": r.details, "at": r.created_at}
            for r in q.order_by(Log.id.desc()).limit(min(1000, limit)).all()]
