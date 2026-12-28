"""Server and customer activity from the existing scheduled polls. No per-request fan-out."""
from __future__ import annotations

import datetime as dt
import json
import math

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .models import DailyUsage, Server, ServerSample, UsageCounter, User, now


def day(stamp: int) -> int:
    return dt.date.fromtimestamp(stamp).toordinal()


def safe_metrics(info: dict) -> str:
    """The agent response also contains connection details. Only retain numeric health signals."""
    sys = info.get("system") or {}
    if not isinstance(sys, dict):
        return ""

    def number(data, key):
        value = data.get(key)
        if type(value) in (int, float) and 0 <= value <= 2**63-1 and math.isfinite(value):
            return value
        return None

    def pct(part, total):
        a, b = number(sys, part), number(sys, total)
        return round(100*a/b, 1) if a is not None and b else None

    result = {"load": number(sys, "load"), "cores": number(sys, "cpus"),
              "ram": pct("mem_used", "mem_total"), "disk": pct("disk_used", "disk_total"),
              "rx": number(sys, "net_rx"), "tx": number(sys, "net_tx"), "uptime": number(sys, "uptime"),
              "active": number(info, "active"), "restarts": number(info, "watchdog_restarts"),
              "agent": str(info.get("agent", ""))[:32], "xray": str(info.get("xray", ""))[:64],
              "alert": bool(info.get("last_error"))}
    return json.dumps(result, separators=(",", ":"))


def latest(db: Session, servers: list[Server]) -> dict:
    ids = [s.id for s in servers if s.kind == "node"]
    if not ids:
        return {}
    model = ServerSample
    # A bounded window also prevents a reboot or a stale network counter being shown as live.
    rows = (db.query(model).filter(model.server_id.in_(ids), model.at >= now()-600, model.metrics != "")
            .order_by(model.at.desc(), model.id.desc()).all())
    out = {}
    for row in rows:
        if row.server_id not in out:
            out[row.server_id] = {**json.loads(row.metrics), "at": row.at}
            continue
        last = out[row.server_id]
        if last.get("elapsed") or row.at >= last["at"]:
            continue
        _rates(last, {**json.loads(row.metrics), "at": row.at})
    return out


def _rates(current: dict, older: dict) -> None:
    elapsed = current["elapsed"] = current["at"] - older["at"]
    if not 0 < elapsed <= 360:
        return
    uptime = current.get("uptime")
    if uptime is not None and (uptime < elapsed or uptime < (older.get("uptime") or 0)):
        return
    for key in ("rx", "tx"):
        before, after = older.get(key), current.get(key)
        if before is not None and after is not None and after >= before:
            current[key+"_bps"] = round(8*(after-before)/elapsed)


def samples(db: Session, sid: int) -> dict:
    """A rolling day of numeric samples for one location. Leave gaps and resets visible."""
    end = now()
    start = end - 86400
    m = ServerSample
    rows = (db.query(m).filter(m.server_id == sid, m.at > start-360, m.at <= end)
            .order_by(m.at, m.id))
    previous = None
    items = []
    for row in rows:
        values = {}
        if row.metrics:
            values = {**json.loads(row.metrics), "at": row.at}
            if previous and row.at > previous["at"]:
                _rates(values, previous)
            previous = values
        if row.at > start:
            items.append({"at": row.at, "online": row.online, "maintenance": bool(row.maintenance),
                          "available": row.available, **{k: values.get(k) for k in
                          ("load", "cores", "ram", "disk", "rx_bps", "tx_bps")}})
    return {"end": end, "items": items}


def record(db: Session, sid: int, stamp: int, readings: dict[int, int]) -> None:
    """Deltas of cumulative bytes. Never book the initial reading as traffic just consumed."""
    if not readings:
        return
    d = day(stamp)
    previous = {c.user_id: c for c in db.query(UsageCounter).filter_by(server_id=sid)}
    amounts = {}
    for uid, value in readings.items():
        if not (0 <= value < 2**63):
            continue
        old = previous.get(uid)
        if old is None:
            db.add(UsageCounter(server_id=sid, user_id=uid, value=value, at=stamp))
            continue
        if stamp <= old.at:
            continue
        # A restarted panel may reset counters. Only its new value is observable.
        delta = value-old.value if value >= old.value else value
        if delta:
            amounts[uid] = delta
        if old.value != value:
            old.at, old.value = stamp, value
    if not amounts:
        return
    totals = {r.user_id:r for r in db.query(DailyUsage).filter_by(server_id=sid, day=d)}
    for uid, delta in amounts.items():
        if uid in totals:
            totals[uid].volume += delta
        else:
            db.add(DailyUsage(day=d, server_id=sid, user_id=uid, volume=delta))


def did_reset(db: Session, uid: int, ids: list[int]):
    if ids:
        db.execute(update(UsageCounter).where(UsageCounter.user_id == uid, UsageCounter.server_id.in_(ids))
                   .values(value=0, at=now()))


def usage(db: Session, days: int, *, uid: int | None = None, sid: int = 0) -> dict:
    end = day(now())
    start = end-days+1
    m = DailyUsage
    conditions = [m.day.between(start, end)]
    if uid is not None:
        conditions.append(m.user_id == uid)
    if sid:
        conditions.append(m.server_id == sid)
    query = (select(m.day, m.server_id, func.sum(m.volume)).where(*conditions).group_by(m.day, m.server_id))
    points = [0] * days
    servers = {}
    for d, server_id, amount in db.execute(query):
        points[d-start] += int(amount)
        servers[server_id] = servers.get(server_id, 0) + int(amount)
    return {"days": days, "bytes": sum(points), "by_server": servers,
            "series": [{"day":dt.date.fromordinal(start+i).isoformat(), "bytes":v} for i,v in enumerate(points)]}


def personal_history(db: Session, uid: int | None) -> dict:
    """Thirty calendar days of recorded deltas. No direct calls to the VPN panels.

    Day boundaries match record(). A gap is not evidence of zero usage. Keep
    history from inactive locations in the totals without naming those nodes.
    """
    stamp = now()
    first = day(stamp) - 29
    zone = dt.datetime.fromtimestamp(stamp).astimezone().strftime("%z")
    buckets = [{} for _ in range(30)]
    if uid is not None:
        m = DailyUsage
        rows = (select(m.day, m.volume, Server.enabled, Server.name, Server.country)
                .outerjoin(Server, m.server_id == Server.id)
                .where(m.user_id == uid, m.day.between(first, first+29), m.volume > 0))
        for date, volume, enabled, name, country in db.execute(rows):
            key = (name, (country or "").upper()) if enabled and name else ("", "")
            totals = buckets[date-first]
            totals[key] = totals.get(key, 0) + int(volume)
    series = []
    for offset, totals in enumerate(buckets):
        locations = [{"name": name, "country": code, "bytes": volume}
                     for (name, code), volume in sorted(totals.items(), key=lambda p: (-p[1], p[0]))]
        series.append({"day": dt.date.fromordinal(first+offset).isoformat(),
                       "bytes": sum(totals.values()) or None, "locations": locations})
    return {"series": series, "timezone": "UTC" + zone[:3] + ":" + zone[3:]}


def ranking(db: Session, days: int, sid: int) -> list:
    m = DailyUsage
    amount = func.sum(m.volume)
    end = day(now())
    q = (select(User.tg_id, User.first_name, User.username, amount)
         .join(m, m.user_id == User.id).where(m.day.between(end-days+1, end)))
    if sid:
        q = q.where(m.server_id == sid)
    rows = db.execute(q.group_by(User.id, User.tg_id, User.first_name, User.username)
                      .order_by(amount.desc(), User.id).limit(10))
    return [{"tg_id": tg, "name": name or handle or str(tg), "bytes":int(v)} for tg,name,handle,v in rows]
