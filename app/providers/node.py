"""
VPN Seller Node — the shop's own VPN server (scripts/vpn-seller-node.py on the
server, installed by scripts/node.sh). No 3x-ui, no Marzban: the shop
talks to a small agent that owns Xray there.

The operator pastes one line the installer printed:

    vsnode://TOKEN@1.2.3.4:23456#<sha256 of the agent's certificate>

It is kept as url = https://1.2.3.4:23456/#<fingerprint> and api_token =
TOKEN. The agent's certificate is its own (no domain needed); the shop
checks its fingerprint on every connection instead of a CA.

Inbounds are tags: "vless-tcp", "vless-xhttp" and optional "vless-ws".
None picked = all published inbounds.

A bridge is a node that sends everything on
to another node, the exit: link_chain() sets that up from the shop.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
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

REALITY_TAGS = ("vless-xhttp", "vless-tcp")
TAGS = (*REALITY_TAGS, "vless-ws")          # the order keys are given in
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
WS_TEST_PREFIX = "ws-test-"
SERVICE_PREFIXES = (CHAIN_PREFIX, WS_TEST_PREFIX)


def parse_connect(raw: str) -> tuple[str, str | None]:
    """The pasted text → (url to store, token or None). Accepts the
    vsnode:// line or an already stored https://host:port/#fp."""
    raw = (raw or "").strip()
    if not raw:
        raise PanelError("paste the connection line the installer printed")
    if raw.startswith("vsnode://"):
        try:
            parts = urlsplit(raw)
            token = parts.username or ""
            host = parts.hostname or ""
            port = parts.port
        except ValueError as e:
            raise PanelError("bad port in the connection line") from e
        fp = _clean_fp(parts.fragment)
        if not (token and host and port and fp) or parts.password is not None:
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
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.username is not None:
            raise PanelError("use the HTTPS node address without credentials or paste the vsnode:// line")
        if not parts.hostname or not parts.port:
            raise PanelError("node address needs host and port, e.g. https://1.2.3.4:23456/")
    except ValueError as e:
        raise PanelError("invalid node address or port") from e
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


class NodeRejected(PanelError):
    """The node confirmed it did not commit a requested change."""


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
            raise PanelError("paste the vsnode:// line with its certificate fingerprint or enable TLS verification")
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
            error = NodeRejected if r.status == 400 and "rollback failed" not in str(msg) else PanelError
            raise error(f"node: {msg or 'HTTP ' + str(r.status)}"[:250])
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
        return [{k: ib.get(k) for k in ("id", "remark", "protocol", "port", "enable", "network",
                                        "security", "clients")}
                for ib in self.info().get("inbounds") or []]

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
        return {str(k): int(v or 0) for k, v in data.items() if not str(k).startswith(SERVICE_PREFIXES)}

    def traffic_snapshot(self) -> tuple[dict[str, int], set[str]]:
        # Agents before 1.2 return a plain email -> byte count even with this query parameter.
        data = self._call("GET", "/api/traffic?presence=1") or {}
        totals, online = data, set()
        if isinstance(data.get("totals"), dict):
            totals = data["totals"]
            online = {k for k in data.get("online", []) if isinstance(k, str) and not k.startswith(SERVICE_PREFIXES)}
        return {str(k): int(v or 0) for k, v in totals.items() if not str(k).startswith(SERVICE_PREFIXES)}, online

    def reset_traffic(self, spec: ClientSpec) -> None:
        self._call("POST", "/api/traffic/reset", {"email": spec.email})

    def delete(self, spec: ClientSpec) -> None:
        self._call("POST", "/api/clients/delete", {"email": spec.email})

    def links(self, spec: ClientSpec) -> list[str]:
        return self.entry_links(self.info(), spec.uuid)

    def entry_links(self, info: dict, uid: str) -> list[str]:
        want = self._tags()
        name = f"{flag(getattr(self.server, 'country', ''))} {getattr(self.server, 'name', '')}".strip()
        out = []
        by_id = {ib.get("id"): ib for ib in info.get("inbounds") or []}
        for tag in TAGS:
            ib = by_id.get(tag)
            if not ib or not ib.get("enable") or (want and tag not in want):
                continue
            label = {"vless-xhttp": "XHTTP", "vless-tcp": "TCP", "vless-ws": "WSS"}[tag]
            out.append(share_link(ib, uid, self.host, f"{name} · {label}".strip(" ·")))
        return out

    def ws_test(self, action: str) -> dict:
        """One short-lived, WS-only credential per node. Never part of a subscription."""
        email = f"{WS_TEST_PREFIX}{self.server.id}"
        if action == "revoke":
            return self._call("POST", "/api/clients/delete", {"email": email})
        if action == "status":
            c = self._call("GET", "/api/client?email=" + email, ok404=True) or {}
            return {"active": bool(c.get("active")), "used": int(c.get("used") or 0),
                    "expiry_ms": int(c.get("expiry_ms") or 0)}
        ws = self.info(fresh=True).get("ws") or {}
        if action != "issue" or ws.get("mode") != "test":
            raise PanelError("Сохраните режим проверки WSS / Save WSS test mode first")
        uid = str(uuidlib.uuid4())
        link = ws_link(ws, uid, "WSS · TEST")
        expiry = int(time.time() * 1000) + 600_000
        limit = 50 * 1024**2
        response = self._call("POST", "/api/clients/ensure", {
            "email": email, "uuid": uid, "tags": ["vless-ws"], "enable": True,
            "expiry_ms": expiry, "total_bytes": limit,
        })
        if not response.get("active"):
            raise PanelError("Пробный ключ не активен / Test key is inactive")
        return {"link": link, "expiry_ms": expiry, "total_bytes": limit}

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


def ws_uuid(uid: str, host: str, path: str) -> str:
    # Keep the primary REALITY credential out of the TLS terminator.
    # The standalone agent implements the same domain-separated derivation.
    label = ("vpn-seller/ws/v1/" + host + path).encode("ascii")
    digest = hmac.new(uuidlib.UUID(uid).bytes, label, hashlib.sha256).digest()
    return str(uuidlib.UUID(bytes=digest[:16], version=4))


def ws_link(ws: dict, uid: str, remark: str) -> str:
    host, path = str(ws.get("host") or ""), str(ws.get("path") or "")
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", v) for v in labels)
            or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]+", labels[-1])
            or not re.fullmatch(r"/[A-Za-z0-9_-]{8,64}", path)):
        raise PanelError("invalid WSS domain or path")
    key = ws_uuid(uid, host, path)
    q = {"type": "ws", "security": "tls", "encryption": "none", "host": host,
         "sni": host, "path": path, "fp": "chrome", "alpn": "http/1.1"}
    return f"vless://{key}@{host}:443?{urlencode(q, quote_via=quote)}#{quote(remark)}"


def share_link(ib: dict, uid: str, host: str, remark: str) -> str:
    if ib.get("id") == "vless-ws":
        if ib.get("network") != "ws" or ib.get("security") != "tls":
            raise PanelError("WSS requires TLS")
        return ws_link(ib, uid, remark)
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


def _exit_entries(panel: NodePanel) -> list[dict]:
    info = panel.info(fresh=True)
    if info.get("role") != "exit":
        raise PanelError("the exit server is itself a bridge — pick a plain one")
    by_id = {ib.get("id"): ib for ib in info.get("inbounds") or []}
    choices = [by_id[t] for t in REALITY_TAGS if by_id.get(t, {}).get("enable")]
    if not choices:
        raise PanelError("the exit server has no way in turned on")
    for ib in choices:
        if (ib.get("protocol") != "vless" or ib.get("security") != "reality"
                or ib.get("network") != ib["id"].split("-")[1] or not ib.get("pbk")
                or not ib.get("sni") or not 1 <= int(ib.get("port") or 0) <= 65535):
            raise PanelError("exit must provide VLESS + REALITY")
    return choices


def _route(panel: NodePanel, ib: dict, uid: str) -> dict:
    return {"server_id": panel.server.id, "address": panel.host, "port": int(ib["port"]), "uuid": uid,
            "public": ib["pbk"], "short_id": ib.get("sid", ""), "sni": ib["sni"],
            "fp": ib.get("fp") or "chrome", "network": ib["network"],
            "path": ib.get("path") or "/", "mode": ib.get("mode") or "auto"}


def _service(bridge, tags: list[str], previous: dict | None) -> dict:
    # Keep the working credential until the bridge has actually switched.
    # Updating a bridge in place used to revoke its own UUID before the restart.
    return {"email": f"{CHAIN_PREFIX}{bridge.id}",
            "uuid": previous["uuid"] if previous else str(uuidlib.uuid4()),
            "enable": True, "expiry_ms": 0, "total_bytes": 0, "tags": tags,
            "comment": f"chain from {getattr(bridge, 'name', '')}"[:120]}


def link_chain(bridge, exit_server, timeout: float = 20.0, *, backup=None, shop_url: str = "") -> dict:
    """Optionally compare two REALITY routes. Same exit ID means two transports."""
    if bridge.id == exit_server.id or (backup and backup.id == bridge.id):
        raise PanelError("a server cannot be its own exit")
    b = NodePanel(bridge, timeout=timeout)
    bridge_info = b.info(fresh=True)
    current = bridge_info.get("chain") or {}
    dual = backup is not None
    same = dual and backup.id == exit_server.id
    if dual:
        if not bridge_info.get("dual_route"):
            raise PanelError("update the bridge agent before enabling automatic selection")
        parts = urlsplit(shop_url)
        if (parts.scheme != "https" or not parts.hostname or parts.path not in ("", "/")
                or parts.username is not None or parts.query or parts.fragment):
            raise PanelError("set PUBLIC_URL to the HTTPS origin of the shop")
    panels = [NodePanel(exit_server, timeout=timeout)]
    if dual and not same:
        panels.append(NodePanel(backup, timeout=timeout))
    if len({(n.host, n.port) for n in [b, *panels]}) != 1 + len(panels):
        raise PanelError("bridge and exit nodes must be distinct")
    choices = [_exit_entries(x) for x in panels]
    if same and len(choices[0]) < 2:
        raise PanelError("enable both XHTTP and TCP on this exit")
    email = f"{CHAIN_PREFIX}{bridge.id}"
    before = [x._call("GET", "/api/client?email=" + email, ok404=True) for x in panels]
    # A deleted bridge ID can be reused by SQLite. Only reuse credentials
    # when this bridge actually points at the matching exit.
    live = [current, current.get("backup") or {}]
    wanted = []
    for x, ways, old in zip(panels, choices, before):
        linked = any(r.get("address") == x.host and r.get("server_id", x.server.id) == x.server.id
                     for r in live)
        tags = [ib["id"] for ib in ways[:2 if same else 1]]
        wanted.append(_service(bridge, tags, old if linked else None))
    request = _route(panels[0], choices[0][0], wanted[0]["uuid"])
    if dual:
        other = _route(panels[-1], choices[-1][1 if same else 0], wanted[-1]["uuid"])
        if (request["address"], request["port"]) == (other["address"], other["port"]):
            raise PanelError("choose two different exit endpoints")
        request.update(backup=other, probe_url=shop_url.rstrip("/") + "/health")

    changed = []
    switching = False
    try:
        for x, old, spec in zip(panels, before, wanted):
            stage = dict(spec)
            if old:
                # Do not close the old transport before committing the new one.
                stage["tags"] = list(dict.fromkeys((old.get("tags") or list(REALITY_TAGS)) + spec["tags"]))
                if all(stage[k] == old.get(k) for k in stage):
                    continue
            changed.append((x, old))
            x._call("POST", "/api/clients/ensure", stage)
        switching = True
        result = b.set_chain(request)
    except PanelError as e:
        # A transport timeout during commit is ambiguous. Never revoke a key
        # possibly used by the live bridge. Retrying reuses the service client.
        if not switching or (bridge_info.get("config_rollback") and isinstance(e, NodeRejected)):
            incomplete = False
            for x, old in reversed(changed):
                try:
                    if old:
                        x._call("POST", "/api/clients/ensure", old)
                    else:
                        x._call("POST", "/api/clients/delete", {"email": email})
                except PanelError:
                    incomplete = True
            if incomplete:
                raise PanelError("chain change failed, verify exit service credentials") from e
        raise
    for x, old, spec in zip(panels, before, wanted):
        if old and set(old.get("tags") or REALITY_TAGS) - set(spec["tags"]):
            try:
                x._call("POST", "/api/clients/ensure", spec)
            except PanelError:
                result["cleanup_pending"] = True
    return result


def cleanup_chain(bridge, exits: list, timeout: float = 8.0) -> bool:
    """Retire only unused service accounts, after the new route was accepted."""
    if not exits:
        return True
    # Build clients on the calling thread (Server objects may be ORM-backed).
    panels = []
    for x in exits:
        try:
            panels.append(NodePanel(x, timeout=min(timeout, 6.0)))
        except PanelError:
            continue

    def retire(panel):
        try:
            panel._call("POST", "/api/clients/delete", {"email": f"{CHAIN_PREFIX}{bridge.id}"})
            return True
        except PanelError:
            return False

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(retire, panels))
    return len(results) == len(exits) and all(results)


def unlink_chain(bridge, exits: list, timeout: float = 15.0) -> dict:
    res = NodePanel(bridge, timeout=timeout).set_chain({"off": True})
    if not cleanup_chain(bridge, exits, timeout):
        res["cleanup_pending"] = True
    return res
