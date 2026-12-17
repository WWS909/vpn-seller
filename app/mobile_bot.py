"""Explicit native login consent through the existing Telegram webhook only."""

from __future__ import annotations

import html
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import mobile_auth, notify
from .models import User


def _private(sender: dict, message: dict) -> bool:
    chat = message.get("chat") or {}
    uid = sender.get("id")
    return (isinstance(uid, int) and not isinstance(uid, bool) and 0 < uid < 2**63
            and not sender.get("is_bot") and chat.get("type") == "private" and chat.get("id") == uid)


def _budget(db: Session, scope: str, tg_id: int, limit: int) -> None:
    # A shared budget also bounds the storage/maintenance cost of many accounts.
    mobile_auth.rate_limit(db, "bot:all", "all", 1200)
    mobile_auth.rate_limit(db, scope, str(tg_id), limit)


def start(db: Session, message: dict) -> bool:
    parts = str(message.get("text") or "").strip().split(maxsplit=1)
    if (len(parts) != 2 or parts[0].split("@", 1)[0] != "/start"
            or not parts[1].startswith(mobile_auth.START_PREFIX)):
        return False
    sender = message.get("from") or {}
    if not _private(sender, message):
        return True
    login_id = parts[1][len(mobile_auth.START_PREFIX):]
    lang = "ru" if str(sender.get("language_code") or "ru").startswith("ru") else "en"
    try:
        mobile_auth.ensure_enabled()
        _budget(db, "bot-open", sender["id"], 6)
        row = mobile_auth.open_login(db, login_id, sender)
    except HTTPException:
        row = None
    if row is None:
        text = ("Запрос недоступен или истёк. Начните новый вход в FURAI на Android."
                if lang == "ru" else "This request is unavailable or expired. Start a new login in FURAI on Android.")
        notify.call("sendMessage", {"chat_id": sender["id"], "text": text})
        return True
    name = html.escape(row.device_name)
    code = row.verification_code
    if lang == "ru":
        text = (f"<b>Вход в FURAI для Android</b>\nУстройство: {name}\n"
                f"Код для сравнения: <code>{code}</code>\n\n"
                "Сравните код с кодом на экране Android. Подтверждайте только вход, который начали сами. "
                "Если ссылку прислал кто-то другой или коды различаются, нажмите «Отклонить».\n\n"
                "Приложение получит доступ к вашему профилю и VPN-подписке. "
                "Запрос действует 5 минут с начала входа.")
        yes, no = "Подтвердить вход", "Отклонить"
    else:
        text = (f"<b>Sign in to FURAI for Android</b>\nDevice: {name}\n"
                f"Matching code: <code>{code}</code>\n\n"
                "Compare this code with the Android screen. Approve only a login you started yourself. "
                "If someone sent you this link or the codes differ, tap Deny.\n\n"
                "The app will access your profile and VPN subscription. "
                "The request expires 5 minutes after it was started.")
        yes, no = "Approve login", "Deny"
    notify.call("sendMessage", {"chat_id": sender["id"], "text": text, "parse_mode": "HTML",
                                "protect_content": True,
                                "reply_markup": {"inline_keyboard": [[
                                    {"text": yes, "callback_data": f"fma:ok:{login_id}"},
                                    {"text": no, "callback_data": f"fma:no:{login_id}"}]]}})
    return True


def callback(db: Session, query: dict) -> None:
    sender = query.get("from") or {}
    message = query.get("message") or {}
    parts = str(query.get("data") or "").split(":", 2)
    if len(parts) == 3 and parts[1] == "revoke":
        _revoke_callback(db, query, sender, message, parts[2])
        return
    approved = len(parts) == 3 and parts[1] == "ok"
    ok = False
    if _private(sender, message) and len(parts) == 3 and parts[0] == "fma" and parts[1] in ("ok", "no"):
        try:
            mobile_auth.ensure_enabled()
            _budget(db, "bot-confirm", sender["id"], 20)
            ok = mobile_auth.confirm_login(db, parts[2], sender["id"], approve=approved)
        except HTTPException:
            pass
    ru = str(sender.get("language_code") or "ru").startswith("ru")
    if ok:
        text = (("Вход подтверждён. Вернитесь в FURAI на Android." if approved else "Вход отклонён.") if ru else
                ("Login approved. Return to FURAI on Android." if approved else "Login denied."))
    else:
        text = "Запрос недоступен или уже обработан." if ru else "Request unavailable or already handled."
    notify.call("answerCallbackQuery", {"callback_query_id": query.get("id"), "text": text, "show_alert": not ok})
    if ok and message.get("message_id"):
        notify.call("editMessageText", {"chat_id": sender["id"], "message_id": message["message_id"],
                                        "text": text, "reply_markup": {"inline_keyboard": []}})


def sessions_command(db: Session, message: dict) -> bool:
    """Recovery on a lost phone: no Android session or Mini App UI needed.

    Kept available when native auth is disabled. Telegram's existing webhook
    secret and private sender identify the owner; the feature flag only blocks
    new native use, not recovery.
    """
    command = str(message.get("text") or "").strip().split("@", 1)[0]
    if command != "/mobile_sessions":
        return False
    sender = message.get("from") or {}
    if not _private(sender, message):
        return True
    try:
        _budget(db, "bot-sessions", sender["id"], 6)
    except HTTPException:
        return True
    user = db.query(User).filter(User.tg_id == sender["id"]).first()
    rows = mobile_auth.sessions(db, user.id)["sessions"] if user else []
    ru = str(sender.get("language_code") or "ru").startswith("ru")
    if not rows:
        text = "Активных сессий FURAI Android нет." if ru else "No active FURAI Android sessions."
    else:
        text = ("<b>Сессии FURAI Android</b>\nВыберите сессию, которую хотите завершить.\n\n" if ru else
                "<b>FURAI Android sessions</b>\nChoose a session to sign out.\n\n")
        for index, row in enumerate(rows, 1):
            date = datetime.fromtimestamp(row["created_at"], timezone.utc).strftime("%d.%m %H:%M UTC")
            text += f"{index}. {html.escape(row['device_name'])} · {date}\n"
        text += ("\nОтзыв отключает доступ приложения к API. Уже загруженные VPN-ключи прекращают "
                 "работать после перевыпуска ключей или блокировки подписки." if ru else
                 "\nRevocation ends app API access. Previously downloaded VPN keys stop working "
                 "after the keys are reissued or the subscription is blocked.")
    payload = {"chat_id": sender["id"], "text": text, "parse_mode": "HTML", "protect_content": True}
    if rows:
        verb = "Завершить" if ru else "Sign out"
        payload["reply_markup"] = {"inline_keyboard": [[
            {"text": f"{verb} {i}. {row['device_name'][:40]}", "callback_data": f"fma:revoke:{row['id']}"}]
            for i, row in enumerate(rows, 1)]}
    notify.call("sendMessage", payload)
    return True


def _revoke_callback(db: Session, query: dict, sender: dict, message: dict, session_id: str) -> None:
    ok = False
    if _private(sender, message):
        try:
            _budget(db, "bot-revoke", sender["id"], 20)
            user = db.query(User).filter(User.tg_id == sender["id"]).first()
            if user:
                mobile_auth.revoke_session(db, user.id, session_id)
                ok = True
        except HTTPException:
            pass
    ru = str(sender.get("language_code") or "ru").startswith("ru")
    text = (("Сессия завершена. /mobile_sessions — обновить список." if ru else
             "Session signed out. /mobile_sessions refreshes the list.") if ok else
            ("Сессия недоступна." if ru else "Session unavailable."))
    notify.call("answerCallbackQuery", {"callback_query_id": query.get("id"), "text": text, "show_alert": True})
    # Keep the other buttons: one list can revoke several lost-phone sessions.
