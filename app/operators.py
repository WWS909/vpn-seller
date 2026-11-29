"""
Which operator a customer's network belongs to: MTS, MegaFon, Beeline, T2,
Rostelecom — or another.

A server of VPN Seller Node reports the networks (/24) its customers came
from in the last hour and day, kept in its memory only (scripts/
vpn-seller-node.py, Node.networks). Here they become "MTS 12 · MegaFon 3".

What it is for: under the mobile white lists, a bridge that still gets
customers from MegaFon is let through by MegaFon — the real proof, better
than any list. Zero from one operator while others come is a sign that
operator cuts it.

The table (ru-operators.txt) is built from ip-location-db/asn (CC BY 4.0:
RouteViews, DB-IP, NRO) by the network owner's name; an operator's networks
hold its mobile and home internet alike.
"""
from __future__ import annotations

import ipaddress
import threading
from pathlib import Path

TABLE = Path(__file__).with_name("ru-operators.txt")
ORDER = ("mts", "megafon", "beeline", "t2", "rostelecom", "other")
CREDIT = {"name": "DB-IP, RouteViews", "url": "https://db-ip.com"}

_lock = threading.Lock()
_nets: dict[int, dict[int, str]] | None = None


def _load() -> dict[int, dict[int, str]]:
    global _nets
    with _lock:
        if _nets is None:
            nets: dict[int, dict[int, str]] = {}
            for line in TABLE.read_text(encoding="utf-8").splitlines():
                if not line or line.startswith("#") or "\t" not in line:
                    continue
                op, net = line.split("\t", 1)
                try:
                    n = ipaddress.ip_network(net.strip())
                except ValueError:
                    continue
                if n.version == 4:
                    nets.setdefault(n.prefixlen, {})[int(n.network_address)] = op.strip()
            _nets = nets
        return _nets


def operator(net: str) -> str:
    """The operator of an address or a network (its first address)."""
    try:
        a = ipaddress.ip_network(str(net).strip(), strict=False).network_address
    except ValueError:
        return "other"
    if a.version != 4:
        return "other"
    x = int(a)
    for plen, table in sorted(_load().items(), reverse=True):
        op = table.get(x & (0xFFFFFFFF << (32 - plen)) & 0xFFFFFFFF)
        if op:
            return op
    return "other"


def summary(networks: dict | None) -> dict | None:
    """{"hour": {...}, "day": {...}} of {net: customers} → the same with
    operators, only those that are there. None when the server does not
    report networks (an older agent)."""
    if not isinstance(networks, dict):
        return None
    out = {}
    for period in ("hour", "day"):
        counts: dict[str, int] = {}
        for net, n in (networks.get(period) or {}).items():
            try:
                n = int(n)
            except (TypeError, ValueError):
                continue
            if n > 0:
                op = operator(net)
                counts[op] = counts.get(op, 0) + n
        out[period] = {op: counts[op] for op in ORDER if counts.get(op)}
    out["credit"] = CREDIT
    return out
