"""
The mobile operators' "white list": is an address or a site on it.

While mobile internet in a region runs on the white list, only listed
addresses (and, on some operators, listed site names in the TLS SNI) get
through. A bridge in Russia, or a CDN in front of a server, works there only
when its address is on the list; for operators that also check the SNI, the
site the server poses as must be on the list too.

The lists are collected by the community and rebuilt daily:
hxehex/russia-mobile-internet-whitelist (MIT) — networks (CIDR), single
addresses and site names. The shop keeps a copy in DATA_DIR/whitelist,
refreshed once a day by a background job (app/jobs.py) while it has servers
of its own (VPN Seller Node); without the internet it answers from the copy
it has. A list made by people is not the operators' own: a
"yes" here is a good sign, not a promise.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import threading
import time
from pathlib import Path

import httpx

from .config import settings as env

log = logging.getLogger("vpnshop")

SRC = "https://raw.githubusercontent.com/hxehex/russia-mobile-internet-whitelist/main/"
FILES = {"cidr": "cidrwhitelist.txt", "ip": "ipwhitelist.txt", "domains": "whitelist.txt"}
SOURCE_URL = "https://github.com/hxehex/russia-mobile-internet-whitelist"
FRESH = 24 * 3600
RETRY = 30 * 60                 # after a failed download, do not try again at once

_lock = threading.Lock()
_mem: dict = {"loaded": 0.0, "tried": 0.0}


def _dir() -> Path:
    return Path(env.data_dir) / "whitelist"


def _download(name: str) -> str:
    r = httpx.get(SRC + name, timeout=30, follow_redirects=True)
    r.raise_for_status()
    return r.text


def _lines(text: str):
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            yield line


def _parse(texts: dict) -> dict:
    nets: dict[int, set[int]] = {}
    for line in _lines(texts.get("cidr", "")):
        try:
            n = ipaddress.ip_network(line, strict=False)
        except ValueError:
            continue
        if n.version == 4:
            nets.setdefault(n.prefixlen, set()).add(int(n.network_address))
    ips = set()
    for line in _lines(texts.get("ip", "")):
        try:
            a = ipaddress.ip_address(line)
        except ValueError:
            continue
        if a.version == 4:
            ips.add(int(a))
    domains = {d.lower().rstrip(".") for d in _lines(texts.get("domains", "")) if "." in d}
    return {"nets": nets, "ips": ips, "domains": domains}


def refresh(force: bool = False) -> bool:
    """Download the lists when the copy is older than a day. True when
    a new copy was saved."""
    folder = _dir()
    mark = folder / FILES["cidr"]
    if not force and mark.exists() and time.time() - mark.stat().st_mtime < FRESH:
        return False
    if not force and time.time() - _mem["tried"] < RETRY:
        return False
    _mem["tried"] = time.time()
    try:
        texts = {k: _download(n) for k, n in FILES.items()}
    except Exception as e:  # noqa: BLE001 — no internet, GitHub down: keep the old copy
        log.warning("whitelist: download failed: %s", e)
        return False
    if not any(True for _ in _lines(texts["cidr"])):
        log.warning("whitelist: the networks list came empty, the old copy stays")
        return False
    folder.mkdir(parents=True, exist_ok=True)
    for k, n in FILES.items():
        tmp = folder / (n + ".tmp")
        tmp.write_text(texts[k], encoding="utf-8")
        tmp.replace(folder / n)
    _mem["loaded"] = 0.0
    return True


def refresh_soon() -> None:
    """Start a download in the background when the copy is missing or old
    (the first look at the Node window right after adding a server)."""
    if os.getenv("SHOP_NO_JOBS"):
        return                      # tests and one-off runs: no downloads behind the scenes
    mark = _dir() / FILES["cidr"]
    if mark.exists() and time.time() - mark.stat().st_mtime < FRESH:
        return
    if time.time() - _mem["tried"] < RETRY:
        return
    _mem["tried"] = time.time()
    threading.Thread(target=refresh, args=(True,), daemon=True, name="whitelist").start()


def _data() -> dict:
    with _lock:
        folder = _dir()
        mark = folder / FILES["cidr"]
        mtime = mark.stat().st_mtime if mark.exists() else 0.0
        if mtime and _mem["loaded"] != mtime:
            texts = {k: (folder / n).read_text(encoding="utf-8") if (folder / n).exists() else ""
                     for k, n in FILES.items()}
            _mem.update(_parse(texts), loaded=mtime)
        return _mem if mtime else {}


def info() -> dict:
    d = _data()
    if not d:
        return {"ok": False, "source": SOURCE_URL}
    return {"ok": True, "date": int(d["loaded"]), "source": SOURCE_URL,
            "nets": sum(len(v) for v in d["nets"].values()), "ips": len(d["ips"]),
            "domains": len(d["domains"])}


def check_ip(ip: str) -> dict:
    """{"listed": bool, "net": "a.b.c.d/n" | None}; listed is None when
    there is no list to look in or the address is not IPv4."""
    d = _data()
    try:
        a = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return {"ip": ip, "listed": None, "net": None}
    if not d or a.version != 4:
        return {"ip": ip, "listed": None, "net": None}
    x = int(a)
    if x in d["ips"]:
        return {"ip": ip, "listed": True, "net": str(a)}
    for plen in sorted(d["nets"], reverse=True):          # the narrowest network first
        base = x & (0xFFFFFFFF << (32 - plen)) & 0xFFFFFFFF
        if base in d["nets"][plen]:
            return {"ip": ip, "listed": True, "net": f"{ipaddress.ip_address(base)}/{plen}"}
    return {"ip": ip, "listed": False, "net": None}


def check_domain(name: str) -> dict:
    """{"listed": bool, "near": [listed names of the same site]} — `near`
    helps to pick a name that is on the list."""
    d = _data()
    name = (name or "").strip().lower().rstrip(".")
    if not d or not name:
        return {"domain": name, "listed": None, "near": []}
    if name in d["domains"]:
        return {"domain": name, "listed": True, "near": []}
    site = ".".join(name.split(".")[-2:])
    near = sorted(x for x in d["domains"] if x == site or x.endswith("." + site))[:5]
    return {"domain": name, "listed": False, "near": near}


# Big Russian sites on the list, offered in the SNI field of a bridge
# (only those the current list still has).
SNI_SUGGEST = ("ya.ru", "max.ru", "ozon.ru", "www.ozon.ru", "gosuslugi.ru", "rutube.ru", "dzen.ru")


def sni_hints() -> list[str]:
    d = _data()
    if not d:
        return []
    return [x for x in SNI_SUGGEST if x in d["domains"]]
