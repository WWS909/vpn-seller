"""
Backups.

Once a day (and on demand from the panel or with /backup in the bot) the
whole database goes into a zip and is sent to the admins in Telegram —
if the server dies, the shop comes back from the last message.

The archive holds:
  db.json      every table as rows — portable, restores into SQLite or
               PostgreSQL alike
  vpn.db       a consistent copy of the SQLite file (only with SQLite)
  brand/       the uploaded logo
  meta.json    when, which version, how many customers

Restore on a fresh install (the service stopped):

    docker compose run --rm app python -m app.backup restore /app/data/backup-….zip

The archive contains everything the shop knows, panel passwords included:
it goes only to the admins from ADMIN_TELEGRAM_IDS.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import sqlite3
import tempfile
import sys
import zipfile
from contextlib import closing
from pathlib import Path

import httpx
from sqlalchemy import create_engine, delete, insert, inspect, select, text
from sqlalchemy.orm import Session

from . import core
from .config import settings as env

KEEP = 7                          # archives kept on the server
TELEGRAM_LIMIT = 49 * 1024 * 1024  # bots may send files up to 50 MB


def backup_dir() -> Path:
    d = env.data_dir / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _tables():
    from . import models  # noqa: F401 — registers tables
    from .db import Base
    return Base.metadata.sorted_tables


def dump(db: Session) -> dict:
    """Export the current schema through the shop's standard snapshot reader."""
    return {table.name: [dict(row) for row in db.execute(select(table)).mappings()]
            for table in _tables()}


def _dump_before_upgrade(db: Session) -> dict:
    """Read only the columns available before the upcoming migrations."""
    out = {}
    inspector = inspect(db.connection())
    present = set(inspector.get_table_names())
    for table in _tables():
        if table.name not in present:
            continue
        names = {col["name"] for col in inspector.get_columns(table.name)}
        # Use typed columns so that SQLite booleans can also be restored on PostgreSQL.
        statement = select(*(col for col in table.columns if col.name in names))
        out[table.name] = [dict(r) for r in db.execute(statement).mappings()]
    return out


def _sqlite_path() -> Path | None:
    url = env.database_url
    if not url.startswith("sqlite:///"):
        return None
    if url == "sqlite:///:memory:":
        return None
    return Path(url[len("sqlite:///"):])


def _sqlite_copy(src: Path, dest: Path) -> None:
    """Use a private per-run snapshot, including committed WAL data."""
    if not src.is_file():
        raise FileNotFoundError("SQLite database is missing; backup aborted")
    with closing(sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True)) as a, closing(sqlite3.connect(str(dest))) as b:
        a.backup(b)
        if b.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite snapshot quick_check failed")


def _read_snapshot(db: Session, directory: Path, *, installed_schema: bool = False) -> tuple[dict, Path | None]:
    """Read all tables from one committed snapshot, not from changing live rows.

    SQLite's portable JSON and raw DB file always describe the same snapshot.
    PostgreSQL uses a separate repeatable-read transaction for the portable dump.
    """
    export = _dump_before_upgrade if installed_schema else dump
    sqlite_file = _sqlite_path()
    if sqlite_file is not None:
        snapshot = directory / "snapshot.db"
        _sqlite_copy(sqlite_file, snapshot)
        engine = create_engine(f"sqlite:///{snapshot}")
        try:
            with Session(engine) as reader:
                return export(reader), snapshot
        finally:
            engine.dispose()
    bind = db.get_bind()
    if bind.dialect.name == "postgresql":
        engine = getattr(bind, "engine", bind)
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            with Session(conn) as reader:
                return export(reader), None
    # An in-memory test database has no file to snapshot.
    return export(db), None


def _publish(db: Session, *, before_upgrade: bool = False) -> tuple[Path, int]:
    """Write an archive without writing to the source database."""
    from .main import VERSION
    from .models import now
    import uuid
    folder = backup_dir()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    suffix = "-before-upgrade" if before_upgrade else ""
    path = folder / f"backup-{stamp}-{uuid.uuid4().hex[:8]}{suffix}.zip"
    # The private directory also avoids same-second collisions between scheduled,
    # manual and pre-update backups. Partial archives never appear in listing().
    with tempfile.TemporaryDirectory(prefix=".backup-", dir=folder) as temp:
        working = Path(temp)
        tables, sqlite_snapshot = _read_snapshot(db, working, installed_schema=before_upgrade)
        created = now()
        users = tables.get("users", [])
        settings = {row["key"]: row["value"] for row in tables.get("settings", [])}
        meta = {"created_at": created, "version": VERSION,
                "brand": settings.get("brand_name", core.default_for("brand_name")),
                "users": len(users), "active": sum((row.get("expires_at") or 0) > created for row in users),
                "database": "sqlite" if env.database_url.startswith("sqlite") else "postgresql",
                "format": 3, "tables": {name: len(rows) for name, rows in tables.items()}}
        if before_upgrade:
            meta["purpose"] = "before_upgrade"
        pending = working / "archive.zip"
        with zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("db.json", json.dumps({"tables": tables}, ensure_ascii=False, default=str))
            if sqlite_snapshot is not None:
                z.write(sqlite_snapshot, "vpn.db")
            brand = env.data_dir / "brand"
            if brand.is_dir():
                for f in brand.iterdir():
                    if f.is_file():
                        z.write(f, f"brand/{f.name}")
            meta["members"] = sorted(z.namelist())
            z.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=1))
        # Avoid keeping two full copies of the database during verification.
        del users, tables, settings
        # Check all archived members' CRCs before the filename becomes visible.
        with zipfile.ZipFile(pending) as z:
            _archive_data(z)
        os.chmod(pending, 0o600)
        with pending.open("rb") as f:
            os.fsync(f.fileno())
        os.replace(pending, path)
    return path, created


def before_upgrade(engine) -> Path | None:
    """Protect the first upgrade even when the *old* installer skipped its backup."""
    from . import migrate
    if not migrate.changes_pending(engine):
        return None
    with Session(engine) as reader:
        path, _ = _publish(reader, before_upgrade=True)
    core.log.info("Verified pre-upgrade database backup: %s", path.name)
    return path


def make(db: Session) -> Path:
    """Publish a complete, validated archive atomically; retain older good copies on failure."""
    path, created = _publish(db)
    folder = path.parent
    for old in sorted(folder.glob("backup-*.zip"))[:-KEEP]:
        old.unlink(missing_ok=True)
    core.put(db, "backup_last", str(created))
    core.audit(db, "Backup made", "system", f"{path.name}, {path.stat().st_size // 1024} KB")
    return path


def listing() -> list[dict]:
    items = []
    for path in sorted(backup_dir().glob("backup-*.zip"), reverse=True):
        try:
            info = path.stat()
        except FileNotFoundError:
            continue  # another successful backup may have pruned the oldest
        items.append({"name": path.name, "size": info.st_size, "at": int(info.st_mtime)})
    return items


def file_of(name: str) -> Path | None:
    p = backup_dir() / name
    return p if name.startswith("backup-") and name.endswith(".zip") and "/" not in name \
        and p.is_file() else None


# ---------------------------------------------------------------------------
#  To Telegram
# ---------------------------------------------------------------------------
def send(db: Session, path: Path, chat_ids: list[int] | None = None) -> int:
    """Send the archive to the admins. Returns how many got it."""
    from . import notify
    from .models import now
    with zipfile.ZipFile(path) as z:
        meta = json.loads(z.read("meta.json"))
    lang = env.default_lang
    caption = core.t(lang, "backup_caption", brand=meta.get("brand", ""), users=meta.get("users", 0),
                     active=meta.get("active", 0),
                     date=dt.datetime.fromtimestamp(meta["created_at"]).strftime("%d.%m.%Y %H:%M"))
    targets = chat_ids if chat_ids is not None else sorted(env.admin_telegram_ids)
    # A missing bot token must never result in uploading a sensitive archive
    # to an unusable endpoint. Keep the local backup and report zero delivery.
    if not env.bot_token or not targets:
        if chat_ids is None:
            core.put(db, "backup_delivery_json", json.dumps({"name": path.name,
                     "at": now(), "sent": 0, "targets": len(targets), "state": "finished"}))
        return 0
    size = path.stat().st_size
    sent = 0
    if chat_ids is None:
        # If the process stops in the middle of a send, do not leave an old
        # success badge for the new archive or imply all deliveries failed.
        core.put(db, "backup_delivery_json", json.dumps({"name": path.name,
                 "at": now(), "sent": 0, "targets": len(targets), "state": "pending"}))
    for chat in targets:
        if size > TELEGRAM_LIMIT:
            try:
                notify.send(chat, core.t(lang, "backup_too_big", name=path.name,
                                         mb=round(size / 1024 / 1024)))
            except notify.Blocked:
                pass
            continue
        try:
            r = httpx.post(f"{notify.API_BASE}/bot{env.bot_token}/sendDocument", timeout=120,
                           data={"chat_id": str(chat), "caption": caption},
                           files={"document": (path.name, path.read_bytes(), "application/zip")})
            sent += 1 if r.json().get("ok") else 0
        except (httpx.HTTPError, ValueError):
            continue
    if chat_ids is None:
        # Creating a local archive and delivering it off-server are separate
        # outcomes; record the actual acknowledgement count, not recipient IDs.
        core.put(db, "backup_delivery_json", json.dumps({"name": path.name,
                 "at": now(), "sent": sent, "targets": len(targets), "state": "finished"}))
    return sent


def run_daily(db: Session) -> bool:
    """Called by the scheduler every few minutes; makes and sends the
    archive once a day at the chosen hour."""
    if core.get(db, "backup_enabled") != "1":
        return False
    hour = core.get_int(db, "backup_hour", 4)
    now_local = dt.datetime.now()
    if now_local.hour != hour:
        return False
    # A local copy made by the updater or CLI is not an off-server delivery.
    # Do not let it suppress the configured daily Telegram archive. Conversely,
    # never loop on an ambiguous or partially failed Telegram send.
    delivery = core.get_json(db, "backup_delivery_json", {})
    try:
        delivered_at = int(delivery.get("at") or 0) if isinstance(delivery, dict) else 0
    except (TypeError, ValueError):
        delivered_at = 0
    last_attempt = max(delivered_at, core.get_int(db, "backup_daily_attempted_at", 0))
    if last_attempt and dt.datetime.fromtimestamp(last_attempt).date() == now_local.date():
        return False
    path = make(db)
    core.put(db, "backup_daily_attempted_at", str(int(now_local.timestamp())))
    send(db, path)
    return True


# ---------------------------------------------------------------------------
#  Restore
# ---------------------------------------------------------------------------
def _archive_data(z: zipfile.ZipFile) -> tuple[dict, dict]:
    """Reject corrupt/truncated or incomplete backups before touching a live DB."""
    if z.testzip() is not None:
        raise ValueError("Backup ZIP failed integrity check")
    meta = json.loads(z.read("meta.json"))
    data = json.loads(z.read("db.json"))["tables"]
    if not isinstance(meta, dict) or not isinstance(data, dict):
        raise ValueError("Invalid backup format")
    essentials = {"users", "plans", "transactions", "settings"}
    if not essentials <= data.keys() or any(not isinstance(rows, list) or
            any(not isinstance(row, dict) for row in rows) for rows in data.values()):
        raise ValueError("Incomplete backup: essential tables are missing or invalid")
    version = meta.get("format", 1)
    if type(version) is not int or version not in (1, 2, 3):
        raise ValueError("Unsupported backup format")
    if version >= 2 and meta.get("users") != len(data["users"]):
        raise ValueError("Backup customer count does not match the snapshot")
    if version >= 3:
        counts = {name: len(rows) for name, rows in data.items()}
        members = [name for name in z.namelist() if name != "meta.json"]
        if meta.get("tables") != counts:
            raise ValueError("Backup table manifest does not match the snapshot")
        if (len(set(z.namelist())) != len(z.namelist()) or
                meta.get("members") != sorted(members)):
            raise ValueError("Backup file manifest does not match the archive")
    return meta, data


def verify_archive(archive: str | Path) -> dict:
    """Validate archive integrity and essential data, without restoring anything."""
    with zipfile.ZipFile(archive) as z:
        meta, data = _archive_data(z)
        return {"version": str(meta.get("version") or ""),
                "database": str(meta.get("database") or ""),
                "created_at": int(meta.get("created_at") or 0), "users": len(data["users"]),
                "orders": len(data["transactions"]), "format": int(meta.get("format") or 1)}


def restore(archive: str, force: bool = False) -> dict:
    """Load an archive into the database of this install (DATABASE_URL).
    Refuses to overwrite a database that already has customers unless
    force is given. Native sessions and pending logins are deliberately
    reset: an older snapshot must not revive a revoked token or confirmation.
    A database move, unlike a restore, preserves this state (app/dbmove.py).
    """
    from . import db as dbmod
    from . import migrate
    from .models import User
    # Validate the file before creating or modifying the target database.
    with zipfile.ZipFile(archive) as z:
        _, data = _archive_data(z)
        brand = [n for n in z.namelist() if n.startswith("brand/") and not n.endswith("/")]
        files = {n: z.read(n) for n in brand}
    dbmod.init_engine()
    dbmod.create_all()
    migrate.run(dbmod.engine)
    session = dbmod.SessionLocal()
    try:
        if session.query(User).count() and not force:
            raise SystemExit("this database already has customers; add --force to replace them")
        tables = _tables()
        with dbmod.engine.begin() as conn:
            for table in reversed(tables):
                conn.execute(delete(table))
            counts = {}
            for table in tables:
                # All current rows were deleted in reverse foreign-key order
                # above. Never import stale native auth state from a snapshot:
                # a session may have been signed out or a proof consumed since.
                rows = [] if table.name in {
                    "mobile_logins", "mobile_sessions", "mobile_refresh_tokens", "mobile_rate_limits",
                } else (data.get(table.name) or [])
                cols = {c.name for c in table.columns}
                rows = [{k: v for k, v in r.items() if k in cols} for r in rows]
                if rows:
                    conn.execute(insert(table), rows)
                counts[table.name] = len(rows)
            if dbmod.engine.dialect.name == "postgresql":
                for table in tables:
                    pk = [c for c in table.primary_key.columns if c.autoincrement is not False
                          and str(c.type).upper().startswith(("INTEGER", "BIGINT"))]
                    if len(pk) == 1:
                        conn.execute(text(
                            f"SELECT setval(pg_get_serial_sequence('{table.name}', '{pk[0].name}'), "
                            f"COALESCE((SELECT MAX({pk[0].name}) FROM \"{table.name}\"), 0) + 1, false)"))
        from . import nalog
        held = nalog.recover_after_restore(session)
        if held:
            print(f"receipts to check by hand in «Мой налог»: {held}")
    finally:
        session.close()
    brand_dir = env.data_dir / "brand"
    brand_dir.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (brand_dir / Path(name).name).write_bytes(content)
    return counts


def _main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "restore":
        counts = restore(argv[1], force="--force" in argv)
        print("restored:", ", ".join(f"{k} {v}" for k, v in counts.items() if v))
        return 0
    if len(argv) == 2 and argv[0] == "verify":
        print(json.dumps(verify_archive(argv[1]), ensure_ascii=False))
        return 0
    if argv and argv[0] == "make":
        from . import db as dbmod
        dbmod.init_engine()
        s = dbmod.SessionLocal()
        try:
            print(make(s))
        finally:
            s.close()
        return 0
    print("usage: python -m app.backup make | verify <archive.zip> | restore <archive.zip> [--force]")
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))


__all__ = ["make", "send", "listing", "file_of", "run_daily", "restore", "io"]
