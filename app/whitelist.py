"""
The mobile operators' "white list": is an address or a site on it.

While mobile internet in a region runs on the white list, only listed
addresses (and, on some operators, listed site names in the TLS SNI) get
through. A bridge in Russia, or a CDN in front of a server, works there only
when its address is on the list; for operators that also check the SNI, the
site the server poses as must be on the list too.

The list is the community's, merged daily by ancored/ru-mobile-whitelist
(MIT) from eight public sources (hxehex, roscomvpn, d010b, overskye and
others), minus the networks a source marked as dropped from the white list
(whole Yandex Cloud pools left it in autumn 2026). Networks: IPv4 CIDR;
site names: a name and all its subdomains. Each source's own last change is
in status.json and shown in the admin: some are months old.

The shop keeps a copy in DATA_DIR/whitelist, refreshed once a day by a
background job (app/jobs.py) while it has servers of its own (VPN Seller
Node); without the internet it answers from the copy it has. A list made by
people is not the operators' own: a "yes" here is a good sign, not a
promise; the live test is "Where customers connect from" (app/operators.py).
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import threading
import time
from pathlib import Path

import httpx

from .config import settings as env

log = logging.getLogger("vpnshop")

SRC = "https://raw.githubusercontent.com/ancored/ru-mobile-whitelist/release/"
FILES = {"cidr": "ru-mobile-whitelist-ip.txt", "domains": "ru-mobile-whitelist-sni.txt",
         "status": "status.json"}
SOURCE_URL = "https://github.com/ancored/ru-mobile-whitelist"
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
    domains = {d.lower().rstrip(".") for d in _lines(texts.get("domains", "")) if "." in d}
    try:
        status = json.loads(texts.get("status") or "{}")
    except ValueError:
        status = {}
    sources = [{"name": str(x.get("name") or ""), "kind": str(x.get("kind") or ""),
                "updated": _ts(x.get("updated_at")), "count": int(x.get("count") or 0)}
               for x in (status.get("sources") or []) if isinstance(x, dict)]
    return {"nets": nets, "ips": set(), "domains": domains, "sources": sources,
            "built": _ts(status.get("generated_at"))}


def _ts(value) -> int:
    """ISO time ("2026-11-21T01:38:17Z") → unix seconds; 0 when unknown."""
    from datetime import datetime
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
    except (TypeError, ValueError):
        return 0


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
        texts = {k: _download(n) for k, n in FILES.items() if k != "status"}
        try:
            texts["status"] = _download(FILES["status"])
        except Exception:  # noqa: BLE001 — the dates are nice to have, the lists are what counts
            texts["status"] = ""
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
    dates = [x["updated"] for x in d["sources"] if x["updated"]]
    return {"ok": True, "date": d["built"] or int(d["loaded"]), "source": SOURCE_URL,
            "nets": sum(len(v) for v in d["nets"].values()), "domains": len(d["domains"]),
            # how old the data really is: the merge is daily, its sources are not
            "newest": max(dates) if dates else 0, "oldest": min(dates) if dates else 0,
            "sources": d["sources"]}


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
    for plen in sorted(d["nets"], reverse=True):          # the narrowest network first
        base = x & (0xFFFFFFFF << (32 - plen)) & 0xFFFFFFFF
        if base in d["nets"][plen]:
            return {"ip": ip, "listed": True, "net": f"{ipaddress.ip_address(base)}/{plen}"}
    return {"ip": ip, "listed": False, "net": None}


def _suffix(d: dict, name: str) -> str:
    """The list entry covering a name: the name itself or a parent domain."""
    parts = name.split(".")
    for i in range(len(parts) - 1):
        cand = ".".join(parts[i:])
        if cand in d["domains"]:
            return cand
    return ""


def check_domain(name: str) -> dict:
    """{"listed": bool, "match": the entry, "near": [listed names of the
    same site]} — `near` helps to pick a name that is on the list."""
    d = _data()
    name = (name or "").strip().lower().rstrip(".")
    if not d or not name:
        return {"domain": name, "listed": None, "match": "", "near": []}
    match = _suffix(d, name)
    if match:
        return {"domain": name, "listed": True, "match": match, "near": []}
    site = ".".join(name.split(".")[-2:])
    near = sorted(x for x in d["domains"] if x == site or x.endswith("." + site))[:5]
    return {"domain": name, "listed": False, "match": "", "near": near}


# Big Russian sites on the list, offered in the SNI field of a bridge
# (only those the current list still has).
SNI_SUGGEST = ("ya.ru", "max.ru", "ozon.ru", "www.ozon.ru", "gosuslugi.ru", "rutube.ru", "dzen.ru")


def sni_hints() -> list[str]:
    d = _data()
    if not d:
        return []
    return [x for x in SNI_SUGGEST if _suffix(d, x)]
