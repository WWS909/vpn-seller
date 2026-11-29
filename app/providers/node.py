"""
VPN Seller Node — the shop's own VPN server (scripts/vpn-seller-node.py on the
server, installed by scripts/node.sh). No 3x-ui, no Marzban: the shop
talks to a small agent that owns Xray there.

The operator pastes one line the installer printed:

    vsnode://TOKEN@1.2.3.4:23456#<sha256 of the agent's certificate>

It is kept as url = https://1.2.3.4:23456/#<fingerprint> and api_token =
TOKEN. The agent's certificate is its own (no domain needed); the shop
checks its fingerprint on every connection instead of a CA.

Inbounds are tags: "vless-tcp", "vless-xhttp" and "vless-cdn" (the way in
through a Russian CDN: the app talks TLS to the CDN's name, the CDN fetches
from the node over HTTP). None picked = all that are on.

A bridge (the chain for the whitelists) is a node that sends everything on
to another node, the exit: link_chain() sets that up from the shop.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import socket
import ssl
import threading
import time
import uuid as uuidlib
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

from .xui import VISION, ClientSpec, PanelError

TAGS = ("vless-xhttp", "vless-tcp", "vless-cdn")   # the order keys are given in
REALITY_TAGS = ("vless-xhttp", "vless-tcp")         # what a bridge can use to reach its exit
TAG_NAMES = {"vless-xhttp": "XHTTP", "vless-tcp": "TCP", "vless-cdn": "CDN"}
AGENT_FILE = Path(__file__).resolve().parents[2] / "scripts" / "vpn-seller-node.py"
_release: tuple[float, str, str] | None = None


def agent_release() -> tuple[str, str]:
    """(version, sha256) of the agent this shop hands out — what the nodes
    are updated to."""
    global _release
    try:
        mtime = AGENT_FILE.stat().st_mtime
    except OSError:
        return "", ""
    if _release is None or _release[0] != mtime:
        data = AGENT_FILE.read_bytes()
        m = re.search(rb'^VERSION = "([^"]+)"', data, re.M)
        _release = (mtime, m.group(1).decode() if m else "", hashlib.sha256(data).hexdigest())
    return _release[1], _release[2]


def older(have: str, want: str) -> bool:
    def parts(v):
        return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3])
    return bool(have and want) and parts(have) < parts(want)
CHAIN_PREFIX = "chain-"


def parse_connect(raw: str) -> tuple[str, str | None]:
    """The pasted text → (url to store, token or None). Accepts the
    vsnode:// line or an already stored https://host:port/#fp."""
    raw = (raw or "").strip()
    if not raw:
        raise PanelError("paste the connection line the installer printed")
    if raw.startswith("vsnode://"):
        parts = urlsplit(raw)
        token = parts.username or ""
        host = parts.hostname or ""
        try:
            port = parts.port
        except ValueError as e:
            raise PanelError("bad port in the connection line") from e
        fp = _clean_fp(parts.fragment)
        if not (token and host and port and fp):
            raise PanelError("the connection line is cut — copy the whole vsnode://… line")
        netloc = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        return urlunsplit(("https", netloc, "/", "", fp)), token
    return normalize_url(raw), None


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if url.startswith("vsnode://"):
        return parse_connect(url)[0]
    if not url:
        raise PanelError("node address is empty")
    if "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    if not parts.hostname or not parts.port:
        raise PanelError("node address needs host and port, e.g. https://1.2.3.4:23456/")
    fp = _clean_fp(parts.fragment)
    return urlunsplit(("https", parts.netloc, "/", "", fp))


def _clean_fp(raw: str) -> str:
    fp = (raw or "").strip().lower().replace(":", "")
    if fp.startswith("sha256="):
        fp = fp[7:]
    if fp and (len(fp) != 64 or any(c not in "0123456789abcdef" for c in fp)):
        raise PanelError("bad certificate fingerprint in the node address")
    return fp


def flag(country: str) -> str:
    c = (country or "").upper()
    if len(c) != 2 or not c.isalpha():
        return ""
    return chr(0x1F1E6 + ord(c[0]) - 65) + chr(0x1F1E6 + ord(c[1]) - 65)


# The agent's /api/info changes only when the operator changes settings;
# every subscription refresh needs it, so it is kept for a short while.
_info_cache: dict[tuple, tuple[float, dict]] = {}
_info_lock = threading.Lock()
INFO_TTL = 30


def drop(server_id: int) -> None:
    with _info_lock:
        for k in [k for k in _info_cache if k[0] == server_id]:
            _info_cache.pop(k, None)


class NodePanel:
    def __init__(self, server, timeout: float = 15.0):
        self.server = server
        self.timeout = timeout
        self.base = normalize_url(server.url)
        parts = urlsplit(self.base)
        self.host = parts.hostname
        self.port = parts.port
        self.fp = parts.fragment
        self.token = (server.api_token or "").strip()

    # ------------------------------------------------------------ transport
    def _conn(self) -> http.client.HTTPSConnection:
        if self.fp:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE        # replaced by the fingerprint check below
        elif self.server.verify_tls:
            ctx = ssl.create_default_context()
        else:
            ctx = ssl._create_unverified_context()  # noqa: S323 — the operator turned checks off
        conn = http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout, context=ctx)
        try:
            conn.connect()
        except (OSError, ssl.SSLError) as e:
            raise PanelError(f"node unreachable: {e.__class__.__name__}") from e
        if self.fp:
            der = conn.sock.getpeercert(binary_form=True) or b""
            if hashlib.sha256(der).hexdigest() != self.fp:
                conn.close()
                raise PanelError("node certificate does not match — reinstalled? paste the new line")
        return conn

    def _call(self, method: str, path: str, body: dict | None = None, ok404: bool = False):
        if not self.token:
            raise PanelError("no node token — paste the vsnode://… line again")
        conn = self._conn()
        try:
            data = json.dumps(body).encode() if body is not None else None
            headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            raw = r.read(4_000_000)
        except (OSError, http.client.HTTPException, socket.timeout) as e:
            raise PanelError(f"node unreachable: {e.__class__.__name__}") from e
        finally:
            conn.close()
        try:
            obj = json.loads(raw or b"{}")
        except ValueError as e:
            raise PanelError(f"not a JSON answer on {path}") from e
        if r.status == 404 and ok404:
            return None
        if r.status == 401:
            raise PanelError("node token rejected")
        if r.status >= 400:
            msg = obj.get("error") if isinstance(obj, dict) else ""
            raise PanelError(f"node: {msg or 'HTTP ' + str(r.status)}"[:250])
        return obj

    # ------------------------------------------------------------ info
    def info(self, fresh: bool = False) -> dict:
        key = (self.server.id, self.base, self.token)
        with _info_lock:
            hit = _info_cache.get(key)
        if hit and not fresh and time.time() - hit[0] < INFO_TTL:
            return hit[1]
        data = self._call("GET", "/api/info")
        with _info_lock:
            _info_cache[key] = (time.time(), data)
        return data

    def version(self) -> str:
        v = "n" + str(self.info().get("agent") or "")
        self.server.api_version = v
        return v

    def inbounds(self) -> list[dict]:
        # The CDN way in is listed once it is set up (a domain and on).
        return [{k: ib.get(k) for k in ("id", "remark", "protocol", "port", "enable", "network",
                                        "security", "clients")}
                for ib in self.info().get("inbounds") or []
                if ib.get("id") != "vless-cdn" or ib.get("enable")]

    def online(self) -> int | None:
        return int(self.info(fresh=True).get("online") or 0)

    def test(self) -> dict:
        info = self.info(fresh=True)
        self.server.api_version = "n" + str(info.get("agent") or "")
        return {"version": self.server.api_version, "inbounds": self.inbounds(),
                "clients": int(info.get("active") or 0), "node": info}

    # ------------------------------------------------------------ clients
    def _tags(self) -> list[str]:
        return [t.strip() for t in str(self.server.inbound_ids or "").split(",") if t.strip() in TAGS]

    def ensure(self, spec: ClientSpec, flow: str = VISION) -> list[str]:
        self._call("POST", "/api/clients/ensure", {
            "email": spec.email, "uuid": spec.uuid, "enable": bool(spec.enable),
            "expiry_ms": int(spec.expiry_ms or 0), "total_bytes": int(spec.total_bytes or 0),
            "tags": self._tags(), "comment": spec.comment,
        })
        return []

    def disable(self, spec: ClientSpec) -> None:
        spec.enable = False
        self.ensure(spec)

    def usage(self, spec: ClientSpec) -> int:
        c = self._call("GET", "/api/client?email=" + quote(spec.email), ok404=True)
        return int((c or {}).get("used") or 0)

    def traffic_by_email(self) -> dict[str, int]:
        data = self._call("GET", "/api/traffic") or {}
        return {str(k): int(v or 0) for k, v in data.items() if not str(k).startswith(CHAIN_PREFIX)}

    def reset_traffic(self, spec: ClientSpec) -> None:
        self._call("POST", "/api/traffic/reset", {"email": spec.email})

    def delete(self, spec: ClientSpec) -> None:
        self._call("POST", "/api/clients/delete", {"email": spec.email})

    def links(self, spec: ClientSpec) -> list[str]:
        info = self.info()
        want = self._tags()
        name = f"{flag(getattr(self.server, 'country', ''))} {getattr(self.server, 'name', '')}".strip()
        out = []
        by_id = {ib.get("id"): ib for ib in info.get("inbounds") or []}
        for tag in TAGS:
            ib = by_id.get(tag)
            if not ib or not ib.get("enable") or (want and tag not in want):
                continue
            # The keys point to the node's own name when it has one (a
            # domain: moving to a new address is one DNS change).
            out.append(share_link(ib, spec.uuid, info.get("link_host") or self.host,
                                  f"{name} · {TAG_NAMES[tag]}".strip(" ·")))
        return out

    # ------------------------------------------------------------ server control
    def settings(self, body: dict) -> dict:
        res = self._call("POST", "/api/settings", body)
        drop(self.server.id)
        return res

    def set_chain(self, body: dict) -> dict:
        res = self._call("POST", "/api/chain", body)
        drop(self.server.id)
        return res

    def restart(self) -> None:
        self._call("POST", "/api/restart", {})

    def update_agent(self, shop_url: str) -> str:
        """Have the node fetch the shop's agent and restart itself.
        Returns the version it is moving to."""
        version, digest = agent_release()
        if not digest:
            raise PanelError("the shop has no agent file to give out")
        res = self._call("POST", "/api/update", {
            "url": shop_url.rstrip("/") + "/scripts/vpn-seller-node.py", "sha256": digest})
        drop(self.server.id)
        return str(res.get("version") or version)


def share_link(ib: dict, uid: str, host: str, remark: str) -> str:
    if ib.get("id") == "vless-cdn":
        return cdn_link(ib, uid, remark)
    q = {"type": "xhttp" if ib.get("network") == "xhttp" else "tcp",
         "security": "reality", "encryption": "none",
         "pbk": ib.get("pbk", ""), "fp": ib.get("fp") or "chrome",
         "sni": ib.get("sni", ""), "sid": ib.get("sid", ""), "spx": "/"}
    if q["type"] == "xhttp":
        q["path"] = ib.get("path") or "/"
        q["mode"] = ib.get("mode") or "auto"
    else:
        q["flow"] = ib.get("flow") or VISION
    h = f"[{host}]" if ":" in host else host
    return f"vless://{uid}@{h}:{int(ib['port'])}?{urlencode(q, quote_via=quote)}#{quote(remark)}"


def cdn_link(ib: dict, uid: str, remark: str) -> str:
    """The way in through a CDN: TLS to the CDN's own name; the XHTTP framing
    the CDN lets through travels in "extra" (Xray share-link format)."""
    q = {"type": "xhttp", "security": "tls", "encryption": "none",
         "sni": ib.get("sni") or ib["address"], "host": ib.get("host") or ib["address"],
         "fp": ib.get("fp") or "chrome", "alpn": ib.get("alpn") or "h2",
         "path": ib.get("path") or "/", "mode": ib.get("mode") or "packet-up"}
    if ib.get("extra"):
        q["extra"] = json.dumps(ib["extra"], ensure_ascii=True, separators=(",", ":"))
    return f"vless://{uid}@{ib['address']}:{int(ib.get('port') or 443)}?" \
           f"{urlencode(q, quote_via=quote)}#{quote(remark)}"


CACHE_HEADERS = ("x-cache", "cache-status", "x-cache-status", "x-proxy-cache", "cdn-cache",
                 "x-cdn-cache", "x-cache-lookup")


def _probe(method: str, url: str, timeout: float, name: str = "") -> tuple[int | None, dict, str]:
    """One plain request: (status, headers, error). Xray answers 400 on its
    own XHTTP path (a request without a session) and 404 anywhere else —
    that tells "it reached our server" from "it reached something".
    `name`: the URL holds a CDN node's address, and this is the CDN name
    for TLS (SNI, certificate) and the Host header — as the app does it."""
    import httpx
    hdrs = {"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"}
    ext = {}
    if name:
        hdrs["Host"], ext["sni_hostname"] = name, name
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, verify=True, headers=hdrs) as c:
            r = c.request(method, url, content=b"0" if method == "POST" else None, extensions=ext)
            return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ""
    except httpx.HTTPError as e:
        return None, {}, (e.__class__.__name__ + (f": {e}" if str(e) else ""))[:160]


def _cached(headers: dict) -> bool:
    for k in CACHE_HEADERS:
        v = str(headers.get(k, "")).lower()
        # Yandex's preset puts random padding into X-Cache itself: only a
        # real cache verdict counts.
        if v.split(",")[0].strip().startswith(("hit", "stale")) or "; hit" in v:
            return True
    age = str(headers.get("age", "")).strip()
    return age.isdigit() and int(age) > 0


def cdn_check(server, timeout: float = 8.0) -> dict:
    """Walk the way a customer's request takes, from the shop: the node
    answers on its origin port, the CDN name resolves, the CDN brings the
    request to the node, nothing is cached, and (Selectel) POST passes.
    Every step is {"step", "ok", ...details}; the admin page words them."""
    import secrets
    p = NodePanel(server, timeout=timeout)
    info = p.info(fresh=True)
    cdn = next((ib for ib in info.get("inbounds") or [] if ib.get("id") == "vless-cdn"), None)
    if not cdn:
        raise PanelError("the server's agent is too old for a CDN — update it first")
    origin = cdn.get("origin") or {}
    host, port = str(cdn.get("host") or cdn.get("address") or ""), int(origin.get("port") or 80)
    if not host or not origin.get("on"):
        raise PanelError("turn the CDN way in on and enter its domain first")
    steps = []

    node_ip = str(info.get("host") or p.host)
    h = f"[{node_ip}]" if ":" in node_ip else node_ip
    code, _hdr, err = _probe("GET", f"http://{h}:{port}{origin.get('path')}?_={secrets.token_hex(4)}", timeout)
    steps.append({"step": "origin", "ok": code == 400, "code": code, "error": err,
                  "url": f"http://{h}:{port}"})

    # The app connects to the CDN name, or to a CDN node picked by hand
    # (`address` differs from `host` then); TLS and Host are the CDN name.
    addr = str(cdn.get("address") or host)
    try:
        ips = sorted({a[4][0] for a in socket.getaddrinfo(addr, 443, proto=socket.IPPROTO_TCP)})
        steps.append({"step": "dns", "ok": True, "ips": ips[:4]})
    except OSError as e:
        steps.append({"step": "dns", "ok": False, "error": e.__class__.__name__})
        return {"ok": False, "steps": steps, "host": host}

    name = host if addr != host else ""
    target = (f"[{addr}]" if ":" in addr else addr) if name else host
    url = f"https://{target}{cdn.get('path')}"
    code, hdr, err = _probe("GET", f"{url}?_={secrets.token_hex(6)}", timeout, name)
    steps.append({"step": "cdn", "ok": code == 400, "code": code, "error": err})
    if code is not None:
        code2, hdr2, _e = _probe("GET", f"{url}?_={secrets.token_hex(6)}", timeout, name)
        steps.append({"step": "cache", "ok": not (_cached(hdr) or _cached(hdr2))})
    if cdn.get("provider") == "selectel" and code == 400:
        code, _hdr, err = _probe("POST", f"{url}?_={secrets.token_hex(6)}", timeout, name)
        steps.append({"step": "post", "ok": code == 400, "code": code, "error": err})
    # The white list: does the phone on mobile internet reach this CDN at
    # all. Only a hint ("soft"): the CDN may give other addresses elsewhere,
    # and the list is the community's, not the operators'.
    from .. import whitelist
    listed = [r for r in (whitelist.check_ip(ip) for ip in ips[:4]) if r["listed"] is not None]
    if listed:
        dom = whitelist.check_domain(host)
        steps.append({"step": "wl", "soft": True, "ok": any(r["listed"] for r in listed) and bool(dom["listed"]),
                      "ip_ok": any(r["listed"] for r in listed), "sni_ok": bool(dom["listed"]),
                      "nets": [r["net"] for r in listed if r["listed"]], "ips": ips[:4]})
    return {"ok": all(s["ok"] for s in steps if not s.get("soft")), "steps": steps, "host": host,
            "provider": cdn.get("provider")}


def link_chain(bridge, exit_server, timeout: float = 20.0) -> dict:
    """Make `bridge` send its customers' traffic on to `exit_server`. Both
    are VPN Seller Nodes. On the exit, a service client "chain-<bridge id>"
    with a fresh key is made; the bridge gets its address and Reality
    settings. Returns the bridge's new info."""
    if getattr(bridge, "id", None) == getattr(exit_server, "id", None):
        raise PanelError("a server cannot be its own exit")
    b = NodePanel(bridge, timeout=timeout)
    x = NodePanel(exit_server, timeout=timeout)
    xinfo = x.info(fresh=True)
    if xinfo.get("role") == "bridge":
        raise PanelError("the exit server is itself a bridge — pick a plain one")
    by_id = {ib.get("id"): ib for ib in xinfo.get("inbounds") or []}
    ib = next((by_id[t] for t in REALITY_TAGS if by_id.get(t, {}).get("enable")), None)
    if not ib:
        raise PanelError("the exit server has no way in turned on")
    uid = str(uuidlib.uuid4())
    x._call("POST", "/api/clients/ensure", {
        "email": f"{CHAIN_PREFIX}{bridge.id}", "uuid": uid, "enable": True,
        "expiry_ms": 0, "total_bytes": 0, "tags": [ib["id"]],
        "comment": f"chain from {getattr(bridge, 'name', '')}"[:120]})
    return b.set_chain({
        "address": x.host, "port": int(ib["port"]), "uuid": uid,
        "public": ib.get("pbk", ""), "short_id": ib.get("sid", ""), "sni": ib.get("sni", ""),
        "fp": ib.get("fp") or "chrome", "network": ib.get("network"),
        "path": ib.get("path") or "/", "mode": ib.get("mode") or "auto"})


def unlink_chain(bridge, exits: list, timeout: float = 15.0) -> dict:
    """The bridge becomes a plain exit again; its service client is
    removed from whichever exit has it (best effort)."""
    res = NodePanel(bridge, timeout=timeout).set_chain({"off": True})
    for x in exits:
        try:
            NodePanel(x, timeout=timeout)._call("POST", "/api/clients/delete",
                                                {"email": f"{CHAIN_PREFIX}{bridge.id}"})
        except PanelError:
            pass
    return res
