"""
Split routing pushed with the subscription: Russian sites open directly,
the rest goes through the VPN.

Happ and INCY read a routing profile from the `routing` header of the
subscription answer (happ.su/main/dev-docs/routing, docs.incy.cc/en/routing).
The profile is JSON; a profile with the same Name replaces the old one on
every refresh, so changing it here reaches the customers' apps.

Why a shop wants it:
  * traffic of Russian sites does not pass through the servers (or a CDN
    or a bridge, where every gigabyte is paid for);
  * banks and Gosuslugi see a Russian address, not the server's.

The lists (geosite/geoip) come from hydraponique/roscomvpn-geosite and
roscomvpn-geoip: `category-ru` and `direct` are Russian sites and networks,
`whitelist` is what mobile networks let through while they keep only the
"white list" open (it is rebuilt daily from the community lists).
"""
from __future__ import annotations

import base64
import binascii
import json
import re

from sqlalchemy.orm import Session

from . import core

MODES = ("", "ru", "whitelist", "custom", "off")
APPS = ("happ", "incy")              # the apps that understand the header
MAX_CUSTOM = 16 * 1024
MAX_HEADER = 3000                   # nginx in front keeps answer headers in 4 KB by default

GEOIP = "https://cdn.jsdelivr.net/gh/hydraponique/roscomvpn-geoip/release/geoip.dat"
GEOSITE = "https://cdn.jsdelivr.net/gh/hydraponique/roscomvpn-geosite/release/geosite.dat"

_BASE = {
    "GlobalProxy": "true",
    "RemoteDNSType": "DoH",
    "RemoteDNSDomain": "https://8.8.8.8/dns-query",
    "RemoteDNSIP": "8.8.8.8",
    "DomesticDNSType": "DoH",
    "DomesticDNSDomain": "https://77.88.8.8/dns-query",
    "DomesticDNSIP": "77.88.8.8",
    "Geoipurl": GEOIP,
    "Geositeurl": GEOSITE,
    "ProxySites": [],
    "ProxyIp": [],
    "BlockSites": [],
    "BlockIp": [],
    "DomainStrategy": "IPIfNonMatch",
    "FakeDNS": "false",
}

PRESETS = {
    # Every Russian site directly. Good for home internet; while a mobile
    # network keeps only the white list open, a Russian site outside that
    # list will not open directly, so a whitelist-bypass shop picks the next.
    "ru": {"DirectSites": ["geosite:private", "geosite:category-ru", "geosite:whitelist"],
           "DirectIp": ["geoip:private", "geoip:direct"]},
    # Only what the white list lets through goes directly; everything else
    # through the VPN. Safe with the white lists on and off.
    "whitelist": {"DirectSites": ["geosite:private", "geosite:whitelist"],
                  "DirectIp": ["geoip:private", "geoip:whitelist"]},
}

_LINK = re.compile(r"^[a-z]*://routing/(?:on)?add/(.+)$", re.I)


def parse_custom(text: str) -> dict:
    """The owner's own profile: JSON, or a happ:// / incy:// routing link,
    or bare base64 of the JSON. Raises ValueError with a plain reason."""
    text = (text or "").strip()
    if not text:
        raise ValueError("paste a routing profile (JSON or a happ://routing/... link)")
    if len(text) > MAX_CUSTOM:
        raise ValueError(f"the profile is too long (more than {MAX_CUSTOM // 1024} KB)")
    if text[0] not in "{[":
        m = _LINK.match(text)
        raw = (m.group(1) if m else text).strip()
        try:
            text = base64.b64decode(raw + "=" * (-len(raw) % 4), validate=False).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            raise ValueError("not JSON, not a routing link and not base64 of one")
    try:
        prof = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"the JSON is broken: {e.msg}, line {e.lineno}")
    if not isinstance(prof, dict):
        raise ValueError("the profile must be a JSON object { ... }")
    if not str(prof.get("Name") or "").strip():
        raise ValueError('the profile needs a "Name"')
    for key in ("DirectSites", "DirectIp", "ProxySites", "ProxyIp", "BlockSites", "BlockIp"):
        if key in prof and not (isinstance(prof[key], list) and all(isinstance(x, str) for x in prof[key])):
            raise ValueError(f'"{key}" must be a list of strings')
    return prof


def profile(db: Session) -> dict | None:
    """The profile to push, or None when the shop pushes none."""
    mode = core.get(db, "happ_routing")
    if mode in PRESETS:
        name = (core.get(db, "brand_name") or "VPN").strip()[:40]
        return {"Name": name, **_BASE, **PRESETS[mode]}
    if mode == "custom":
        try:
            return parse_custom(core.get(db, "happ_routing_custom"))
        except ValueError:
            return None             # checked on saving; a broken one is simply not sent
    return None


def app_of(user_agent: str) -> str:
    ua = (user_agent or "").strip().lower()
    return next((a for a in APPS if ua.startswith(a)), "")


def header(db: Session, user_agent: str) -> str | None:
    """The value of the `routing` header for this VPN app, or None."""
    app = app_of(user_agent)
    mode = core.get(db, "happ_routing")
    if not app or not mode:
        return None
    if mode == "off":
        return f"{app}://routing/off"
    prof = profile(db)
    if prof is None:
        return None
    raw = json.dumps(prof, ensure_ascii=False, separators=(",", ":")).encode()
    return f"{app}://routing/onadd/" + base64.b64encode(raw).decode()
