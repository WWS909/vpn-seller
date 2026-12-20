"""Credential-free Android App Links for the official FURAI deployment only."""
from __future__ import annotations

import html
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from .. import mobile_auth, notify
from ..config import settings as env

router = APIRouter(include_in_schema=False)
ORIGIN = "https://furai.cfd"
PACKAGE = "cfd.furai.vpn"
# Public signer certificate, also used by 0.8.0. No signing material is deployed.
CERTIFICATE = "E8:69:61:11:C2:C7:55:4D:66:75:78:BD:E4:7B:9B:3F:BB:73:6E:20:D8:D2:BA:08:F0:6C:44:05:DE:F5:62:4A"
PAGES = {
    "home": ("Главная", "Home"),
    "servers": ("Серверы", "Servers"),
    "traffic": ("Трафик", "Traffic"),
    "diagnostics": ("Проверка связи", "Connection check"),
}

# 0.8.0 has a Telegram login flow but no section links. Keep the browser
# fallback usable without asking for a token or redirecting to the old login URI.
MANUAL = {
    "home": (
        "Запустите FURAI с экрана телефона. Если серверов нет, нажмите «Войти через Telegram». "
        "Сверьте код в @Furai_app, подтвердите вход и вернитесь в FURAI. Когда появятся серверы, откройте Mini App.",
        "Open FURAI from your phone. If there are no servers, tap Sign in with Telegram. "
        "Match the code in @Furai_app, confirm sign-in and return to FURAI. Once the servers appear, return to the Mini App.",
    ),
    "servers": (
        "Запустите FURAI и откройте «Серверы». Выберите нужную страну в списке своей подписки.",
        "Open FURAI and tap Servers. Choose the country from the servers included in your plan.",
    ),
    "traffic": (
        "Запустите FURAI и откройте «Трафик». Здесь данные этого телефона. Общий расход доступен в Mini App.",
        "Open FURAI and tap Traffic to see usage on this phone. The Mini App shows the total for all devices.",
    ),
    "diagnostics": (
        "Запустите FURAI и откройте «Настройки» → «Проверка связи». При работающем VPN нажмите «Проверить». "
        "При выключенном VPN кнопка «Задержка» измеряет только отклик сервера.",
        "Open FURAI and go to Settings → Connection check. Tap Check while connected. "
        "With the VPN off, Latency only measures the server response.",
    ),
}


def enabled() -> bool:
    """The native client pins both its API origin and its Telegram bot."""
    return (env.public_url.rstrip("/").lower() == ORIGIN
            and notify.cached_username().lower() == "furai_app"
            and mobile_auth.configuration()["status"] == "ready")


def _require_domain(request: Request) -> None:
    if env.public_url.rstrip("/").lower() != ORIGIN or request.url.hostname != "furai.cfd":
        raise HTTPException(404)


@router.get("/.well-known/assetlinks.json")
def assetlinks(request: Request):
    _require_domain(request)
    return [{"relation": ["delegate_permission/common.handle_all_urls"],
             "target": {"namespace": "android_app", "package_name": PACKAGE,
                        "sha256_cert_fingerprints": [CERTIFICATE]}}]


@router.get("/android/open/{page}")
def open_page(page: str, request: Request):
    """A browser may intercept a verified link. Offer a user-initiated, package-bound fallback."""
    _require_domain(request)
    query = request.url.query
    if page not in PAGES or (query and (page != "servers" or not re.fullmatch(r"country=[A-Z]{2}", query))):
        raise HTTPException(404)
    path = page + ("?" + query if query else "")
    intent = f"intent://open/{path}#Intent;scheme=furai;package={PACKAGE};end"
    ru = request.headers.get("accept-language", "").lower().startswith(("ru", "uk", "be", "kk"))
    title = PAGES[page][0 if ru else 1] + (" · " + query[-2:] if query else "")
    instruction = ("Откройте FURAI VPN 0.9.0 или новее на этом телефоне. Вы сами выбираете сервер и включаете VPN."
                   if ru else "Open FURAI VPN 0.9.0 or newer on this phone. You choose the server and start the VPN.")
    if page == "diagnostics":
        instruction = (
            "Откройте проверку связи в FURAI VPN 0.9.0 или новее. Проверка сети начнётся только по нажатию кнопки."
            if ru else "Open the connection check in FURAI VPN 0.9.0 or newer. Tap the test button in the app to run it."
        )
    note = ("Другие приложения доступны в разделе «Подключить» в Telegram."
            if ru else "For other VPN apps, return to Connect in Telegram.")
    help_title = "Не открылось или у вас 0.8.0?" if ru else "Didn’t open or using 0.8.0?"
    manual = MANUAL[page][0 if ru else 1]
    button = "Открыть FURAI" if ru else "Open FURAI"
    body = f"""<!doctype html><html lang="{'ru' if ru else 'en'}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>FURAI VPN · {title}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:22px;
color:#f7f8fa;background:radial-gradient(ellipse at 50% 10%,#40111a,transparent 56%),#09090b;
font:16px/1.5 system-ui,sans-serif}}main{{width:min(100%,400px)}}strong{{font:bold italic 22px system-ui}}
i{{color:#ff3549}}h1{{font-size:32px;margin:40px 0 8px}}p{{color:#e1dce0;margin:0 0 26px}}
a{{display:block;color:white;background:linear-gradient(110deg,#e21d36,#bf081c);text-decoration:none;
text-align:center;font-weight:700;border-radius:18px;padding:17px}}small{{display:block;margin-top:22px;color:#bebdc6}}
a:focus-visible{{outline:3px solid #fff;outline-offset:4px}}
aside{{margin:22px 0 0;background:#15161b;border:1px solid #2b2d35;color:#d4d5de;
padding:17px;border-radius:18px;font-size:15px}}h2{{font-size:16px;line-height:1.3;color:#fff;margin:0 0 9px}}
</style><main><strong>FURAI <i>//</i></strong><h1>{title}</h1><p>{instruction}</p>
<a href="{html.escape(intent, quote=True)}">{button} ↗</a>
<aside><h2>{help_title}</h2>{manual}</aside><small>{note}</small></main></html>"""
    return HTMLResponse(body, headers={
        "Cache-Control": "no-store", "Vary": "Accept-Language",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
    })
