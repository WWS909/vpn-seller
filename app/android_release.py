"""Owner-activated distribution of an already signed Android APK.

Telegram supplies document metadata via the authenticated webhook. We never
fetch, unpack, execute or sign it, and we never infer that it is signed. The
owner is responsible for providing an original correctly signed release.
"""
from __future__ import annotations

import ipaddress
import json
import re
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import core, mobile_auth, notify
from .config import settings as env

KEY = "android_release_json"
MAX_APK = 50 * 1024 * 1024
START = "android_app"


def clean_version(value: str) -> str:
    value = str(value or "").strip()
    if not re.fullmatch(r"[0-9][0-9A-Za-z._+-]{0,31}", value):
        raise ValueError("Specify the APK version (e.g. 0.8.0)")
    return value


def clean_url(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    try:
        u = urlsplit(value)
        host = u.hostname or ""
        if (len(value) > 1024 or any(ord(c) < 33 or ord(c) > 126 for c in value) or "\\" in value
                or u.scheme != "https" or u.username is not None or u.password is not None
                or u.port not in (None, 443) or u.query or u.fragment or not u.path.lower().endswith(".apk")
                or not re.fullmatch(r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+(?:[A-Za-z]{2,63}|xn--[A-Za-z0-9-]{1,59})", host)
                or host.endswith((".local", ".localhost", ".internal", ".home", ".lan"))):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Use a public HTTPS .apk URL on your official release site, without credentials or query parameters") from exc
    return value


def _bot_id() -> str:
    return str(env.bot_token or "").split(":", 1)[0] if env.bot_token else ""


def _document(doc: dict) -> dict:
    name = str(doc.get("file_name") or "")
    fid = str(doc.get("file_id") or "")
    size = doc.get("file_size")
    mime = str(doc.get("mime_type") or "")
    if (not _bot_id() or len(name) > 128 or not name.lower().endswith(".apk")
            or any(ord(c) < 32 or c in "/\\" for c in name)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", fid)
            or type(size) is not int or not 0 < size <= MAX_APK
            or mime not in ("", "application/vnd.android.package-archive", "application/octet-stream", "application/zip")):
        raise ValueError("Send the original signed APK as a document (up to 50 MiB)")
    return {"file_id": fid, "name": name, "size": size, "bot_id": _bot_id(), "mime_type": mime}


def release(db: Session) -> dict:
    raw = core.get_json(db, KEY, {})
    if not isinstance(raw, dict):
        return {}
    try:
        version = clean_version(raw.get("version", ""))
        url = clean_url(raw.get("url", ""))
    except ValueError:
        return {}
    file = {}
    if raw.get("bot_id") and raw["bot_id"] == _bot_id():
        try:
            file = _document({"file_name": raw.get("name"), "file_id": raw.get("file_id"),
                              "file_size": raw.get("size"), "mime_type": raw.get("mime_type")})
        except ValueError:
            pass
    return {"version": version, "url": url, **file} if url or file else {}


def _public(row: dict) -> dict | None:
    if not row:
        return None
    bot = notify.cached_username()
    link = f"https://t.me/{bot}?start={START}" if row.get("file_id") and re.fullmatch(r"[A-Za-z0-9_]{5,32}", bot) else ""
    if not (link or row.get("url")):
        return None
    return {"version": row["version"], "url": row.get("url", ""), "telegram": link,
            "size": row.get("size", 0)}


def public(db: Session) -> dict | None:
    return _public(release(db))


def status(db: Session) -> dict:
    """Owner-visible configuration status, not a signature or delivery test."""
    row = release(db)
    visible = _public(row) or {}
    raw = core.get_json(db, KEY, {})
    if row.get("file_id"):
        state = "ready" if visible.get("telegram") else "waiting_identity"
    elif isinstance(raw, dict) and raw.get("file_id"):
        state = "needs_reupload"
    else:
        state = "not_configured"
    return {"version": row.get("version", ""), "url": row.get("url", ""),
            "file": row.get("name", ""), "size": row.get("size", 0),
            "telegram_state": state, "telegram_url": visible.get("telegram", ""),
            "mini_app": bool(visible)}


def set_url(db: Session, version: str, url: str, actor: str) -> dict:
    url = clean_url(url)
    old = release(db)
    if not url and not old.get("file_id"):
        return disable(db, actor)
    version = clean_version(version)
    # Never carry a stale APK into a release announced as another version.
    row = {**(old if old.get("version") == version else {}), "version": version, "url": url}
    if not (row.get("file_id") or url):
        raise ValueError("Add an APK or an official HTTPS download URL")
    core.put(db, KEY, json.dumps(row))
    core.audit(db, "Android release published", actor, version)
    return status(db)


def set_document(db: Session, version: str, doc: dict, actor: str) -> dict:
    version = clean_version(version)
    file = _document(doc)
    old = release(db)
    row = {"version": version, "url": old.get("url", "") if old.get("version") == version else "", **file}
    core.put(db, KEY, json.dumps(row))
    core.audit(db, "Android release published", actor, version)
    return status(db)


def disable(db: Session, actor: str) -> dict:
    core.put(db, KEY, "{}")
    core.audit(db, "Android release disabled", actor, "")
    return status(db)


def _ru(sender: dict) -> bool:
    return core.lang_of(sender.get("language_code")) == "ru"


def row_button(db: Session, lang: str) -> list[dict]:
    row = release(db)
    return [{"text": "Скачать Android" if lang == "ru" else "Download Android", "callback_data": "android:download"}] if row else []


def _note(db: Session, uid: int, ru: bool, text: str, **extra):
    return notify.call("sendMessage", {"chat_id": uid, "text": text, **extra})


def deliver(db: Session, sender: dict) -> None:
    uid = sender["id"]
    ru = _ru(sender)
    try:
        mobile_auth.rate_limit(db, "apk:all", "all", 120)
    except HTTPException:
        return  # Do not keep sending during a large request burst.
    try:
        mobile_auth.rate_limit(db, "apk:recipient", str(uid), 3)
    except HTTPException:
        _note(db, uid, ru, "Повторите через минуту." if ru else "Try again in a minute.")
        return
    row = release(db)
    if not row:
        _note(db, uid, ru, "Приложение пока недоступно для скачивания." if ru else "The app is not available for download yet.")
        return
    caption = (f"Android · {row['version']}\nИспользуйте только оригинальный подписанный APK владельца сервиса." if ru else
               f"Android · {row['version']}\nUse only the original signed APK from the service owner.")
    if row.get("file_id"):
        result = notify.call("sendDocument", {"chat_id": uid, "document": row["file_id"], "caption": caption})
        if result.get("ok"):
            return
    if row.get("url"):
        _note(db, uid, ru, caption, reply_markup={"inline_keyboard": [[{"text": "Скачать APK" if ru else "Download APK", "url": row["url"]}]]})
    else:
        _note(db, uid, ru, "Файл временно недоступен. Обратитесь в поддержку." if ru else "The file is unavailable. Contact support.")


def _private(sender: dict, message: dict) -> bool:
    uid = sender.get("id")
    chat = message.get("chat") or {}
    return type(uid) is int and uid > 0 and not sender.get("is_bot") and chat.get("type") == "private" and chat.get("id") == uid


def handle(db: Session, msg: dict) -> bool:
    # A bare APK is never activated: require an explicit owner command.
    cmd = str(msg.get("caption") or msg.get("text") or "").strip().split(maxsplit=2)
    if not cmd:
        return False
    name = cmd[0].split("@", 1)[0]
    public_command = name == "/android_app" or (name == "/start" and len(cmd) == 2 and cmd[1] == START)
    if not public_command and name not in ("/apk_publish", "/apk_off"):
        return False
    sender = msg.get("from") or {}
    if not _private(sender, msg):
        return True
    if public_command:
        deliver(db, sender)
        return True
    uid = sender["id"]
    ru = _ru(sender)
    if uid not in env.admin_telegram_ids:
        return True
    if name == "/apk_off" and len(cmd) == 1:
        disable(db, f"tg:{uid}")
        result = "Скачивание отключено." if ru else "Download disabled."
    elif name == "/apk_publish" and len(cmd) >= 2:
        try:
            if msg.get("document") and len(cmd) == 2:
                set_document(db, cmd[1], msg["document"], f"tg:{uid}")
            elif len(cmd) == 3 and not msg.get("document") and cmd[2]:
                set_url(db, cmd[1], cmd[2], f"tg:{uid}")
            else:
                raise ValueError
            result = "Версия активирована. Проверьте /android_app. Подпись файла не проверяется ботом." if ru else "Release activated. Check /android_app. The bot does not verify its signature."
        except ValueError:
            result = "Не удалось активировать APK. Пришлите подписанный .apk (до 50 МиБ) с подписью /apk_publish 0.8.0 или /apk_publish 0.8.0 https://ваш-сайт/app.apk." if ru else "Invalid APK release. Send a signed .apk (up to 50 MiB) with caption /apk_publish 0.8.0 or /apk_publish 0.8.0 https://your-site/app.apk."
    else:
        result = "Пришлите подписанный APK с подписью /apk_publish 0.8.0. /apk_off — отключить." if ru else "Send a signed APK with caption /apk_publish 0.8.0. /apk_off disables downloads."
    _note(db, uid, ru, result)
    return True


def callback(db: Session, cq: dict) -> None:
    sender = cq.get("from") or {}
    msg = cq.get("message") or {}
    notify.call("answerCallbackQuery", {"callback_query_id": cq.get("id")})
    if cq.get("data") == "android:download" and _private(sender, msg):
        deliver(db, sender)
