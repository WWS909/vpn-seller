"""Sampled server history, temporary maintenance and first-import ordering."""
from __future__ import annotations

import hashlib
import math

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from . import core
from .models import Server, ServerSample, User, now


VPN_FRESH = 360  # seconds, shared by historical samples and public status


def maintenance(s: Server, stamp: int) -> bool:
    return 0 < (s.maintenance_from or 0) <= stamp < (s.maintenance_until or 0)


def order_links(db: Session, user: User, rows: list[Server], links: dict, info: dict | None):
    """Keep all normal locations. Only suggest a default, never force an active tunnel."""
    from . import access
    stamp = now()
    healthy = [s for s in rows if links.get(s.id) and not s.vpn_down_at and not s.incident
               and not maintenance(s, stamp)]
    # Never substitute a metered location for the last ordinary one (or vice versa).
    usable = {s.bypass for s in healthy}
    rows = [s for s in rows if not maintenance(s, stamp) or s.bypass not in usable]
    if core.get(db, "balance_new_imports") != "1":
        return rows
    normal = [s for s in healthy if not s.bypass and not s.last_error]
    preferred = next((s for s in normal if s.id == user.preferred_server_id), None)
    if preferred is None and (not user.first_import_at or user.preferred_server_id):
        # Weighted rendezvous distributes concurrent imports in proportion to
        # remaining slots. The same account makes the same choice on a retry.
        choices = []
        for s in normal:
            if access.load_of(s) is None:
                continue
            free = (s.capacity or access.DEFAULT_CAPACITY) - s.online
            if free > 0:
                digest = hashlib.sha256(f"{user.id}/{s.id}".encode()).digest()
                u = (1 + int.from_bytes(digest[:6], "big")) / (2**48 + 1)
                choices.append((-math.log(u) / free, s.id, s))
        if choices:
            preferred = min(choices)[2]
    if preferred is not None:
        if info is not None:
            info["preferred"] = preferred.id
        return [preferred, *[s for s in rows if s.id != preferred.id]]
    return rows


def sample(db: Session, server: Server, online: int | None, stamp: int, metrics: str = ""):
    # An unavailable or unsupported online counter is never recorded as zero.
    state = None
    if not maintenance(server, stamp) and server.endpoints:
        if server.vpn_down_at:
            state = 0
        elif server.vpn_ok_at and 0 <= stamp-server.vpn_ok_at < VPN_FRESH:
            state = 1
    db.add(ServerSample(server_id=server.id, at=stamp, online=online, available=state,
                        maintenance=maintenance(server, stamp), metrics=metrics))


def _forecast(points: list[dict], capacity: int, step: int) -> dict | None:
    """Linear trend of observed peaks, with gaps, stable demand and distant guesses suppressed."""
    known = [(i, p["peak"]) for i, p in enumerate(points) if p["peak"] is not None]
    if len(known) < len(points) * .6 or known[-1][0] < len(points)-2:
        return None
    mid = sum(i for i, _ in known) / len(known)
    mean = sum(y for _, y in known) / len(known)
    slope = sum((i-mid)*(y-mean) for i, y in known) / sum((i-mid)**2 for i, _ in known)
    if slope <= 0:
        return None
    fit = mean + slope * (len(points)-1-mid)
    variance = sum((y-mean)**2 for _, y in known)
    residual = sum((y-mean-slope*(i-mid))**2 for i, y in known)
    if not variance or residual > .55 * variance:
        return None
    hours = math.ceil(max(0, capacity-fit) / slope * step / 3600)
    return {"hours": hours} if hours <= 30*24 else None


def history(db: Session, days: int) -> dict:
    from . import access
    end = now()
    count = {1: 24, 7: 28, 30: 30}[days]
    step = days * 86400 // count
    start = end - days*86400 + 1
    s = ServerSample
    bucket = (s.at - start) // step
    load = case((s.maintenance.is_(False), s.online), else_=None)
    grouped = (db.query(s.server_id, bucket, func.avg(load), func.max(load),
                        func.sum(s.available), func.count(s.available), func.count(s.id))
               .filter(s.at >= start, s.at <= end).group_by(s.server_id, bucket).all())
    servers = access.servers(db, include_disabled=True)
    items = {row.id: {"id": row.id, "up": 0, "checks": 0, "samples": 0,
                      "points": [{"at": start+i*step, "avg": None, "peak": None} for i in range(count)]}
             for row in servers}
    for sid, index, avg, peak, up, checks, n in grouped:
        if sid not in items:
            continue
        item = items[sid]
        item["checks"] += checks
        item["up"] += up or 0
        item["samples"] += n
        item["points"][int(index)].update(avg=round(float(avg), 1) if avg is not None else None, peak=peak)
    for row in servers:
        item = items[row.id]
        item["uptime"] = round(100*item["up"]/item["checks"], 2) if item["checks"] else None
        item["peak"] = max((p["peak"] for p in item["points"] if p["peak"] is not None), default=None)
        cap = row.capacity or access.DEFAULT_CAPACITY
        item["forecast"] = None
        if row.enabled and not maintenance(row, end) and access.load_of(row) and not row.vpn_down_at:
            item["forecast"] = {"hours": 0} if row.online >= cap else _forecast(item["points"], cap, step)
    return {"days": days, "at": end, "step": step, "items": list(items.values()),
            "balance": core.get(db, "balance_new_imports") == "1"}
