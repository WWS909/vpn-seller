"""Bot API webhook, theme file validation, publication and undo."""

import io
import itertools
import json
import os
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import Fake, _Handler
from PIL import Image
from playwright.sync_api import expect
from test_bot_logic import _bot, _press
from test_delivery_browser import mobile  # noqa: F401

ids = itertools.count(850000)
ROOT = Path(__file__).resolve().parents[1]


def message(client, uid=999, chat=None, **kw):
    msg = {"from": {"id": uid, "language_code": "ru"}, "chat": chat or {"type": "private", "id": uid}, **kw}
    return _bot(client, {"update_id": next(ids), "message": msg})


def press(client, data, uid=999):
    return _press(client, next(ids), data, admin_id=uid, cq_id="theme-" + str(next(ids)))


def last(edit=False):
    return Fake.sent("editMessageText" if edit else "sendMessage")[-1]


def buttons(screen):
    return [b for row in screen["reply_markup"]["inline_keyboard"] for b in row]


def action(screen, what="apply"):
    return next(
        b["callback_data"]
        for b in buttons(screen)
        if b.get("callback_data", "").startswith("a:theme:" + what + ":")
    )


def preview(screen):
    url = next(b["web_app"]["url"] for b in buttons(screen) if "web_app" in b)
    assert url.startswith("https://shop.example.com/app?preview=1&theme_preview=")
    return url.split(".com", 1)[1]


def style(**kw):
    return json.dumps(
        {"format": "vpn-seller-theme", "version": 1, "name": "<oops> & 桜", "parts": kw}, ensure_ascii=False
    ).encode()


def doc(name="test.json", **kw):
    return {"file_name": name, "file_id": "fake", **kw}


@pytest.fixture(autouse=True)
def clean(env):
    from app import bot_themes

    bot_themes._drafts.clear()
    yield
    bot_themes._drafts.clear()


@pytest.fixture
def upload(monkeypatch):
    from app import notify

    meta = {
        "path": "documents/file_467.json",
        "bytes": style(layout="flow", accent="#A50029", mode="light", splash="0"),
    }
    old = notify.call
    orig = _Handler.do_GET

    def call(method, payload=None, timeout=15):
        if method != "getFile":
            return old(method, payload, timeout)
        meta["calls"] = meta.get("calls", 0) + 1
        if "fail" in meta:
            return {"ok": False, "description": "TG secret in response"}
        return {
            "ok": True,
            "result": {"file_path": meta["path"], "file_size": meta.get("size", len(meta["bytes"]))},
        }

    def get(self):
        if self.path.startswith("/file/bot"):
            assert self.path.endswith("/" + meta["path"])
            meta["fetches"] = meta.get("fetches", 0) + 1
            self.send_response(meta.get("status", 200))
            if meta.get("contentlength"):
                self.send_header("Content-Length", str(len(meta["bytes"])))
            if meta.get("status") == 302:
                self.send_header("Location", "/redirected")
            self.end_headers()
            self.wfile.write(meta["bytes"])
            return
        if self.path.startswith("/redirected"):
            meta["redirected"] = True
        return orig(self)

    monkeypatch.setattr(_Handler, "do_GET", get)
    monkeypatch.setattr(notify, "call", call)
    return meta


def test_commands(client, db):
    from app import botadmin, core

    botadmin.setup_commands("ru")
    commands = Fake.sent("setMyCommands")
    assert all(m["scope"]["chat_id"] == 999 for m in commands)
    assert any(c["command"] == "theme" for m in commands for c in m["commands"])
    message(client, text="/admin")
    assert any(b.get("callback_data") == "a:theme" for b in buttons(last()))
    message(client, text="/theme@shop_test_bot")
    assert "Оформление" in last()["text"]
    press(client, "a:theme")
    assert "Оформление" in last(True)["text"]
    press(client, "a:theme:sample")
    assert Fake.sent("sendDocument")[-1]["chat_id"] == 999
    assert not Fake.sent("sendDocument")[-1]["zip"]
    assert core.get(db, "layout") == "classic"


def test_security(client, db, upload, monkeypatch):
    from app import bot_themes as t
    from app import config, core, support

    assert client.post("/api/bot/webhook", json={"message": {"document": doc()}}).status_code == 403
    for uid, chat in [
        (33, {"id": 33, "type": "private"}),
        (999, {"id": -10, "type": "group"}),
        (999, {"id": 998, "type": "private"}),
    ]:
        message(client, uid=uid, chat=chat, document=doc())
    monkeypatch.setattr(support, "find_by_ref", lambda *args: object())
    assert not t.document(
        db,
        {
            "from": {"id": 999},
            "chat": {"id": 999, "type": "private"},
            "document": doc(),
            "reply_to_message": {"message_id": 55},
        },
    )
    assert not upload.get("calls") and not t._drafts
    press(client, "a:theme:island", 55)
    assert not t._drafts
    press(client, "a:theme:island")
    confirm = action(last(True))
    monkeypatch.setattr(config.settings, "admin_telegram_ids", {999, 998})
    press(client, confirm, 998)
    press(client, confirm, 55)
    _bot(
        client,
        {
            "callback_query": {
                "from": {"id": 999},
                "id": "c",
                "data": confirm,
                "message": {"message_id": 8, "chat": {"type": "group", "id": -500}},
            }
        },
    )
    assert core.get(db, "layout") == "classic"
    press(client, confirm)
    assert core.get(db, "layout") == "flow"


def test_apply_preview_restore(client, db, upload, admin):
    from app import bot_themes as t
    from app.models import Log

    before = t._state(db)
    prices = client.get("/api/app/config").json()["plans"]
    original = client.get("/app").text
    message(client, document=doc(file_size=len(upload["bytes"])))
    assert upload.get("fetches") == 1
    assert "&lt;oops&gt; &amp;" in last()["text"]
    draft = last()
    path = preview(draft)
    assert client.get(path.replace("preview=1&", "")).status_code == 410
    resp = client.get(path)
    assert resp.status_code == 200 and "no-store" in resp.headers["cache-control"]
    assert 'data-layout="flow"' in resp.text[:800] and "#A50029" in resp.text.upper()
    assert client.get("/app").text == original and t._state(db) == before
    value = action(draft)
    assert len(value.encode()) < 64
    press(client, value)
    assert "Готово" in last(True)["text"]
    assert client.get(path).status_code == 410
    assert 'data-layout="flow"' in client.get("/app").text[:800]
    changed = t._state(db)
    assert changed["theme_accent"] == "#A50029" and changed["theme_preset"] == "custom"
    assert client.get("/api/admin/settings", headers=admin).json()["values"]["layout"] == "flow"
    press(client, value)
    assert db.query(Log).filter_by(action="Bot theme").count() == 1
    t._drafts.clear()
    message(client, text="/theme")
    assert any(b.get("callback_data") == "a:theme:undo" for b in buttons(last()))
    press(client, "a:theme:undo")
    assert client.get(preview(last(True))).text == original
    assert t._state(db) == changed
    press(client, action(last(True)))
    assert t._state(db) == before and client.get("/app").text == original
    assert client.get("/api/app/config").json()["plans"] == prices


def test_cancel_stale_and_conflict(client, db, upload, admin):
    from app import bot_themes as t
    from app import core

    press(client, "a:theme:island")
    first = last(True)
    press(client, action(first, "cancel"))
    assert client.get(preview(first)).status_code == 410
    press(client, action(first))
    assert core.get(db, "layout") == "classic"
    message(client, document=doc())
    second = last()
    t._drafts[999] = replace(t._drafts[999], expires=0)
    assert client.get(preview(second)).status_code == 410
    press(client, action(second))
    assert core.get(db, "layout") == "classic"
    press(client, "a:theme:island")
    third = last(True)
    message(client, document=doc())
    press(client, action(third))
    assert core.get(db, "layout") == "classic"
    assert client.post("/api/admin/settings", headers=admin, json={"layout": "fuji"}).is_success
    assert client.get(preview(last())).status_code == 410
    press(client, action(last()))
    assert core.get(db, "layout") == "fuji"
    press(client, "a:theme:island")
    press(client, action(last(True)))
    assert core.get(db, "layout") == "flow"
    assert client.post("/api/admin/settings", headers=admin, json={"layout": "classic"}).is_success
    press(client, "a:theme:undo")
    assert "заново" in last(True)["text"]


def make_zip(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def logo(color):
    out = io.BytesIO()
    Image.new("RGBA", (24, 24), color).save(out, "PNG")
    return out.getvalue()


def test_zip_publish_and_undo(client, db, upload):
    from app import bot_themes as t

    original = client.get("/app").text
    upload.update(
        bytes=make_zip(
            {"theme.json": style(layout="flow"), "logo.png": logo("green"), "logo-light.png": logo("purple")}
        ),
        path="documents/file_8.zip",
    )
    message(client, document=doc("anything.ZIP"))
    screen = last()
    assert '"themeMark":' in client.get(preview(screen)).text
    assert client.get("/app").text == original and not t._state(db)[t.MARK]
    press(client, action(screen))
    assert '"themeMark":' in client.get("/app").text
    assert '"themeMark":' not in client.get("/admin").text
    assert t.core.get(db, "logo") == ""
    assert set(json.loads(t._state(db)[t.MARK])) == {"dark", "light", "layout"}
    press(client, "a:theme:undo")
    press(client, action(last(True)))
    assert client.get("/app").text == original and not t._state(db)[t.MARK]


def test_zip_rejections_and_examples(client, db):
    from app import bot_themes as t

    state = t._state(db)
    base = {"theme.json": style(layout="flow")}
    for extra in (
        {"../logo.png": logo("blue")},
        {"nested/theme.json": b"{}"},
        {"run.py": b"pass"},
        {"theme.json": b"x" * 32769},
        {"logo.png": b"x" * (t.PNG_LIMIT + 1)},
        {"logo-light.png": logo("red")},
        {"logo.png": b"<svg/>"},
        {"logo.png": b"not PNG"},
    ):
        with pytest.raises(ValueError):
            t.parse(make_zip({**base, **extra}), "zip", state)
    for data in (b"PK", make_zip({}), make_zip(base)[:-5]):
        with pytest.raises(ValueError):
            t.parse(data, "zip", state)
    assert t.parse(make_zip(base), "zip", state)[1]["layout"] == "flow"
    for path in (ROOT / "docs/themes").glob("*.json"):
        name, values = t.parse(path.read_bytes(), "json", state)
        assert name and values.keys() <= t.SCOPE


def test_input_checks(client, db):
    from app import bot_themes as t

    state = t._state(db)
    good = style(preset="sunset", layout="flow")
    assert t.parse(good, "json", state)[1]["theme_accent"] == "#FF7A45"
    assert t.parse((ROOT / "docs/themes/island.json").read_bytes(), "json", state)[1]["layout"] == "flow"
    for data in [
        b"[]",
        b"\xff",
        b"[" * 1200 + b"]" * 1200,
        b" " * 32769,
        good.replace(b'"version": 1', b'"version": true'),
        good.replace(b'"parts":', b'"parts": {}, "parts":'),
        good.replace(b'"parts":', b'"script":"x","parts":'),
        style(),
        style(layout="bad"),
        style(splash=1),
        style(home={}),
        style(stars_rate="0"),
        style(brand_name="test"),
        style(logo="https://evil"),
        style(theme_header_png="1"),
        style(fontCustom="a;alert"),
        style(fontCustom="a\nx"),
        style(top="custom"),
        style(accent="url(x)"),
        style(icons="<svg>"),
        style(font="custom"),
        style(splash_color="url(http://site)"),
        good.replace(b'"layout":', b'"layout":"x","layout":'),
        good.replace(b"<oops>", rb"\ud800"),
    ]:
        with pytest.raises(ValueError):
            t.parse(data, "json", state)
    assert t._state(db) == state


def test_download_limits(client, db, upload):
    from app import bot_themes as t

    before = t._state(db)
    message(client, document=doc(file_size=32769))
    assert not upload.get("calls")
    upload.update(path="../anything")
    message(client, document=doc())
    assert not upload.get("fetches")
    upload.update(path="documents/file_8.json", bytes=b"x" * 40000)
    message(client, document=doc())
    assert not upload.get("fetches")
    upload.update(size=10)
    message(client, document=doc())
    assert upload.get("fetches") == 1 and "слишком большой" in last()["text"]
    upload.update(status=302, bytes=b"ok")
    message(client, document=doc())
    assert not upload.get("redirected")
    upload.update(fail=True)
    message(client, document=doc())
    assert "secret" not in last()["text"] and "не загружена" in last()["text"]
    assert t._state(db) == before


@pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="needs a mobile browser")
def test_mobile_signed(client, db, mobile):
    from conftest import init_data
    from e2e.e2e import STUB

    from app import core

    mobile.add_init_script(
        STUB
        % {
            "init": json.dumps(init_data(999)),
            "user": json.dumps({"id": 999, "language_code": "ru"}),
            "scheme": '"light"',
        }
    )
    press(client, "a:theme:island")
    p = mobile
    errors = []
    calls = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("request", lambda r: calls.append((r.url, r.method, r.headers)) if "/api/" in r.url else None)
    p.goto("http://shop.test" + preview(last(True)))
    expect(p.locator("#flowActions .pri")).to_be_visible(timeout=8000)
    expect(p.locator("#bot-theme-preview")).to_be_visible()
    expect(p.locator(".top .flow-seal")).to_be_visible()
    assert p.evaluate("BOT_THEME_PREVIEW && PREVIEW && !API.live && ME.tg_id===1")
    for x in ("new", "soon", "ended", "active"):
        p.locator("#bot-theme-preview select").select_option(x)
        assert p.evaluate("PREVIEW_STATE") == x
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert calls and all(
        url.endswith("/api/app/config") and method == "GET" and "x-init-data" not in headers
        for url, method, headers in calls
    )
    assert not errors and core.get(db, "layout") == "classic"


def test_sample_is_importable(client, db, monkeypatch, upload):
    from app import bot_themes as t

    old = t.httpx.post
    sample = {}

    def record(url, **kwargs):
        if url.endswith("/sendDocument"):
            sample["bytes"] = kwargs["files"]["document"][1]
        return old(url, **kwargs)

    monkeypatch.setattr(t.httpx, "post", record)
    press(client, "a:theme:sample")
    upload.update(bytes=sample["bytes"])
    message(client, document=doc())
    assert 'data-layout="flow"' in client.get(preview(last())).text[:800]
    press(client, action(last()))
    assert t._state(db)["layout"] == "flow" and t._state(db)["splash_kind"] == "island"


@pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="needs a mobile browser")
def test_editor_json(client, db, mobile, upload):
    from test_panel_browser import owner

    from app import bot_themes as t

    owner(mobile, "look")
    expect(mobile.locator("#exportTheme")).to_be_visible()
    data = mobile.evaluate("themeData('Из панели',currentStyleParts())")
    data["parts"]["accent"] = "#2A5D39"
    data["parts"]["font"] = "golos"
    upload.update(bytes=json.dumps(data).encode())
    message(client, document=doc())
    press(client, action(last()))
    assert t._state(db)["theme_accent"] == "#2A5D39" and t._state(db)["font"] == "golos"


def test_english_menu(client):
    from app import bot_themes as t

    _bot(
        client,
        {
            "update_id": next(ids),
            "message": {
                "from": {"id": 999, "language_code": "en"},
                "chat": {"id": 999, "type": "private"},
                "text": "/theme",
            },
        },
    )
    assert "Mini app themes" in last()["text"]
    _bot(
        client,
        {
            "update_id": next(ids),
            "callback_query": {
                "id": "en",
                "from": {"id": 999, "language_code": "en"},
                "data": "a:theme:island",
                "message": {"message_id": 10, "chat": {"id": 999, "type": "private"}},
            },
        },
    )
    assert "lang=en" in preview(last(True))
    assert "Publish for everyone" in str(buttons(last(True)))
    assert t._drafts[999].title == "Island"
