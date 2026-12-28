"""API of the mini app. Personal routes require Telegram initData."""

from __future__ import annotations

import base64
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import BigInteger, case, func, literal
from sqlalchemy.orm import Session, load_only, raiseload

from .. import access, android_release, billing, channel, clients, core, emergency, fleet, legal, loyalty, marketing, payments, referral, support, support_ai, theme
from .. import reviews as reviews_mod
from ..auth import tg_user
from ..config import settings as env
from ..db import get_db
from ..models import Device, Gift, Payout, Plan, Receipt, RefReward, Review, Server, SupportMessage, Transaction, User, now
from . import android_links

router = APIRouter(prefix="/api/app", tags=["mini app"])


# ---------------------------------------------------------------------------
def current_user(db: Session, tg: dict) -> User:
    """Find or register the Telegram user behind the request."""
    user = db.query(User).filter(User.tg_id == tg["id"]).first()
    if user is None:
        from .. import sources
        user = User(tg_id=tg["id"], username=(tg.get("username") or "")[:64],
                    first_name=(tg.get("first_name") or "")[:128],
                    lang=core.lang_of(tg.get("language_code")),
                    source=sources.code_from_start(str(tg.get("_start") or "")))
        db.add(user)
        try:
            db.commit()
        except Exception:  # noqa: BLE001 — a parallel request created it first
            db.rollback()
            user = db.query(User).filter(User.tg_id == tg["id"]).first()
        else:
            core.audit(db, "New user", f"tg:{user.tg_id}",
                       f"@{user.username}" if user.username else user.first_name)
            start = str(tg.get("_start") or "")
            if start.startswith("r"):
                _join_referral(db, user, start)
    changed = False
    for field, value in (("username", (tg.get("username") or "")[:64]),
                         ("first_name", (tg.get("first_name") or "")[:128])):
        if value and getattr(user, field) != value:
            setattr(user, field, value)
            changed = True
    if user.bot_blocked:
        user.bot_blocked = False          # they are here, so the bot can write again
        changed = True
    if changed:
        db.commit()
    return user


def _join_referral(db: Session, user: User, code: str) -> None:
    """A newcomer through somebody's link. With the captcha on, the bot asks
    it first; the referral counts once it is solved."""
    if referral.attach(db, user, code) == "captcha":
        send_captcha(db, user)


def send_captcha(db: Session, user: User) -> None:
    """A fresh captcha (new numbers, new answer) to the person in the bot."""
    from .. import notify
    text, options = referral.captcha(db, user)
    notify.call("sendMessage", {"chat_id": user.tg_id, "text": text, "reply_markup": {
        "inline_keyboard": [[{"text": o, "callback_data": f"cap:{o}"} for o in options]]}})


def fail(user: User | None, key: str, code: int = 400, **kw):
    raise HTTPException(code, core.t((user.lang if user else None) or env.default_lang, key, **kw))


def order_error(user: User | None, e: Exception, code: int = 400):
    """An OrderError as a message: args are (key) or (key, {values})."""
    kw = e.args[1] if len(e.args) > 1 and isinstance(e.args[1], dict) else {}
    fail(user, e.args[0], code, **kw)


def plan_out(p: Plan) -> dict:
    return {"id": p.id, "name": p.name, "name_en": p.name_en or p.name, "days": p.days,
            "price": p.price, "old_price": p.old_price or 0, "badge": p.badge or "",
            "devices": p.devices or 0, "traffic_gb": p.traffic_gb or 0,
            "bypass_gb": p.bypass_gb or 0, "is_trial": bool(p.is_trial)}


# ---------------------------------------------------------------------------
#  Public: what the shop sells. Shown before sign-in too.
# ---------------------------------------------------------------------------
def location_cards(db: Session, servers: list[Server]) -> list[dict]:
    """Customer-facing fields only. An alternative must also be in this list."""
    stamp = now()
    show_load = core.get(db, "servers_load") == "1"
    alternatives = {s.id: s.name for s in servers
                    if not s.incident and not s.vpn_down_at and not fleet.maintenance(s, stamp)}
    return [{
        "id": s.id, "name": s.name, "country": (s.country or "").upper(), "bypass": bool(s.bypass),
        "maintenance_from": s.maintenance_from or 0, "maintenance_until": s.maintenance_until or 0,
        "down": bool(s.vpn_down_at), "incident": bool(s.incident),
        "alternate": alternatives.get(s.alternate_id, "") if s.incident else "",
        "alternate_id": s.alternate_id if s.incident and s.alternate_id in alternatives else None,
        # Only a recent successful VPN check is evidence of availability.
        "vpn_verified_until": (s.vpn_ok_at + fleet.VPN_FRESH if s.endpoints and s.vpn_ok_at
                               and 0 <= stamp - s.vpn_ok_at < fleet.VPN_FRESH and not s.vpn_fails
                               and not s.incident and not s.vpn_down_at else 0),
        "load_until": (s.online_at + access.LOAD_FRESH if show_load and s.online_at else 0),
        "load": access.load_of(s) if show_load else None,
    } for s in servers]


@router.get("/config")
def config(db: Session = Depends(get_db), source: str = ""):
    from .. import sources
    plans = (db.query(Plan).filter(Plan.enabled.is_(True))
             .order_by(Plan.is_trial, Plan.sort, Plan.id).all())
    faq = core.get_json(db, "faq_json", [])
    return {
        "source_offer": sources.offer(db, source) if source else None,
        "brand": theme.app_name(db),
        "furai_android": android_links.enabled(),
        "android_release": android_release.public(db),
        "server_time": now(),
        "currency": env.currency,
        "symbol": env.currency_symbol,
        "whole_prices": env.whole_prices,
        "default_lang": env.default_lang,
        "methods": payments.methods(),
        "pay_labels": payments.labels(db),
        "plans": [plan_out(p) for p in plans],
        "servers": location_cards(db, access.servers(db)),
        "traffic_packs": billing.traffic_packs(db),
        # The whitelist-bypass servers: their gigabytes are sold apart.
        "bypass": bool(access.bypass_servers(db)),
        "bypass_packs": billing.bypass_packs(db),
        "device_price": billing.device_price(db),           # a month; × months of the term
        "max_devices": core.get_int(db, "max_devices", 10),
        "stars_rate": core.stars_rate(db),
        "support": core.get(db, "support_url"),
        "about": {"ru": core.get(db, "about_ru"), "en": core.get(db, "about_en")},
        "faq": faq if isinstance(faq, list) else [],
        "gifts": core.get(db, "gifts_enabled") == "1",
        "reviews": core.get(db, "reviews_enabled") == "1",
        "admin_link": core.get(db, "admin_link"),
        "test_mode": env.payments_test_mode,
        "logo": theme.logo_url(db),
        "tagline": {"ru": core.get(db, "tagline_ru"), "en": core.get(db, "tagline_en")},
        "sale": marketing.sale(db),
        "referral": {"enabled": referral.enabled(db), "mode": referral.mode(db),
                     "days": core.get_int(db, "ref_days", 0),
                     "percent": referral.percent(db),
                     "friend_days": core.get_int(db, "ref_friend_days", 0),
                     "every": core.get(db, "ref_every") == "1",
                     "top": core.get(db, "top_enabled") == "1"},
        "balance_pay": core.get(db, "ref_balance_pay") == "1",
        "docs": legal.exists(db),
        "channel": {k: v for k, v in channel.info(db).items() if k != "id"},
        "links": theme.links(db),
        "support_chat": support.enabled(db),
        "support_ai": support.enabled(db) and support_ai.enabled(db),
        "emergency": emergency.public(db),
        "apps": clients.offered(core.get(db, "connect_apps"), core.get(db, "require_hwid") == "1"),
    }


# ---------------------------------------------------------------------------
#  The person
# ---------------------------------------------------------------------------
def _order_out(tx: Transaction, receipt_id: str | None = None) -> dict:
    """Customer-visible history without payment or subscription credentials."""
    from .. import nalog
    return {"id": tx.id, "kind": tx.kind, "status": tx.status,
            "stars": (tx.stars or 0) if tx.gateway == "stars" else 0,
            "receipt_url": nalog.receipt_url(env.nalog_inn, receipt_id) if env.nalog_inn and receipt_id else None,
            "amount": tx.amount, "currency": tx.currency, "method": tx.method,
            "created_at": tx.created_at, "delivered_at": tx.paid_at or 0,
            "days": tx.days, "bonus_days": tx.bonus_days or 0,
            "devices": tx.devices, "traffic_gb": tx.traffic_gb,
            "bypass_gb": tx.bypass_gb, "qty": tx.qty, "gb": tx.gb}


@router.get("/me")
def me(tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    return profile_out(db, user, tg)


def profile_out(db: Session, user: User, tg: dict | None = None, *, vpn_only: bool = False) -> dict:
    """Same customer state for Telegram and authenticated native sessions.

    The caller supplies an already authenticated User, never client identity.
    VPN sync uses only the access, plan and device fields. Skip expensive shop
    data before constructing it, including the permanent subscription URL.
    """
    tg = tg or {}
    from .. import vip
    try:
        is_vip = vip.ensure(db, user)
    except Exception:  # noqa: BLE001 — the owner's extras must never break the app
        db.rollback()
        core.log.exception("vip: could not set the owner's access")
        is_vip = vip.is_vip(user)
    plan = user.plan
    preparing = billing.preparing_purchase(db, user)
    if not user.app_opened_at:
        user.app_opened_at = now()              # the funnel: the app was opened
        db.commit()
    shared = {
        "tg_id": user.tg_id,
        "username": user.username,
        "first_name": user.first_name,
        "lang": user.lang or core.lang_of(tg.get("language_code")),
        "active": user.is_active,
        "has_subscription": user.has_subscription,
        "subscription_preparing": preparing is not None,
        "blocked": bool(user.is_blocked),
        "traffic_blocked": bool(user.traffic_blocked),
        "expires_at": user.expires_at or 0,
        # The paid time is over but the VPN still works (the days after the
        # end, or an emergency hold): until when. 0 otherwise.
        "grace_until": access.grace_until(db, user),
        # After that: only Telegram works until then (0 — not now or not set up).
        "tg_only_until": access.tg_until(db, user) if access.tg_servers(db) else 0,
        "plan": plan_out(plan) if plan else None,
        "device_limit": user.device_limit or 0,
        "devices": access.devices(db, user),
        "traffic_used": user.traffic_used or 0,
        "traffic_limit": user.traffic_limit or 0,
        "bypass_used": user.bypass_used or 0,
        "bypass_limit": user.bypass_limit or 0,
        "loyalty": loyalty.status(db, user), "personal_plan": loyalty.personal_plan(db, user),
        "vip": is_vip,
    }
    if vpn_only:
        return shared

    history = (db.query(Transaction)
               .filter(Transaction.user_id == user.id, Transaction.status == "success")
               .order_by(Transaction.id.desc()).limit(20).all())
    totals = (db.query(Transaction.currency, func.count(Transaction.id), func.sum(case(
        (Transaction.status == "success", Transaction.amount), else_=0))).filter(
        Transaction.user_id == user.id, Transaction.status.in_(("success", "paid", "processing")))
        .group_by(Transaction.currency).order_by(Transaction.currency).all())
    latest_purchase = (db.query(func.max(Transaction.id)).filter_by(user_id=user.id, kind="purchase", status="success").scalar() or 0)
    pending = (db.query(Transaction).filter(Transaction.user_id == user.id, Transaction.kind == "purchase",
               Transaction.id > latest_purchase, Transaction.status == "pending", Transaction.checkout_url != "").order_by(Transaction.id.desc()).first())
    if pending and billing.stale_reason(db, pending):
        pending = None
    from .. import team
    is_admin = user.tg_id in env.admin_telegram_ids or team.member(db, user.tg_id) is not None
    link_rule = core.get(db, "admin_link")
    return {
        **shared,
        "first_import_at": user.first_import_at or 0,
        "last_settings_at": user.last_settings_at or 0,
        "connected_before": bool(user.connected_at),
        "pending_checkout": {"id": pending.id, "plan_id": pending.plan_id, "devices": pending.devices,
                             "amount": pending.amount, "currency": pending.currency,
                             "days": (pending.days or 0) + (pending.bonus_days or 0),
                             "traffic_gb": pending.traffic_gb or 0, "bypass_gb": pending.bypass_gb or 0,
                             "method": pending.method, "promo": pending.checkout_promo or ""} if pending else None,
        "preparing_order": _order_out(preparing) if preparing else None,
        "gift_preparing": bool(preparing and preparing.method == "gift"),
        "removed_devices": access.removed_devices(db, user),
        "sub_url": f"{env.public_url}/sub/{user.sub_token}" if user.expires_at else "",
        "trial_available": billing.trial_available(db, user),
        "history": [{"id": t.id, "kind": t.kind, "amount": t.amount, "currency": t.currency,
                     "method": t.method, "at": t.paid_at or t.created_at} for t in history],
        "history_total": sum(count for _, count, _ in totals),
        "spent": round(sum(float(amount or 0) for _, _, amount in totals), 2),
        "spent_by_currency": [{"currency": currency or env.currency, "amount": round(amount, 2)}
                              for currency, _, amount in totals if amount],
        "show_admin": link_rule == "all" or (link_rule == "admins" and is_admin),
        "is_admin": is_admin,
        "offer": _offer_out(db, user),
        "location_ids": ([s.id for s in access.locations(db, user, access.servers(db))]
                         if user.pool_code else None),
        "preferred_server": user.preferred_server_id if core.get(db, "balance_new_imports") == "1" else 0,
        "review_bonus": _review_bonus(db, user),
        "gate": channel.gate(db, user, "all"),
        "trial_gate": channel.gate(db, user, "trial") if billing.trial_available(db, user) else None,
        "start": tg.get("_start", ""),
        "ref_balance": max(0.0, round(float(user.ref_balance or 0), 2)),
        "vip_style": bool(user.vip_style),
    }


def _offer_out(db: Session, user: User) -> dict | None:
    o = marketing.best_offer(db, user)
    return {"percent": o.percent, "until": o.expires_at} if o else None


class SupportBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    request_id: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{8,64}$")


def _support_window(db: Session, user: User, before_id: int | None = None) -> dict:
    messages = support.history(db, user, 51, before_id=before_id, include_request_ids=True)
    result = {"messages": messages[-50:]}
    if before_id is not None or len(messages) > 50:
        result["has_more"] = len(messages) > 50
    return result


@router.get("/support")
def support_history(tg: dict = Depends(tg_user), db: Session = Depends(get_db), last_id: int | None = None,
                    before_id: int | None = Query(None, gt=0, le=2**63 - 1)):
    user = current_user(db, tg)
    if not support.enabled(db):
        return {"enabled": False, "messages": []}
    if before_id is None and support.unchanged(db, user, last_id):
        return {"enabled": True, "unchanged": True}
    return {"enabled": True, **_support_window(db, user, before_id)}


@router.post("/support")
def support_write(body: SupportBody, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    """A question from the app; the answer comes to the bot chat (and shows here)."""
    user = current_user(db, tg)
    if not support.enabled(db):
        fail(user, "support_off", 404)
    if not body.text.strip():
        fail(user, "support_empty")
    try:
        entry = support.incoming(db, user, text=body.text, source="app", request_id=body.request_id)
    except support.RequestConflict:
        fail(user, "support_conflict", 409)
    if entry is None:
        fail(user, "sup_slow", 429)
    result = {"ok": True, **_support_window(db, user)}
    if body.request_id is not None:
        # A delayed retry can acknowledge a message older than the history window.
        result["message_id"] = entry.id
    return result


class LangBody(BaseModel):
    lang: str


@router.post("/lang")
def set_lang(body: LangBody, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    user.lang = "en" if body.lang == "en" else "ru"
    db.commit()
    return {"ok": True, "lang": user.lang}


# ---------------------------------------------------------------------------
#  Orders
# ---------------------------------------------------------------------------
class ExpectedTerms(BaseModel):
    amount: float = Field(ge=0, allow_inf_nan=False)
    currency: str = Field(min_length=1, max_length=8)
    days: int = Field(ge=0)
    devices: int = Field(ge=0)
    traffic_gb: int = Field(ge=0)
    bypass_gb: int = Field(ge=0)


class OrderBody(BaseModel):
    expected: ExpectedTerms | None = None
    expected_balance: float | None = Field(None, ge=0, allow_inf_nan=False)
    kind: str = "purchase"              # purchase | gift | devices | traffic | bypass
    plan_id: int | None = None
    devices: int = 0
    qty: int = 0
    gb: int = 0
    promo: str = ""
    method: str = "stars"


class QuoteBody(BaseModel):
    plan_id: int
    devices: int = 0
    promo: str = Field("", max_length=32)


@router.post("/quote")
def quote(body: QuoteBody, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    plan = db.get(Plan, body.plan_id)
    if not plan or not plan.enabled:
        fail(user, "plan_not_found", 404)
    if body.promo:
        _throttle(user, "quote", 20)        # promo codes are not to be guessed by brute force
    try:
        q = billing.quote(db, user, plan, body.devices, body.promo)
    except billing.OrderError as e:
        order_error(user, e)
    q.pop("promo_id", None)
    q.pop("offer_id", None)
    return q


_recent: dict[tuple[str, int], list[float]] = {}


def _throttle(user: User, what: str = "order", per_minute: int = 12) -> None:
    """At most 12 orders a minute per person — each one may create an
    invoice at a gateway, and those should not be spammed. The same for
    trying promo codes and for asking Telegram about the channel."""
    stamp = time.time()
    key = (what, user.tg_id)
    hist = [t for t in _recent.get(key, []) if stamp - t < 60]
    if len(hist) >= per_minute:
        fail(user, "too_many", 429)
    hist.append(stamp)
    _recent[key] = hist
    if len(_recent) > 20000:
        for k in [k for k, v in _recent.items() if not v or stamp - v[-1] > 60]:
            _recent.pop(k, None)


@router.post("/order")
def order(body: OrderBody, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    _throttle(user)
    if emergency.sales_stopped(db):
        fail(user, "em_sales", 503)
    from .. import blacklist
    if blacklist.refuses(db, user, "purchase"):
        fail(user, "bl_blocked", 403)
    plan = db.get(Plan, body.plan_id) if body.plan_id else None
    if channel.gate(db, user, "all"):
        fail(user, "channel_required", 403)
    if plan and plan.is_trial and body.kind == "purchase" and channel.gate(db, user, "trial"):
        fail(user, "channel_trial", 403)
    if body.kind == "purchase" and billing.preparing_purchase(db, user) is not None:
        fail(user, "purchase_preparing", 409)
    # the usual four, and a second card / crypto gateway by its name; an
    # unconfigured one is refused further on ("method_unavailable")
    method = body.method
    if method not in {"stars", "card", "crypto", "balance"} and method not in {m["id"] for m in payments.methods()}:
        fail(user, "method_unavailable")
    if method == "balance" and core.get(db, "ref_balance_pay") != "1":
        fail(user, "balance_off")
    try:
        tx = billing.new_order(db, user, body.kind, method, plan=plan, devices=body.devices,
                               qty=body.qty, gb=body.gb, promo_code=body.promo,
                               expected=body.expected.model_dump() if body.expected else None)
        tx.checkout_promo = (body.promo or "").strip().upper()[:64]
        if method == "balance":
            pay = payments.start(db, tx, user, expected_balance=body.expected_balance)
        else:
            pay = payments.start(db, tx, user)
    except billing.OrderError as e:
        conflicts = ("terms_changed", "balance_changed", "purchase_preparing")
        order_error(user, e, 409 if e.args[0] in conflicts else 400)
    except payments.PaymentError as e:
        fail(user, e.args[0], 502)
    except access.AccessError:
        fail(user, "no_servers", 503)
    db.refresh(tx)
    return {"order_id": tx.id, "amount": tx.amount, "currency": tx.currency,
            "status": tx.status, "pay": pay}


@router.get("/orders")
def my_orders(before: int = Query(0, ge=0, le=2**63 - 1),
              order_id: int | None = Query(None, gt=0, le=2**63 - 1),
              kind: str | None = Query(None, pattern="^(purchase|gift|devices|traffic|bypass)$"),
              status: str | None = Query(None, pattern="^(success|waiting)$"),
              tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    """Read-only purchase history. Browsing it never polls a payment provider."""
    user = current_user(db, tg)
    # Waiting means delivery after payment. An unpaid checkout is never history.
    statuses = {None: ("success", "paid", "processing"), "success": ("success",),
                "waiting": ("paid", "processing")}[status]
    q = (db.query(Transaction, Receipt.uuid).outerjoin(Receipt, (Receipt.tx_id == Transaction.id) &
                                                     (Receipt.status == "sent")).filter(
             Transaction.user_id == user.id, Transaction.status.in_(statuses)))
    if order_id is not None:
        # The API accepts 64-bit input. Bind it as such even on PostgreSQL
        # installations where the order primary key is still INTEGER.
        q = q.filter(Transaction.id == literal(order_id, BigInteger()))
    if kind is not None:
        q = q.filter(Transaction.kind == kind)
    if before:
        q = q.filter(Transaction.id < literal(before, BigInteger()))
    rows = q.order_by(Transaction.id.desc()).limit(21).all()
    return {"items": [_order_out(tx, receipt_id) for tx, receipt_id in rows[:20]],
            "next_before": rows[19][0].id if len(rows) > 20 else None}


@router.get("/usage")
def usage_history(tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    """The signed-in customer's measured changes, separate from current quota counters."""
    from .. import monitor
    uid = db.query(User.id).filter(User.tg_id == tg["id"]).scalar()
    return {"tg_id": tg["id"], **monitor.personal_history(db, uid)}


@router.get("/activity")
def activity(tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    """Recent personal events, without registering a customer or updating their profile."""
    uid = db.query(User.id).filter(User.tg_id == tg["id"]).scalar()
    if uid is None:
        return {"items": [], "has_more": False}
    end = now()
    start = end - 30 * 86400
    limit = 30
    items = []
    # Each source is sorted as in the merged feed. Its first 31 rows suffice
    # for both the visible events and the overflow flag, even on a busy account.
    delivered = func.coalesce(func.nullif(Transaction.paid_at, 0), Transaction.created_at)
    orders = (db.query(Transaction, Receipt.uuid, delivered)
              .options(raiseload("*"), load_only(
                  Transaction.id, Transaction.kind, Transaction.status, Transaction.gateway, Transaction.stars,
                  Transaction.amount, Transaction.currency, Transaction.method, Transaction.created_at,
                  Transaction.paid_at, Transaction.days, Transaction.bonus_days, Transaction.devices,
                  Transaction.traffic_gb, Transaction.bypass_gb, Transaction.qty, Transaction.gb, raiseload=True))
              .outerjoin(Receipt, (Receipt.tx_id == Transaction.id) & (Receipt.status == "sent"))
              .filter(Transaction.user_id == uid, Transaction.status == "success", delivered.between(start, end))
              .order_by(delivered.desc(), Transaction.id.desc()).limit(limit + 1))
    for tx, receipt_id, at in orders:
        items.append({"type": "order", "id": tx.id, "at": at, "order": _order_out(tx, receipt_id)})

    if support.enabled(db):
        reply = (db.query(SupportMessage.id, SupportMessage.at)
                 .filter(SupportMessage.user_id == uid, SupportMessage.from_admin.is_(True),
                         SupportMessage.at.between(start, end))
                 .order_by(SupportMessage.at.desc(), SupportMessage.id.desc()).first())
        if reply:
            items.append({"type": "reply", "id": reply.id, "at": reply.at})

    rewards = (db.query(RefReward.id, RefReward.created_at, RefReward.days, RefReward.money)
               .filter(RefReward.referrer_id == uid, RefReward.created_at.between(start, end))
               .order_by(RefReward.created_at.desc(), RefReward.id.desc()).limit(limit + 1))
    for row in rewards:
        items.append({"type": "reward", "id": row.id, "at": row.created_at,
                      "days": row.days or 0, "money": row.money or 0})

    payouts = (db.query(Payout.id, Payout.done_at, Payout.amount, Payout.currency, Payout.status)
               .filter(Payout.user_id == uid, Payout.status.in_(("paid", "rejected", "cancelled")),
                       Payout.done_at.between(start, end))
               .order_by(Payout.done_at.desc(), Payout.id.desc()).limit(limit + 1))
    for row in payouts:
        items.append({"type": "payout", "id": row.id, "at": row.done_at, "amount": row.amount,
                      "currency": row.currency, "status": row.status})

    items.sort(key=lambda item: (-item["at"], item["type"], -item["id"]))
    return {"items": items[:limit], "has_more": len(items) > limit}


@router.get("/order/{order_id}")
def order_status(order_id: int, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    tx = db.get(Transaction, order_id)
    if not tx or tx.user_id != user.id:
        fail(user, "order_not_found", 404)
    if tx.status == "pending":
        # The gateway's webhook may be late or lost — ask the gateway itself.
        try:
            payments.poll(db, tx)
        except access.AccessError:
            pass                # paid, parked as "paid"; the retry job grants it
        db.refresh(tx)
    out = {"order_id": tx.id, "status": tx.status, "kind": tx.kind}
    if tx.checkout_url and tx.status == "pending":
        reason = billing.stale_reason(db, tx)
        if reason:
            out["checkout_message"] = core.t(user.lang or env.default_lang, reason)
        else:
            out.update(amount=tx.amount, currency=tx.currency, pay=(
                {"type": "invoice", "link": tx.checkout_url} if tx.method == "stars" else
                {"type": "url", "url": tx.checkout_url, "telegram": tx.checkout_url.startswith("https://t.me/")}))
    gift = billing.gift_of_order(db, tx) if tx.kind == "gift" and tx.status == "success" else None
    if gift:
        out["gift"] = {"code": gift.code, "link": billing.gift_link(gift.code)}
    return out


@router.post("/order/{order_id}/dismiss")
def dismiss_checkout(order_id: int, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    """Hide an unpaid checkout link. A subsequent payment is still honoured."""
    result = order_status(order_id, tg, db)
    if result["status"] == "pending":
        db.query(Transaction).filter_by(id=order_id, status="pending", kind="purchase").update(
            {Transaction.checkout_url: ""}, synchronize_session=False)
        db.commit()
    return {"status": result["status"]}


# ---------------------------------------------------------------------------
#  Referrals and the channel
# ---------------------------------------------------------------------------
@router.get("/referrals")
def referrals(tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    st = referral.stats(db, user)
    history = [referral.payout_out(p) for p in db.query(Payout).filter(Payout.user_id == user.id)
               .order_by(Payout.id.desc()).limit(20).all()]
    wallet = {"balance": st["balance"], "earned": st["earned"], "withdrawn": st["withdrawn"],
              "pending": st["pending"], "spent": st["spent"],
              "min": max(0.0, core.get_float(db, "ref_min_payout", 0)),
              "methods": [{k: m[k] for k in ("id", "kind", "ru", "en", "hint_ru", "hint_en")}
                          for m in referral.payout_methods(db)],
              "open": referral.payouts_open(db),
              "balance_pay": core.get(db, "ref_balance_pay") == "1",
              "history": history}
    if not referral.enabled(db):
        # The program was turned off: money already earned is still the
        # person's — it can be withdrawn or spent, nothing new is earned.
        has_money = st["balance"] > 0 or st["pending"] > 0 or history
        return {"enabled": False, "wallet": wallet if has_money else None}
    return {"enabled": True, "mode": referral.mode(db), "link": referral.link(db, user),
            "invited": st["invited"], "paid": st["paid"], "days": st["days"],
            "reward_days": core.get_int(db, "ref_days", 0),
            "percent": referral.percent(db),
            "friend_days": core.get_int(db, "ref_friend_days", 0),
            "every": core.get(db, "ref_every") == "1",
            "friends": referral.friends(db, user),
            "wallet": wallet if referral.mode(db) == "money" or st["balance"] > 0 or history else None,
            "top": referral.top(db) if core.get(db, "top_enabled") == "1" else None,
            "top_type": core.get(db, "top_type"), "top_period": core.get(db, "top_period")}


class PayoutBody(BaseModel):
    method: str = Field(..., max_length=32)
    account: str = Field(..., max_length=200)
    bank: str = Field("", max_length=40)
    amount: float | None = Field(None, gt=0)


@router.post("/referrals/payout")
def payout_request(body: PayoutBody, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    _throttle(user)
    try:
        p = referral.request_payout(db, user, body.method, body.account, body.bank, body.amount)
    except billing.OrderError as e:
        order_error(user, e)
    lang = user.lang or env.default_lang
    return {"ok": True, "payout": referral.payout_out(p),
            "text": core.t(lang, "payout_sent", amount=core.money(p.amount, lang))}


@router.post("/referrals/payout/{payout_id}/cancel")
def payout_cancel(payout_id: int, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    if not referral.cancel_payout(db, user, payout_id):
        fail(user, "order_not_found", 404)
    return {"ok": True}


@router.post("/channel/check")
def channel_check(tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    """"I have subscribed" — checked with Telegram right now, not from cache."""
    user = current_user(db, tg)
    _throttle(user, "channel", 6)
    gate = channel.gate(db, user, "all", fresh=True)
    trial = channel.gate(db, user, "trial", fresh=True) if not gate else gate
    return {"ok": gate is None and trial is None, "gate": gate, "trial_gate": trial}


# ---------------------------------------------------------------------------
#  Devices and the link
# ---------------------------------------------------------------------------
class DeviceName(BaseModel):
    name: str = Field(..., max_length=64)


@router.put("/devices/{device_id}/name")
def rename_device(device_id: int, body: DeviceName, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    if not 0 < device_id < 2**63:
        fail(user, "device_not_found", 404)
    name = " ".join(body.name.split())
    changed = db.query(Device).filter_by(id=device_id, user_id=user.id).update({"nickname": name})
    if changed:
        loyalty.event(db, user, "renamed", name)
    db.commit()
    if not changed:
        fail(user, "device_not_found", 404)
    return {"ok": True, "nickname": name}


@router.post("/devices/{device_id}/forget")
def forget(device_id: int, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    if not access.forget_device(db, user, device_id):
        fail(user, "device_not_found", 404)
    return {"ok": True, "devices": access.devices(db, user),
            "removed_devices": access.removed_devices(db, user)}


@router.post("/devices/{device_id}/restore")
def restore(device_id: int, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    err = access.restore_device(db, user, device_id)
    if err:
        fail(user, err, 404 if err == "device_not_found" else 400)
    return {"ok": True, "devices": access.devices(db, user),
            "removed_devices": access.removed_devices(db, user)}


_reissued: dict[int, float] = {}


@router.post("/reissue")
def reissue(tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    """New link and new keys — when the old link leaked."""
    user = current_user(db, tg)
    if not user.has_subscription:
        fail(user, "no_subscription")
    if time.time() - _reissued.get(user.tg_id, 0) < 60:
        fail(user, "too_many", 429)
    _reissued[user.tg_id] = time.time()
    res = access.reissue(db, user)
    if res.get("reverted"):
        # No server took the new key: the old link stays, and the person is
        # told so instead of getting a "new" link with the same keys.
        _reissued.pop(user.tg_id, None)
        core.audit(db, "Link reissue failed", f"tg:{user.tg_id}", "; ".join(res.get("errors") or [])[:300],
                   level="warn")
        fail(user, "reissue_failed", 503)
    core.audit(db, "Link reissued", f"tg:{user.tg_id}", f"servers ok: {res['ok']}, failed: {res['failed']}")
    return {"ok": True, "sub_url": f"{env.public_url}/sub/{user.sub_token}", "partial": bool(res["failed"])}


# ---------------------------------------------------------------------------
#  Gifts
# ---------------------------------------------------------------------------
def _gift_input(value: str) -> str:
    """Accept the same Telegram link that this shop gives to gift buyers."""
    value = value.strip()
    match = re.fullmatch(r"https://t\.me/([a-z0-9_]+)/?\?start=gift([a-z0-9]{8})", value, re.I)
    if match:
        from .. import notify
        if match[1].lower() == notify.username().lower():
            return match[2].upper()
    return value


def gift_result(plan: Plan, tx: Transaction) -> dict:
    return {"ok": True, "plan": {**plan_out(plan), **billing.gift_terms(plan, tx)},
            "order_id": tx.id, "status": tx.status}


class RedeemBody(BaseModel):
    code: str = Field(..., max_length=128)


@router.post("/gift/redeem")
def redeem(body: RedeemBody, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    _throttle(user, "code", 20)          # the same budget as the one code field
    try:
        plan, tx = billing.redeem(db, user, _gift_input(body.code))
    except billing.OrderError as e:
        order_error(user, e)
    except access.AccessError:
        fail(user, "no_servers", 503)
    return gift_result(plan, tx)


@router.get("/gifts")
def my_gifts(tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    rows = (db.query(Gift).filter(Gift.buyer_id == user.id)
            .order_by(Gift.id.desc()).limit(20).all())
    ids = {i for g in rows for i in (g.redeem_tx_id, g.tx_id) if i}
    orders = {tx.id: tx for tx in db.query(Transaction).filter(Transaction.id.in_(ids)).all()} if ids else {}
    result = []
    for gift in rows:
        redemption = orders.get(gift.redeem_tx_id)
        terms = billing.gift_terms(gift.plan, redemption or orders.get(gift.tx_id)) if gift.plan else {}
        result.append({"code": gift.code, "link": billing.gift_link(gift.code),
                       "plan": {**plan_out(gift.plan), **terms} if gift.plan else None,
                       "used": bool(gift.used_by_id or gift.redeem_tx_id),
                       "preparing": bool(redemption and redemption.status in ("paid", "processing")),
                       "used_at": gift.used_at or 0, "created_at": gift.created_at})
    return result


class CodeBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=128)


@router.post("/code")
def any_code(body: CodeBody, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    """One field for every code a person may have: a gift code activates the
    subscription right away, a promo code is checked and handed back to be
    used on the plans screen (it is spent only by a paid order)."""
    user = current_user(db, tg)
    _throttle(user, "code", 20)          # codes are not to be guessed by brute force
    code = _gift_input(body.code)
    gift_like = re.fullmatch(r"[A-Za-z0-9]{4}-?[A-Za-z0-9]{4}", code.replace(" ", ""))
    if gift_like:
        try:
            plan, tx = billing.redeem(db, user, code)
            return {"kind": "gift", **gift_result(plan, tx)}
        except billing.OrderError as e:
            if e.args[0] != "gift_invalid":
                order_error(user, e)
        except access.AccessError:
            fail(user, "no_servers", 503)
    try:
        promo = billing.check_promo(db, user, code)
    except billing.OrderError as e:
        if e.args[0] == "promo_not_found":
            fail(user, "code_not_found", 404)
        order_error(user, e)
    return {"ok": True, "kind": "promo",
            "promo": {"code": promo.code, "kind": promo.kind, "value": promo.value}}


# ---------------------------------------------------------------------------
#  Reviews
# ---------------------------------------------------------------------------
class ReviewBody(BaseModel):
    stars: int = 5
    text: str = Field("", max_length=1000)
    photo: str = Field("", max_length=reviews_mod.MAX_PHOTO_B64)


@router.get("/reviews")
def reviews(sort: str = Query("recent", pattern="^(recent|highest|lowest)$"),
            photos: bool = False, limit: int = Query(50, ge=1, le=50),
            offset: int = Query(0, ge=0, le=1_000_000), rating: int | None = Query(None, ge=1, le=5),
            db: Session = Depends(get_db)):
    if core.get(db, "reviews_enabled") != "1":
        return {"average": 0, "count": 0, "items": [], "ratings": [0] * 5,
                "matching": 0, "next_offset": None}
    return _reviews_summary(db, limit=limit, offset=offset, sort=sort, photos=photos, rating=rating)


def _reviews_summary(db: Session, limit: int = 50, offset: int = 0,
                     sort: str = "recent", photos: bool = False, rating: int | None = None) -> dict:
    # Keep the histogram global and narrow. It already gives the matching
    # count for every filter except photos, without reading image data.
    q = db.query(Review.id).filter(Review.status == "published")
    counts = dict(q.with_entities(Review.stars, func.count(Review.id)).group_by(Review.stars).all())
    total = sum(counts.values())
    matching = total
    if rating is not None:
        q = q.filter(Review.stars == rating)
        matching = counts.get(rating, 0)
    public_photo = Review.photo_published.is_(True) & (func.coalesce(Review.photo, "") != "")
    if photos:
        q = q.filter(public_photo)
        if matching:
            matching = q.count()
    order = {"highest": (Review.stars.desc(), Review.id.desc()),
             "lowest": (Review.stars.asc(), Review.id.desc()),
             "recent": (Review.id.desc(),)}["recent" if rating is not None else sort]
    # Do not materialize the customer record or the photo in a public listing.
    rows = []
    if offset < matching:
        rows = (q.add_columns(Review.stars, Review.text, Review.created_at,
                              User.first_name, public_photo.label("public_photo"))
                .outerjoin(User, User.id == Review.user_id)
                .order_by(*order).offset(offset).limit(limit).all())
    stars = sum(n * rank for rank, n in counts.items()) / total if total else 0
    return {"average": round(stars, 1), "count": total,
            "ratings": [counts.get(rank, 0) for rank in range(1, 6)],
            "matching": matching,
            "next_offset": offset + len(rows) if rows and offset + len(rows) < matching else None,
            "items": [{"id": r.id, "name": (r.first_name or "—")[:32],
                       "stars": r.stars, "text": r.text, "at": r.created_at,
                       "photo_id": r.id if r.public_photo else None}
                      for r in rows]}


@router.get("/reviews/mine")
def my_reviews(tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    """Only the author sees their submission and its moderation status."""
    user = current_user(db, tg)
    if core.get(db, "reviews_enabled") != "1":
        return {"items": []}
    rows = (db.query(Review.id, Review.stars, Review.status, Review.created_at, Review.text,
                     (func.coalesce(Review.photo, "") != "").label("has_photo"), Review.photo_published)
            .filter(Review.user_id == user.id).order_by(Review.id.desc()).limit(5).all())
    return {"items": [{"id": r.id, "stars": r.stars, "status": r.status,
                       "at": r.created_at, "text": r.text,
                       "has_photo": bool(r.has_photo),
                       "photo_published": bool(r.has_photo and r.status == "published" and r.photo_published)}
                      for r in rows]}


@router.get("/reviews/{review_id}/photo")
def review_photo(review_id: int, db: Session = Depends(get_db)):
    r = db.get(Review, review_id)
    if (core.get(db, "reviews_enabled") != "1" or not r or
            r.status != "published" or not r.photo_published or not r.photo):
        raise HTTPException(404, "photo not found")
    return Response(base64.b64decode(r.photo), media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})


def _review_bonus(db: Session, user: User) -> int:
    from .. import reviews as reviews_mod
    if core.get(db, "reviews_enabled") != "1":
        return 0
    return reviews_mod.bonus_for(db, user)


@router.post("/reviews")
def add_review(body: ReviewBody, tg: dict = Depends(tg_user), db: Session = Depends(get_db)):
    user = current_user(db, tg)
    if core.get(db, "reviews_enabled") != "1":
        fail(user, "reviews_off")
    if not user.expires_at:
        fail(user, "review_customers")          # only people who have used the service
    if len(body.text.strip()) < 3:
        fail(user, "review_short")
    recent = (db.query(Review).filter(Review.user_id == user.id,
                                      Review.created_at > now() - 86400).count())
    if recent >= 3:
        fail(user, "too_many", 429)
    try:
        photo = reviews_mod.normalize_photo(body.photo)
    except ValueError:
        fail(user, "review_photo")
    db.add(Review(user_id=user.id, stars=max(1, min(5, int(body.stars))),
                  text=body.text.strip()[:1000], photo=photo))
    db.commit()
    return {"ok": True, "status": "pending"}
