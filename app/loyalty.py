"""Shop-defined levels. No stored points to reconcile after a refund."""
from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import core
from .config import settings as env
from .models import Plan, Transaction, User

DEFAULT_LEVELS = [
    {"name": "Start", "threshold": 0, "percent": 0},
    {"name": "Silver", "threshold": 1000, "percent": 3},
    {"name": "Gold", "threshold": 3000, "percent": 5},
    {"name": "Platinum", "threshold": 7500, "percent": 10},
]


def settings(db: Session) -> dict:
    value = core.get_json(db, "loyalty_levels", {})
    # Don't accidentally reuse thresholds in a different currency.
    if value.get("currency") != env.currency:
        return {"enabled": False, "currency": env.currency, "levels": DEFAULT_LEVELS}
    return value


def status(db: Session, user: User) -> dict | None:
    cfg = settings(db)
    if not cfg.get("enabled"):
        return None
    levels = cfg["levels"]
    spent = (db.query(func.sum(Transaction.amount))
             .filter(Transaction.user_id == user.id, Transaction.status == "success",
                     Transaction.kind == "purchase", Transaction.currency == env.currency,
                     Transaction.amount > 0, Transaction.gateway.is_distinct_from("test"),
                     Transaction.method.notin_(("test", "admin", "free", "gift", "balance")))
             .scalar() or 0)
    spent = round(float(spent), 2)
    i = max(j for j, level in enumerate(levels) if level["threshold"] <= spent)
    return {"spent": spent, "current": levels[i], "level": i, "levels": levels,
            "next": levels[i+1] if i+1 < len(levels) else None, "currency": env.currency}


def personal_price(user: User, plan: Plan | None) -> float | None:
    if (not plan or not plan.enabled or plan.is_trial or user.private_plan_id != plan.id
            or user.private_currency != env.currency):
        return None
    price = int(user.private_cents or 0) / 100
    return price if 0 < price < plan.price else None


def personal_plan(db: Session, user: User) -> dict | None:
    if not user.private_plan_id:
        return None
    plan = db.get(Plan, user.private_plan_id)
    price = personal_price(user, plan)
    if price is None:
        return None
    return {"id": plan.id, "name": plan.name, "price": price, "currency": env.currency}


def event(db: Session, user: User, kind: str, detail: str = "") -> None:
    from .models import CustomerEvent
    db.add(CustomerEvent(user_id=user.id, kind=kind, detail=detail[:160]))


def account(db: Session, user: User) -> dict:
    from .marketing import best_offer
    from .models import Device
    offer = best_offer(db, user)
    totals = (db.query(Transaction.currency, func.sum(Transaction.amount), func.sum(Transaction.discount_saved))
              .filter(Transaction.user_id == user.id, Transaction.status == "success")
              .group_by(Transaction.currency).all())
    devices = (db.query(Device).filter_by(user_id=user.id).order_by(Device.last_seen.desc()).limit(100).all())
    return {"note": user.admin_note or "", "loyalty": status(db, user), "personal": personal_plan(db, user),
            "price_configured": bool(user.private_plan_id), "vip_style": bool(user.vip_style),
            "last_settings": user.last_settings_at or 0, "currency": env.currency,
            "offer": {"percent": offer.percent, "until": offer.expires_at} if offer else None,
            "totals": [{"currency": c, "paid": round(float(total or 0), 2), "saved": round(float(saved or 0), 2)}
                       for c, total, saved in totals],
            "opened": user.app_opened_at, "preferred": user.preferred_server_id,
            "devices": [{"name": d.nickname or d.model or d.os or "—", "first": d.first_seen,
                         "last": d.last_import_at or d.last_seen, "removed": bool(d.blocked)} for d in devices]}
