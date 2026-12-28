import json
import os
import pytest
from conftest import init_data
from e2e.e2e import STUB
from test_delivery_browser import mobile  # noqa:F401
from test_android_release import URL, DOC, message

pytestmark=pytest.mark.skipif(not os.getenv("CHROME_PATH"),reason="set CHROME_PATH for mobile browser")


def test_download_entry_in_original_theme_and_owner_panel(client, admin, mobile, monkeypatch):
    from app import notify
    from playwright.sync_api import expect
    monkeypatch.setattr(notify,"_me",{"username":"shop_test_bot"})
    assert client.post("/api/admin/settings",headers=admin,json={"layout":"flow","brand_name":"FURAI VPN","theme_mode":"dark","splash":"0"}).is_success
    assert client.post("/api/admin/android-release",headers=admin,json={"version":"0.8.0","url":URL}).is_success
    message(client,9501,999,caption="/apk_publish 0.8.0",doc=DOC)
    mobile.add_init_script(STUB % {"init":json.dumps(init_data(86232)),"scheme":'"dark"',"user":json.dumps({"id":86232,"language_code":"ru"})}+"""
      window.__apkOpened=[];
      Telegram.WebApp.openTelegramLink = u=>window.__apkOpened.push(u);
      Telegram.WebApp.openLink = u=>window.__apkOpened.push(u);
    """)
    mobile.route("**/telegram-web-app.js", lambda route: route.fulfill(body="",content_type="application/javascript"))
    mobile.goto("http://shop.test/app")
    mobile.wait_for_function("() => CFG?.android_release?.version === '0.8.0'")
    entry=mobile.locator("#quickRows button[onclick='sheetAndroidDownload()']")
    expect(entry).to_have_count(1)
    expect(entry).to_be_visible()
    entry.click()
    expect(mobile.locator("#apkTelegram")).to_be_visible()
    expect(mobile.locator("#apkWebsite")).to_be_visible()
    if os.getenv("APK_SCREENSHOT"):
        mobile.screenshot(path=os.environ["APK_SCREENSHOT"], animations="disabled")
    mobile.locator("#apkTelegram").click()
    assert mobile.evaluate("window.__apkOpened.at(-1)") == "https://t.me/shop_test_bot?start=android_app"
    mobile.locator("#apkWebsite").click()
    assert mobile.evaluate("window.__apkOpened.at(-1)") == URL
    mobile.goto("http://shop.test/admin#settings")
    mobile.locator("#loginPass").fill("correct-horse-battery")
    mobile.locator(".lcard button").click()
    expect(mobile.locator("#apkVersion")).to_have_value("0.8.0")
    expect(mobile.locator("#apkUrl")).to_have_value(URL)
    expect(mobile.locator("#androidReleaseCard")).to_contain_text("FURAI-0.8.0.apk")


def test_download_stays_accessible_with_home_shortcuts_disabled_and_disappears_when_off(client, admin, mobile, monkeypatch):
    from app import notify
    from playwright.sync_api import expect
    monkeypatch.setattr(notify,"_me",{"username":"shop_test_bot"})
    assert client.post('/api/admin/settings',headers=admin,json={'layout':'flow','brand_name':'FURAI VPN','home_shortcuts':'0','splash':'0'}).is_success
    assert client.post('/api/admin/android-release',headers=admin,json={'version':'0.8.0','url':URL}).is_success
    mobile.add_init_script(STUB % {'init':json.dumps(init_data(86233)),'scheme':'"dark"','user':json.dumps({'id':86233,'language_code':'ru'})})
    mobile.route('**/telegram-web-app.js',lambda route:route.fulfill(body='',content_type='application/javascript'))
    mobile.goto('http://shop.test/app')
    mobile.wait_for_function("() => CFG?.android_release?.version === '0.8.0'")
    expect(mobile.locator('#homeShortcuts')).to_be_hidden()
    mobile.locator('button[onclick="sheetProfile()"]').click()
    entry=mobile.locator('#sheet button[onclick="sheetAndroidDownload()"]')
    expect(entry).to_be_visible()
    entry.click()
    expect(mobile.locator('#apkWebsite')).to_be_visible()
    assert client.delete('/api/admin/android-release',headers=admin).is_success
    mobile.reload()
    mobile.wait_for_function('() => CFG && CFG.android_release === null')
    mobile.locator('button[onclick="sheetProfile()"]').click()
    expect(mobile.locator('#sheet button[onclick="sheetAndroidDownload()"]')).to_have_count(0)
    expect(mobile.locator('#sheet button[onclick="sheetReviews()"]')).to_be_visible()


def test_owner_apk_status_refresh_keeps_draft_and_disable_uses_confirmation(client, admin, mobile, monkeypatch):
    from app import notify
    from playwright.sync_api import expect
    from test_panel_browser import owner

    monkeypatch.setattr(notify,"_me",{})
    original=notify.call
    def unavailable(method,payload=None,timeout=15):
        if method=="getMe":return {"ok":False,"description":"Temporary outage"}
        return original(method,payload,timeout)
    monkeypatch.setattr(notify,"call",unavailable)
    message(client,9512,999,caption="/apk_publish 0.8.0",doc=DOC)
    owner(mobile,"settings")
    expect(mobile.locator("#apkState")).to_contain_text("Ожидаем данные бота")
    expect(mobile.locator("#apkState")).to_contain_text("Кнопка скрыта")
    mobile.locator("#apkVersion").fill("0.9.0")
    mobile.locator("#apkUrl").fill("https://downloads.example.com/future.apk")
    monkeypatch.setattr(notify,"_me",{"username":"shop_test_bot"})
    mobile.get_by_role("button",name="Обновить статус").click()
    expect(mobile.locator("#apkState")).to_contain_text("Скачивание доступно")
    expect(mobile.get_by_role("link",name="Проверить в боте")).to_have_attribute("href","https://t.me/shop_test_bot?start=android_app")
    expect(mobile.locator("#apkVersion")).to_have_value("0.9.0")
    expect(mobile.locator("#apkUrl")).to_have_value("https://downloads.example.com/future.apk")
    # The first genuine confirmation is declined; the document remains active.
    mobile.once("dialog", lambda d:d.dismiss())
    mobile.get_by_role("button",name="Отключить скачивание").click()
    expect(mobile.locator("#apkState")).to_contain_text("Скачивание доступно")
    assert client.get("/api/admin/android-release",headers=admin).json()["file"] == DOC["file_name"]
    mobile.once("dialog", lambda d:d.accept())
    mobile.get_by_role("button",name="Отключить скачивание").click()
    expect(mobile.locator("#apkState")).to_contain_text("Кнопка скрыта")
    assert client.get("/api/admin/android-release",headers=admin).json()["file"] == ""
