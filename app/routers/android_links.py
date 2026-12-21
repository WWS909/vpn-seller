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
    "compare": ("Сравнить страны", "Compare countries"),
}

# ISO 3166-1 alpha-2 and the extra region on the Mini App map. No server lookup
# or customer-specific data is needed when a browser handles the App Link.
COMPARISON_REGIONS = frozenset("""
    AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ
    BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR
    CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR
    GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU
    ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ
    LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ
    MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF
    PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI
    SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR
    TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS XK YE YT ZA ZM ZW
""".split())

# 0.8.0 has a Telegram login flow but no section links. Keep the browser
# fallback usable without asking for a token or redirecting to the old login URI.
MANUAL = {
    "compare": (
        "Откройте «Серверы» в FURAI и нажмите на значок пульса. Сравните задержку у серверов с нужными флагами.",
        "Open Servers in FURAI and tap the pulse icon. Compare the latency of servers with the flags you selected.",
    ),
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
    codes = []
    if page == "compare":
        if not re.fullmatch(r"countries=[A-Z]{2}(?:-[A-Z]{2}){1,3}", query):
            raise HTTPException(404)
        codes = query.removeprefix("countries=").split("-")
        if len(set(codes)) != len(codes) or not COMPARISON_REGIONS.issuperset(codes):
            raise HTTPException(404)
    elif page not in PAGES or (query and (page != "servers" or not re.fullmatch(r"country=[A-Z]{2}", query))):
        raise HTTPException(404)
    path = page + ("?" + query if query else "")
    intent = f"intent://open/{path}#Intent;scheme=furai;package={PACKAGE};end"
    ru = request.headers.get("accept-language", "").lower().startswith(("ru", "uk", "be", "kk"))
    title = PAGES[page][0 if ru else 1] + (" · " + query[-2:] if query and page == "servers" else "")
    regions = ""
    instruction = ("Откройте FURAI VPN 0.9.0 или новее на этом телефоне. Вы сами выбираете сервер и включаете VPN."
                   if ru else "Open FURAI VPN 0.9.0 or newer on this phone. You choose the server and start the VPN.")
    if page == "diagnostics":
        instruction = (
            "Откройте проверку связи в FURAI VPN 0.9.0 или новее. Проверка сети начнётся только по нажатию кнопки."
            if ru else "Open the connection check in FURAI VPN 0.9.0 or newer. Tap the test button in the app to run it."
        )
    if codes:
        instruction = (
            "В FURAI 0.9.0 выберите подписку и запустите замер. Приложение сравнит отклик серверов с этого телефона. "
            "Текущее подключение сохранится."
            if ru else "Choose a subscription in FURAI 0.9.0 and start the comparison. "
            "The app will measure latency from this phone without switching your connection."
        )
        regions = '<ul>' + "".join(f'<li>{code}</li>' for code in codes) + '</ul>'
    note = ("Другие приложения доступны в разделе «Подключить» в Telegram."
            if ru else "For other VPN apps, return to Connect in Telegram.")
    help_title = "У вас 0.8.0 или ссылка не сработала?" if ru else "Using 0.8.0 or the link didn’t work?"
    manual = MANUAL[page][0 if ru else 1]
    button = "Открыть FURAI" if ru else "Open FURAI"
    body = f"""<!doctype html><html lang="{'ru' if ru else 'en'}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>FURAI VPN · {title}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:22px;
color:#f7f8fa;background:radial-gradient(ellipse at 50% 10%,#40111a,transparent 56%),#09090b;
font:16px/1.5 system-ui,sans-serif}}main{{width:min(100%,400px);min-width:0;overflow-wrap:anywhere}}
header{{display:flex;align-items:center;justify-content:space-between;gap:12px}}
header svg{{width:46%;max-width:163px}}strong{{font:bold italic 22px system-ui;letter-spacing:.04em}}
i{{color:#ff3549;letter-spacing:-.09em}}h1{{font-size:32px;line-height:1.2;margin:24px 0 12px}}p{{color:#e1dce0;margin:0 0 26px}}
a{{display:flex;align-items:center;justify-content:center;gap:8px;color:white;
background:linear-gradient(110deg,#d91831,#bf081c);text-decoration:none;
text-align:center;font-weight:700;border-radius:18px;padding:17px}}small{{display:block;margin-top:22px;color:#bebdc6}}
a:focus-visible{{outline:3px solid #fff;outline-offset:4px}}
ul{{display:flex;flex-wrap:wrap;gap:7px;list-style:none;padding:0;margin:16px 0}}
li{{padding:6px 12px;border-radius:12px;border:1px solid #853543;background:#35151d;font-weight:bold}}
aside{{margin:22px 0 0;background:#15161b;border:1px solid #2b2d35;color:#d4d5de;
padding:17px;border-radius:18px;font-size:15px}}h2{{font-size:16px;line-height:1.3;color:#fff;margin:0 0 9px}}
</style><main><header><strong>FURAI <i>//</i></strong>
<svg viewBox="0 0 164 92" aria-hidden="true">
<defs><linearGradient id="sun" x2="0" y2="1"><stop stop-color="#ff4053"/><stop offset="1" stop-color="#b40024"/></linearGradient></defs>
<g stroke="#ff6275" fill="none" opacity=".23"><circle cx="105" cy="46" r="44"/><circle cx="105" cy="46" r="37"/></g>
<circle cx="105" cy="46" r="30" fill="url(#sun)"/>
<path d="M9 66L36 57L52 61L75 45L81 45L101 61L121 54L134 57L155 49V77H9Z" fill="#6f1929"/>
<path d="M3 65L29 62L59 68L77 61L92 65L112 57L144 66L163 59V77H3Z" fill="#280e18"/>
<path d="M3 77H161M67 82H118M81 87H105" stroke="#f14259" stroke-linecap="round" opacity=".55"/>
<path d="M24 35Q31 34 35 39Q39 33 49 32M46 22Q51 22 54 25Q57 21 62 21" fill="none" stroke="#ffc1c9" stroke-width="1.6"/>
</svg></header><h1>{title}</h1>{regions}<p>{instruction}</p>
<a href="{html.escape(intent, quote=True)}">{button}
<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" stroke="currentColor" fill="none"
stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 18 18 6M8 6h10v10"/></svg></a>
<aside><h2>{help_title}</h2>{manual}</aside><small>{note}</small></main></html>"""
    return HTMLResponse(body, headers={
        "Cache-Control": "no-store", "Vary": "Accept-Language",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
    })
