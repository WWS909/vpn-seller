"""APK distribution uses only owner-selected metadata; no actual file or network fetch."""
from __future__ import annotations

import json
from conftest import Fake, init_data, tg
from test_bot_logic import _bot


URL = "https://downloads.example.com/FURAI-0.8.0.apk"
FILE_ID = "TEST-file-id_0123456789"
DOC = {"file_id": FILE_ID, "file_name": "FURAI-0.8.0.apk", "file_size": 44 * 1024 * 1024,
       "mime_type": "application/vnd.android.package-archive"}


def message(client, n, uid, *, text=None, caption=None, doc=None, group=False):
    m = {"message_id": n, "from": {"id": uid, "language_code": "ru"},
         "chat": {"id": -10012345 if group else uid, "type": "group" if group else "private"}}
    if text is not None:
        m["text"] = text
    if caption is not None:
        m["caption"] = caption
    if doc is not None:
        m["document"] = doc
    assert _bot(client, {"update_id": n, "message": m}).status_code == 200


def test_owner_explicit_document_release_and_private_delivery(client, admin, db, monkeypatch):
    from app import notify, android_release
    monkeypatch.setattr(notify, "_me", {"username": "shop_test_bot"})
    cfg = lambda: client.get("/api/app/config").json()["android_release"]
    assert cfg() is None
    message(client, 9101, 999, doc=DOC)  # bare APK doesn't publish
    message(client, 9102, 101, caption="/apk_publish 0.8.0", doc=DOC)  # ordinary customer
    message(client, 9103, 999, caption="/apk_publish 0.8.0", doc=DOC, group=True)
    message(client, 9104, 999, caption="/apk_publish 0.8.0", doc={**DOC, "file_size": android_release.MAX_APK + 1})
    message(client, 9105, 999, caption="/apk_publish 0.8.0", doc={**DOC, "file_name": "fire.exe"})
    assert cfg() is None
    message(client, 9106, 999, caption="/apk_publish 0.8.0", doc=DOC)
    active = {"version": "0.8.0", "url": "", "telegram": "https://t.me/shop_test_bot?start=android_app", "size": DOC["file_size"]}
    assert cfg() == active
    assert not Fake.sent("sendDocument")
    message(client, 9111, 999, caption="/apk_publish broken", doc=DOC)
    message(client, 9112, 999, caption="/apk_publish 0.9.0", doc={**DOC,"file_name":"bad.zip"})
    assert cfg() == active
    assert FILE_ID not in json.dumps(client.get("/api/app/config").json())
    assert FILE_ID not in json.dumps(client.get("/api/admin/settings", headers=admin).json())
    assert FILE_ID not in json.dumps(client.get("/api/admin/android-release", headers=admin).json())
    before = len(Fake.sent("sendDocument"))
    message(client, 9107, 101, text="/start android_app", group=True)
    assert len(Fake.sent("sendDocument")) == before
    message(client, 9108, 101, text="/android_app")
    assert Fake.sent("sendDocument")[-1]["chat_id"] == 101
    assert Fake.sent("sendDocument")[-1]["document"] == FILE_ID
    assert not Fake.sent("getFile")
    message(client, 9109, 999, text="/apk_off")
    assert cfg() is None
    message(client, 9110, 101, text="/android_app")
    assert len(Fake.sent("sendDocument")) == before + 1


def test_url_fallback_and_bot_change(client, admin, db, monkeypatch):
    from app import notify, android_release
    from app.config import settings
    monkeypatch.setattr(notify, "_me", {"username":"shop_test_bot"})
    assert client.post("/api/admin/android-release", headers=admin, json={"version":"0.8.0", "url":URL}).is_success
    message(client, 9211, 999, caption="/apk_publish 0.8.0", doc=DOC)
    assert client.get("/api/app/config").json()["android_release"]["url"] == URL
    original = notify.call
    def failed_file(method, payload=None, timeout=15):
        if method == "sendDocument":
            return {"ok": False}
        return original(method, payload, timeout)
    monkeypatch.setattr(notify, "call", failed_file)
    message(client, 9212, 101, text="/start android_app")
    assert Fake.sent("sendMessage")[-1]["reply_markup"]["inline_keyboard"][0][0]["url"] == URL
    monkeypatch.setattr(settings, "bot_token", "987654:TEST-other-bot")
    assert android_release.release(db).get("file_id") is None
    assert android_release.public(db)["telegram"] == ""
    monkeypatch.setattr(settings, "bot_token", "123456:TEST-token-for-shop")
    assert android_release.release(db)["file_id"] == FILE_ID
    newer = "https://downloads.example.com/FURAI-0.9.0.apk"
    out = client.post("/api/admin/android-release", headers=admin, json={"version":"0.9.0", "url":newer}).json()
    assert out["version"] == "0.9.0" and out["file"] == ""
    assert client.delete("/api/admin/android-release", headers=admin).is_success
    assert android_release.public(db) is None


def test_url_validation_and_owner_role(client, admin, db):
    from app import auth
    from app.models import TeamMember
    from app import android_release
    invalid = ["http://example.com/a.apk", "https://localhost/a.apk", "https://127.0.0.1/a.apk",
               "https://example.com/a.zip", "https://user:pass@example.com/a.apk",
               "https://example.com/a.apk?secret=1", "https://example.com/a.apk#token",
               "javascript:alert(1)", "https://example.com:444/a.apk", "https://127.1/a.apk", "https://foo..example.com/a.apk"]
    for url in invalid:
        assert client.post("/api/admin/android-release", headers=admin, json={"version":"0.8.0", "url":url}).status_code == 400
    assert client.post("/api/admin/android-release", json={"version":"0.8.0", "url":URL}).status_code == 401
    db.add(TeamMember(tg_id=43210, name="Helper", sections="system"))
    db.commit()
    staff = {"Authorization": "Bearer " + auth.create_token("helper", team_tg=43210)}
    assert client.post("/api/admin/android-release", headers=staff, json={"version":"0.8.0", "url":URL}).status_code == 403
    assert client.get("/api/admin/android-release", headers=staff).status_code == 403
    client.post("/api/admin/settings", headers=staff, json={android_release.KEY:json.dumps({"version":"0.8.0","url":URL})})
    assert android_release.release(db) == {}


def test_bot_welcome_and_callback_only_in_private_chat(client, admin, monkeypatch):
    from app import notify
    monkeypatch.setattr(notify, "_me", {"username":"shop_test_bot"})
    message(client, 9301, 999, caption="/apk_publish 0.8.0", doc=DOC)
    message(client, 9302, 102, text="/start")
    buttons = [b for row in Fake.sent("sendMessage")[-1]["reply_markup"]["inline_keyboard"] for b in row]
    assert any(b.get("callback_data") == "android:download" for b in buttons)
    def click(n, chat_id, kind):
        cq={"id":str(n), "from":{"id":102,"language_code":"ru"},"data":"android:download",
            "message":{"message_id":1,"chat":{"id":chat_id,"type":kind}}}
        assert _bot(client, {"update_id":n,"callback_query":cq}).status_code == 200
    before=len(Fake.sent("sendDocument"))
    click(9303,-10012345,"group")
    assert len(Fake.sent("sendDocument")) == before
    click(9304,102,"private")
    assert Fake.sent("sendDocument")[-1]["document"] == FILE_ID


def test_custom_brand_recovers_apk_handoff_after_cold_cache(client, admin, db, monkeypatch):
    from app import jobs, notify

    monkeypatch.setattr(notify, "_me", {})
    assert client.post("/api/admin/settings", headers=admin, json={"brand_name": "FURAI VPN"}).is_success
    original = notify.call
    attempts = []

    def intermittent(method, payload=None, timeout=15):
        if method == "getMe":
            attempts.append(method)
            if len(attempts) == 1:
                return {"ok": False, "description": "Temporary outage"}
            return {"ok": True, "result": {"username": "shop_test_bot", "first_name": "Default Bot"}}
        return original(method, payload, timeout)

    monkeypatch.setattr(notify, "call", intermittent)
    def config():
        return client.get("/api/app/config").json()

    jobs.job_bot_identity(db)
    message(client, 9401, 999, caption="/apk_publish 0.8.0", doc=DOC)
    assert config()["android_release"] is None
    message(client, 9402, 101, text="/android_app")
    assert Fake.sent("sendDocument")[-1]["document"] == FILE_ID
    assert attempts == ["getMe"]

    jobs.job_bot_identity(db)
    jobs.job_bot_identity(db)   # successful lookup must stay cached
    current = config()
    assert current["brand"] == "FURAI VPN"
    assert current["android_release"]["telegram"] == "https://t.me/shop_test_bot?start=android_app"
    assert attempts == ["getMe", "getMe"]  # no blocking Telegram request on config read


def test_owner_status_distinguishes_document_mini_app_and_bot_change(client, admin, db, monkeypatch):
    from app import notify
    from app.config import settings

    monkeypatch.setattr(notify, "_me", {})
    status = lambda: client.get("/api/admin/android-release", headers=admin).json()
    assert status()["telegram_state"] == "not_configured" and not status()["mini_app"]
    message(client, 9511, 999, caption="/apk_publish 0.8.0", doc=DOC)
    waiting = status()
    assert waiting["telegram_state"] == "waiting_identity" and not waiting["mini_app"]
    assert waiting["file"] == DOC["file_name"] and waiting["telegram_url"] == ""
    assert client.post("/api/admin/android-release", headers=admin,
                       json={"version":"0.8.0","url":URL}).is_success
    assert status()["mini_app"] and status()["telegram_state"] == "waiting_identity"
    monkeypatch.setattr(notify, "_me", {"username":"shop_test_bot"})
    ready = status()
    assert ready["telegram_state"] == "ready" and ready["mini_app"]
    assert ready["telegram_url"] == "https://t.me/shop_test_bot?start=android_app"
    assert FILE_ID not in json.dumps(ready)
    monkeypatch.setattr(settings, "bot_token", "987654:TEST-other-bot")
    stale = status()
    assert stale["telegram_state"] == "needs_reupload" and stale["mini_app"]
    assert stale["telegram_url"] == "" and stale["file"] == ""
    assert client.delete("/api/admin/android-release", headers=admin).is_success
    assert status()["telegram_state"] == "not_configured" and not status()["mini_app"]
