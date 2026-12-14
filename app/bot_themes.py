"""Owner-only Telegram theme imports. Only declarative settings enter the DB."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import io
import json
import re
import secrets
import threading
import time
import zipfile
import zlib
from dataclasses import dataclass

import httpx
from fastapi import HTTPException

from . import botadmin, core, notify, team, theme
from .config import settings as env
from .models import Log, Setting
from .routers.admin_api import _checked_style, _style_choices

JSON_LIMIT = 32768
ZIP_LIMIT = 4 * 1024 * 1024
PNG_LIMIT = 1024 * 1024
MARK = "theme_header_png"
UNDO = "bot_theme_previous"
# Compatibility for the two pre-1.1 installer bundles. Only read a normalized
# PNG after a byte-for-byte match. The source files are never extracted.
LEGACY = frozenset(
    {
        "26fc898efceb59c16426e9cd2467408310f313fb26a6fd1a74c226f378b3bbb5",
        "49a20d8335bd6ed9e909b738d8875f7fc92fdc024631c1a976cecc2f0cb8db22",
    }
)
ISLAND = {
    "format": "vpn-seller-theme",
    "version": 1,
    "name": "Остров",
    "parts": {
        "layout": "flow",
        "home": "classic",
        "preset": "sunset",
        "mode": "auto",
        "art": "none",
        "top": "auto",
        "font": "golos",
        "icons": "regular",
        "cards": "solid",
        "backdrop": "plain",
        "navbar": "auto",
        "buttons": "auto",
        "motion": "lively",
        "enter": "rise",
        "splash": "0",
        "effect": "none",
        "splashKind": "island",
    },
}
KEYS = {k: k for k in _style_choices()}
KEYS.update(
    preset="theme_preset",
    mode="theme_mode",
    surface="theme_surface",
    accent="theme_accent",
    fontCustom="font_custom",
    topColor="top_color",
    homeLocations="home_locations",
    homeShortcuts="home_shortcuts",
    splashKind="splash_kind",
    splash_color="splash_color",
)
SCOPE = frozenset(KEYS.values()) | {MARK}
TTL = 600


@dataclass(frozen=True)
class Draft:
    key: str
    expires: float
    before: str
    changes: dict
    title: str


# One expiring preview per owner. Restarts invalidate pending confirmations.
_drafts: dict[int, Draft] = {}
_guard = threading.RLock()


def _owner(sender, msg):
    chat = msg.get("chat") or {}
    uid = sender.get("id")
    return (
        type(uid) is int
        and uid > 0
        and not sender.get("is_bot")
        and chat.get("type") == "private"
        and chat.get("id") == uid
        and team.is_owner_tg(uid)
    )


def _state(db, lock=False):
    q = db.query(Setting.key, Setting.value).filter(Setting.key.in_(SCOPE))
    if lock:
        q = q.order_by(Setting.key).with_for_update()
    rows = dict(q.all())
    return {k: rows.get(k, core.default_for(k)) for k in SCOPE}


def _digest(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def _undo(db, state):
    try:
        record = json.loads(core.get(db, UNDO) or "{}")
        old = record["old"]
        if (
            record["after"] == _digest(state)
            and isinstance(old, dict)
            and old
            and old.keys() <= SCOPE
            and all(isinstance(v, str) for v in old.values())
        ):
            return old
    except (KeyError, TypeError, ValueError, RecursionError):
        pass
    return None


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Поля JSON не должны повторяться.")
    return obj


def _entry(archive, name, limit):
    info = archive.getinfo(name)
    if (
        info.orig_filename != name
        or info.flag_bits & 1
        or info.file_size > limit
        or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
        or (info.external_attr >> 16) & 0o170000 not in (0, 0o100000)
    ):
        raise ValueError("Проверьте размер, имена файлов и способ сжатия ZIP.")
    with archive.open(info) as stream:
        data = stream.read(limit + 1)
    if not data or len(data) != info.file_size:
        raise ValueError("Пустой или повреждённый файл в архиве.")
    return data


def _png(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Для логотипа нужен PNG.")
    try:
        return theme._normalize(data)
    except (ValueError, SyntaxError, OSError, OverflowError):
        raise ValueError("Нужен статичный PNG до 2048 × 2048 пикселей.") from None


def _legacy_light(png):
    # Legacy clients used the red channel as the alpha mask on light surfaces.
    from PIL import Image

    with Image.open(io.BytesIO(png)) as im:
        red, green, blue, _ = im.convert("RGBA").split()
        out = io.BytesIO()
        Image.merge("RGBA", (Image.new("L", im.size, 255), green, blue, red)).save(out, "PNG")
        return out.getvalue()


def _bundle(data):
    if len(data) > ZIP_LIMIT:
        raise ValueError("Максимальный размер ZIP — 4 МБ.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            files = z.namelist()
            if hashlib.sha256(data).hexdigest() in LEGACY:
                (name,) = [p for p in files if p.startswith("files/web/") and p.endswith(".png")]
                logo = _png(_entry(z, name, PNG_LIMIT))
                return json.dumps(ISLAND).encode(), {"dark": logo, "light": _legacy_light(logo)}
            names = set(files)
            if (
                len(files) != len(names)
                or "theme.json" not in names
                or not names <= {"theme.json", "logo.png", "logo-light.png"}
                or ("logo-light.png" in names and "logo.png" not in names)
            ):
                raise ValueError("В корне ZIP нужен theme.json. Можно добавить logo.png и logo-light.png.")
            raw = _entry(z, "theme.json", JSON_LIMIT)
            marks = {
                key: _png(_entry(z, file, PNG_LIMIT))
                for key, file in (("dark", "logo.png"), ("light", "logo-light.png"))
                if file in names
            }
            return raw, marks
    except ValueError:
        raise
    except (zipfile.BadZipFile, EOFError, OSError, RuntimeError, zlib.error, LookupError):
        raise ValueError("Не удалось прочитать ZIP. Проверьте архив и отключите шифрование.") from None


def parse(data, kind, state):
    if kind == "zip":
        raw, marks = _bundle(data)
        title, values = parse(raw, "json", state)
        if marks:
            mark = {k: base64.b64encode(v).decode("ascii") for k, v in marks.items()}
            mark["layout"] = values.get("layout", state["layout"])
            values[MARK] = json.dumps(mark)
        else:
            values[MARK] = ""
        return title, values
    if kind != "json" or not 0 < len(data) <= JSON_LIMIT:
        raise ValueError("Пришлите файл темы JSON до 32 КБ.")
    try:
        obj = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("Не удалось прочитать JSON. Проверьте кодировку UTF-8 и синтаксис.") from None
    if (
        not isinstance(obj, dict)
        or set(obj) != {"format", "version", "name", "parts"}
        or obj["format"] != "vpn-seller-theme"
        or type(obj["version"]) is not int
        or obj["version"] != 1
    ):
        raise ValueError("Нужен файл vpn-seller-theme версии 1 с полями name и parts.")
    name, diffs = obj["name"], obj["parts"]
    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name) > 64
        or re.search(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]", name)
    ):
        raise ValueError("Проверьте название темы. Допустимо от 1 до 64 символов.")
    if (
        not isinstance(diffs, dict)
        or not diffs
        or not diffs.keys() <= KEYS.keys()
        or any(not isinstance(v, str) or len(v) > 64 for v in diffs.values())
    ):
        raise ValueError("В parts разрешены только строковые поля оформления из редактора тем.")
    parts = {k: state[v] for k, v in KEYS.items()}
    previous = theme.PRESETS.get(parts["preset"])
    if previous:
        parts.update(accent=previous["accent"], surface=previous["surface"])
    parts.update(diffs)
    if "preset" not in diffs and {"accent", "surface"} & diffs.keys():
        parts["preset"] = "custom"
    preset = theme.PRESETS.get(parts["preset"])
    if preset:
        if ("accent" in diffs and diffs["accent"].upper() != preset["accent"].upper()) or (
            "surface" in diffs and diffs["surface"] != preset["surface"]
        ):
            parts["preset"] = "custom"
        else:
            parts.update(accent=preset["accent"], surface=preset["surface"])
    if parts["top"] == "custom" and not parts["topColor"]:
        raise ValueError("Для верхней панели укажите topColor в формате #RRGGBB.")
    if parts["font"] == "custom" and not parts["fontCustom"].strip():
        raise ValueError("Добавьте название шрифта в fontCustom.")
    if parts["fontCustom"] and not theme.CUSTOM_FONT.fullmatch(parts["fontCustom"]):
        raise ValueError("Проверьте название шрифта.")
    try:
        _checked_style(parts)
    except HTTPException:
        raise ValueError("Проверьте цвета, шрифт и допустимые значения параметров в редакторе тем.") from None
    changed = diffs.keys() | (
        {"preset", "surface", "accent"} if {"preset", "surface", "accent"} & diffs.keys() else set()
    )
    values = {KEYS[k]: parts[k] for k in changed}
    if "layout" in values and values["layout"] != state["layout"]:
        values[MARK] = ""
    return name.strip(), values


def download(doc, limit):
    if not doc.get("file_id"):
        raise ValueError("Отправьте файл ещё раз как документ.")
    fail_size = "Файл слишком большой. Допустимо до 32 КБ для JSON и до 4 МБ для ZIP."
    size = doc.get("file_size")
    if size is not None and (type(size) is not int or not 0 < size <= limit):
        raise ValueError(fail_size)
    try:
        reply = notify.call("getFile", {"file_id": doc["file_id"]}, timeout=6)
        info = reply.get("result") if reply.get("ok") else None
        path = (info or {}).get("file_path", "")
        if not re.fullmatch(r"(?:[A-Za-z0-9_-]+/)+[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*", path):
            raise RuntimeError
        if not 0 < info.get("file_size", 1) <= limit:
            raise OverflowError
        url = f"{notify.API_BASE}/file/bot{env.bot_token}/{path}"
        buf = bytearray()
        until = time.monotonic() + 12
        with httpx.stream(
            "GET", url, timeout=6, follow_redirects=False, trust_env=False, headers={"Accept-Encoding": "identity"}
        ) as resp:
            if resp.status_code != 200 or resp.headers.get("content-encoding", "identity") != "identity":
                raise RuntimeError
            if int(resp.headers.get("content-length", "0")) > limit:
                raise OverflowError
            for chunk in resp.iter_raw(chunk_size=8192):
                if time.monotonic() > until:
                    raise TimeoutError
                if len(chunk) + len(buf) > limit:
                    raise OverflowError
                buf.extend(chunk)
        if not buf or (size is not None and len(buf) != size):
            raise RuntimeError
        return bytes(buf)
    except OverflowError:
        raise ValueError(fail_size) from None
    except (httpx.HTTPError, RuntimeError, ValueError, TypeError, AttributeError, OSError):
        # Bot API errors, including request URLs, must never reach the chat or audit log.
        raise ValueError("Не удалось получить файл из Telegram. Пришлите его ещё раз.") from None


def _menu(db, lang):
    ru = lang == "ru"
    state = _state(db)
    rows = [[("Примерить «Остров»" if ru else "Preview Island", "a:theme:island")]]
    if state[MARK]:
        rows.append([("Использовать логотип магазина" if ru else "Use shop logo", "a:theme:unmark")])
    if _undo(db, state):
        rows.append([("↶ Вернуть предыдущую тему" if ru else "↶ Restore previous theme", "a:theme:undo")])
    rows.append([("Скачать образец JSON" if ru else "Download sample JSON", "a:theme:sample")])
    rows.append([("‹ Управление" if ru else "‹ Admin menu", "a:menu")])
    if not ru:
        return (
            "<b>Mini app themes</b>\n\nSend a <b>JSON</b> file (32 KB max) or a <b>ZIP</b> (4 MB max). "
            "Put <code>theme.json</code> at the root of the ZIP. Optionally include <code>logo.png</code> "
            "and <code>logo-light.png</code> for light mode.\n\nPreview first, then confirm to publish.",
            rows,
        )
    return (
        "<b>Оформление мини-приложения</b>\n\n"
        "Пришлите файл темы <b>JSON</b> до 32 КБ или <b>ZIP</b> до 4 МБ. "
        "В корне ZIP нужен <code>theme.json</code>. По желанию добавьте <code>logo.png</code> "
        "и <code>logo-light.png</code> для светлого режима.\n\n"
        "Сначала вы увидите пример. Тема изменится только после подтверждения.",
        rows,
    )


def command(db, msg):
    if _owner(msg.get("from") or {}, msg):
        botadmin._send(msg["chat"]["id"], *_menu(db, botadmin._lang(msg["from"])))


def _stage(uid, state, title, values, lang):
    ru = lang == "ru"
    changes = {k: v for k, v in values.items() if state[k] != v}
    draft = Draft(secrets.token_urlsafe(20), time.monotonic() + TTL, _digest(state), changes, title)
    _drafts[uid] = draft
    rows = []
    if env.https:
        rows.append(
            [
                (
                    "Посмотреть в мини-приложении" if ru else "Preview in the mini app",
                    "app:" + notify.app_url(f"preview=1&theme_preview={draft.key}&lang={lang}"),
                )
            ]
        )
    text = f"<b>{html.escape(title)}</b>\n\n"
    if changes:
        text += (
            "Если применить тему, её увидят все клиенты при следующем открытии."
            if ru
            else "Publishing changes the look for all customers next time they open the app."
        )
        rows.append([("Применить для всех" if ru else "Publish for everyone", "a:theme:apply:" + draft.key)])
    else:
        text += (
            "Эта тема уже активна. Можно открыть её на примере."
            if ru
            else "This theme is already active. You can preview it with demo data."
        )
    text += "\n\n"
    if env.https:
        text += (
            "Предпросмотр на демоданных действует 10 минут." if ru else "The demo preview expires in 10 minutes."
        )
    else:
        text += "Для предпросмотра нужен HTTPS." if ru else "Preview requires HTTPS."
    cancel = ("Отмена" if ru else "Cancel") if changes else ("Закрыть" if ru else "Close")
    rows.append([(cancel, "a:theme:cancel:" + draft.key)])
    return text, rows


def document(db, msg):
    doc = msg.get("document") or {}
    sender = msg.get("from") or {}
    if not doc or not _owner(sender, msg):
        return False
    reply = (msg.get("reply_to_message") or {}).get("message_id")
    if reply:
        from . import support

        if support.find_by_ref(db, sender["id"], reply):
            return False
    lang = botadmin._lang(sender)
    ru = lang == "ru"
    kind = str(doc.get("file_name") or "").lower().rpartition(".")[2]
    if kind in {"html", "htm", "css", "js", "jsonc", "json5", "rar", "7z"}:
        botadmin._send(
            sender["id"],
            "Для своей темы нужен JSON из VPN Seller. Скачайте образец через /theme."
            if ru
            else "Send a VPN Seller JSON file. Download a sample with /theme.",
        )
        return True
    if kind not in {"json", "zip"}:
        return False
    uid = sender["id"]
    try:
        data = download(doc, JSON_LIMIT if kind == "json" else ZIP_LIMIT)
        state = _state(db)
        title, values = parse(data, kind, state)
        with _guard:
            screen = _stage(uid, state, title, values, lang)
    except ValueError as exc:
        if not ru:
            botadmin._send(
                uid,
                "Could not load the theme. Check the file type, size and contents. Download an example with /theme.",
            )
            return True
        screen = (
            "<b>Тема не загружена</b>\n" + html.escape(str(exc)),
            [[("К темам" if ru else "Themes", "a:theme")]],
        )
    botadmin._send(uid, *screen)
    return True


def preview(db, key):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{27}", key):
        return None
    with _guard:
        for uid, draft in list(_drafts.items()):
            if draft.expires <= time.monotonic():
                _drafts.pop(uid, None)
            elif hmac.compare_digest(draft.key, key) and team.is_owner_tg(uid):
                state = _state(db)
                if _digest(state) == draft.before:
                    return {**state, **draft.changes}
    return None


def _action(db, uid, data, lang):
    ru = lang == "ru"
    if data == "a:theme":
        return _menu(db, lang)
    if data in ("a:theme:island", "a:theme:unmark", "a:theme:undo"):
        state = _state(db)
        if data.endswith(":undo"):
            old = _undo(db, state)
            if old:
                return _stage(uid, state, "Предыдущее оформление" if ru else "Previous theme", old, lang)
        elif data.endswith(":unmark"):
            return _stage(uid, state, "Логотип магазина" if ru else "Shop logo", {MARK: ""}, lang)
        else:
            title, values = parse(json.dumps(ISLAND).encode(), "json", state)
            return _stage(uid, state, title if ru else "Island", values, lang)
    back = [[("К темам" if ru else "Themes", "a:theme")]]
    stale = (
        "Этот просмотр уже закрыт или настройки изменились. Выберите тему заново."
        if ru
        else "This preview expired or settings changed. Choose the theme again.",
        back,
    )
    match = re.fullmatch(r"a:theme:(apply|cancel):([A-Za-z0-9_-]{27})", data)
    draft = _drafts.get(uid)
    if not match or not draft or not hmac.compare_digest(draft.key, match[2]):
        return stale
    _drafts.pop(uid)
    if draft.expires <= time.monotonic():
        return stale
    if match[1] == "cancel" or not draft.changes:
        return (
            "Просмотр закрыт. Оформление магазина осталось прежним."
            if ru
            else "Preview closed. Shop settings are unchanged.",
            back,
        )
    state = _state(db, lock=True)
    if _digest(state) != draft.before:
        db.rollback()
        return stale
    undo = {"old": {k: state[k] for k in draft.changes}, "after": _digest({**state, **draft.changes})}
    db.add(
        Log(
            action="Bot theme",
            actor=f"tg:{uid}",
            details=f"applied {len(draft.changes)} visual settings",
            level="info",
        )
    )
    core.put_many(db, {**draft.changes, UNDO: json.dumps(undo)})
    _drafts.clear()
    rows = [[("↶ Вернуть предыдущую тему" if ru else "↶ Restore previous theme", "a:theme:undo")], *back]
    if env.https:
        rows.insert(0, [("Открыть магазин" if ru else "Open shop", "app:" + notify.app_url())])
    if not ru:
        return (f"<b>Published · {html.escape(draft.title)}</b>\nReopen the mini app to see your changes.", rows)
    return (
        f"<b>Готово · {html.escape(draft.title)}</b>\n"
        "Закройте мини-приложение и откройте заново, чтобы увидеть изменения.",
        rows,
    )


def _send_sample(uid, lang):
    ru = lang == "ru"
    data = json.dumps(ISLAND, indent=2, ensure_ascii=False).encode()
    try:
        result = httpx.post(
            f"{notify.API_BASE}/bot{env.bot_token}/sendDocument",
            data={
                "chat_id": str(uid),
                "caption": "Отредактируйте копию сами или с ИИ и отправьте сюда файлом. После подтверждения настройки попадут в редактор темы."
                if ru
                else "Edit the sample yourself or with AI and send it back as a file. Confirm to apply it in the theme editor.",
            },
            files={"document": ("island.json", data, "application/json")},
            timeout=10,
            follow_redirects=False,
            trust_env=False,
        )
        if result.status_code == 200 and result.json().get("ok"):
            return
    except (httpx.HTTPError, ValueError, AttributeError):
        core.log.warning("Could not send theme sample")
    botadmin._send(
        uid,
        "Не удалось отправить образец. Попробуйте ещё раз через /theme."
        if ru
        else "Could not send the sample. Try /theme again.",
    )


def callback(db, cq):
    sender, msg = cq.get("from") or {}, cq.get("message") or {}
    notify.call("answerCallbackQuery", {"callback_query_id": cq.get("id")}, timeout=4)
    if not _owner(sender, msg) or not msg.get("message_id"):
        return
    lang = botadmin._lang(sender)
    if cq.get("data") == "a:theme:sample":
        _send_sample(sender["id"], lang)
        return
    with _guard:
        screen = _action(db, sender["id"], str(cq.get("data", "")), lang)
    botadmin._edit(sender["id"], msg["message_id"], *screen)
