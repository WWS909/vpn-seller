"""Explicit customer selection, single-use review and restartable panel synchronisation."""
from __future__ import annotations

import json
import threading

from fastapi import HTTPException
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from . import access, core, loyalty, vip
from .models import GB, AccessPool, AdminBatch, PoolLocation, Server, User, now

_FIELDS = {"extend": "expires_at", "devices": "device_limit", "quota": "traffic_limit",
           "block": "is_blocked", "unblock": "is_blocked", "pool": "pool_code", "sync": None}
_sync_lock = threading.Lock()


def pools(db: Session) -> list:
    names = {r.id: r.name for r in db.query(Server.id, Server.name)}
    count = dict(db.query(User.pool_code, func.count(User.id)).filter(User.pool_code != "").group_by(User.pool_code))
    members = {}
    for pid, sid in db.query(PoolLocation.pool_id, PoolLocation.server_id).order_by(PoolLocation.id):
        members.setdefault(pid, []).append(sid)
    return [{"code": p.code, "name": p.name, "count": count.get(p.code, 0), "ids":members.get(p.id, []),
             "locations":[names.get(s,"—") for s in members.get(p.id, [])]}
            for p in db.query(AccessPool).order_by(AccessPool.name)]


def validate_pool(db: Session, code: str):
    if not code:
        return
    pool = db.query(AccessPool).filter_by(code=code).with_for_update().first()
    if (not pool or not db.query(PoolLocation).join(Server)
            .filter(PoolLocation.pool_id == pool.id, Server.enabled.is_(True), Server.bypass.isnot(True)).first()):
        raise HTTPException(409, "Группа недоступна / No enabled server in this group")


def review(db: Session, actor: str, customers: list[int], action: str, value: int, code: str) -> AdminBatch:
    if action not in _FIELDS or len(set(customers)) != len(customers):
        raise HTTPException(400, "Invalid action or duplicate customer")
    bounds = {"extend": (1, 3650), "devices": (0, 1000), "quota": (0, 1000000)}
    lo, hi = bounds.get(action, (0,0))
    if not lo <= value <= hi or (code and action != "pool"):
        raise HTTPException(400, "Проверьте значение / Invalid value")
    validate_pool(db, code)
    field = _FIELDS[action]
    users = {u.tg_id:u for u in db.query(User).filter(User.tg_id.in_(customers))}
    rows = []
    stamp = now()
    for tg in customers:
        user = users.get(tg)
        if user is None:
            raise HTTPException(409, "Список изменился / Selection changed")
        old = getattr(user, field) if field else None
        new = {"extend": max(stamp, user.expires_at or 0) + value*86400,
               "devices": value, "quota": value*GB, "block": True, "unblock":False,
               "pool":code, "sync": None}[action]
        reason = ""
        if vip.is_vip(user) or (user.expires_at or 0) >= vip.FOREVER:
            reason = "owner"
        elif action == "extend" and new >= vip.FOREVER:
            reason = "date"
        elif action != "sync" and new == old:
            reason = "same"
        rows.append({"id":user.id, "tg_id":tg, "name":user.first_name or user.username or str(tg),
                     "old":old, "new":new, "expires":user.expires_at, "used":user.traffic_used,
                     "blocked":bool(user.is_blocked), "state":reason or "ready"})
    batch = AdminBatch(actor=actor, action=action, value=code if action == "pool" else str(value),
                       payload=json.dumps(rows, ensure_ascii=False))
    db.add(batch)
    db.commit()
    return batch


def status(batch: AdminBatch, *, compact=False) -> dict:
    rows = json.loads(batch.payload)
    counts = {s: sum(row["state"] == s for row in rows) for s in ("ready","waiting","ok","failed")}
    counts["skipped"] = len(rows)-sum(counts.values())
    state = batch.state
    if state == "preview" and now() >= batch.created_at + 600:
        state = "expired"
    result = {"token":batch.token, "at":batch.created_at, "action":batch.action, "value":batch.value,
              "state":state, "total":len(rows), "counts":counts}
    if not compact:
        result["items"] = [{k:v for k,v in row.items() if k in ("tg_id","name","old","new","state")}
                           for row in rows]
    return result


def apply(db: Session, batch: AdminBatch):
    """Claim + guarded edits + event/outbox commit in one local transaction."""
    if batch.state != "preview":
        return
    if now() >= batch.created_at + 600:
        raise HTTPException(409, "Предпросмотр устарел / Preview expired")
    claim = db.execute(update(AdminBatch).where(AdminBatch.id == batch.id, AdminBatch.state == "preview")
                       .values(state="sync", touched=now()))
    if not claim.rowcount:
        db.rollback()
        db.refresh(batch)
        return
    action = batch.action
    field = _FIELDS[action]
    if action == "pool":
        validate_pool(db, batch.value)
    rows = json.loads(batch.payload)
    for item in sorted(rows, key=lambda r:r["id"]):
        if item["state"] != "ready":
            continue
        user = db.get(User, item["id"], populate_existing=True)
        if not user or vip.is_vip(user):
            item["state"] = "changed"
            continue
        conditions = [User.id == item["id"], User.tg_id == item["tg_id"], User.expires_at == item["expires"],
                      User.is_blocked == item["blocked"]]
        updates = {"sync_error": "Pending panel sync"}
        if field:
            conditions.append(getattr(User, field) == item["old"])
            updates[field] = item["new"]
        if action == "quota":
            conditions.append(User.traffic_used == item["used"])
            updates.update(traffic_extra=0, traffic_blocked=bool(item["new"] and item["used"] >= item["new"]))
        if action == "pool":
            updates["preferred_server_id"] = 0
        result = db.execute(update(User).where(*conditions).values(**updates).execution_options(synchronize_session=False))
        if not result.rowcount:
            item["state"] = "changed"
            continue
        item["state"] = "waiting"
        detail = batch.value if action in ("extend","devices","quota") else ""
        loyalty.event(db, user, action, detail)
    batch.payload = json.dumps(rows, ensure_ascii=False)
    n = sum(item["state"] == "waiting" for item in rows)
    batch.state = "sync" if n else "done"
    core.audit(db, "Bulk "+action, batch.actor, f"#{batch.id} changed:{n} skipped:{len(rows)-n}")
    db.expire_all()


def drain():
    """Resuming re-sends the latest desired state. It never repeats the local change."""
    from .db import SessionLocal
    if not _sync_lock.acquire(blocking=False):
        return
    try:
        with SessionLocal() as db:
            while True:
                batch = db.query(AdminBatch).filter_by(state="sync").order_by(AdminBatch.id).first()
                if not batch:
                    break
                rows = json.loads(batch.payload)
                for row in rows:
                    if row["state"] != "waiting":
                        continue
                    uid = row["id"]
                    try:
                        with access.user_lock(uid):
                            user = db.get(User, uid, populate_existing=True)
                            if user is None or user.tg_id != row["tg_id"]:
                                row["state"] = "changed"
                            else:
                                result = access.push(db, user)
                                row["state"] = "ok" if result["ok"] and not result["failed"] else "failed"
                    except Exception:
                        db.rollback()
                        core.log.exception("Bulk sync failed for customer id %s", uid)
                        row["state"] = "failed"
                    batch.payload = json.dumps(rows, ensure_ascii=False)
                    batch.touched = now()
                    db.commit()
                batch.state = "done"
                core.audit(db, "Bulk sync completed", batch.actor,
                           f"#{batch.id} failed:{sum(r['state']=='failed' for r in rows)}")
    finally:
        _sync_lock.release()


def resume(db: Session):
    if db.query(AdminBatch.id).filter_by(state="sync").first():
        db.commit()
        drain()
