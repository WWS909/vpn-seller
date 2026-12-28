"""Narrow-screen device management with real API data and simulated lost replies."""
import os

import pytest

from conftest import tg
from test_delivery_browser import mobile  # noqa: F401
from test_mobile_account_browser import open_shop, shot
from test_mobile_auth import _active_user

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for Mini App tests")


def open_devices(p, client, admin, db, *, removed=(), lang="ru", limit=5):
    from app.models import Device, now

    assert client.get("/api/app/me", headers=tg(7301, lang=lang)).is_success
    user = _active_user(db, limit=limit)
    for i, model in enumerate(("Phone", "Laptop", "TV", "Tablet", *removed)):
        db.add(Device(user_id=user.id, hwid=f"fixture-{i}", model=model, os="Android",
                      blocked=i >= 4, last_seen=now()-i*3600, user_agent="Happ/3"))
    db.commit()
    p.set_viewport_size({"width": 320, "height": 680})
    open_shop(p, client, admin, lang=lang, scheme="dark" if lang == "ru" else "light")


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_search_and_sort_both_device_lists(client, admin, mobile, db, lang):
    from playwright.sync_api import expect

    p = mobile
    open_devices(p, client, admin, db, removed=("Pixel 10", "Pixel 2", "Ёлка"), lang=lang)
    expect(p.locator("#devSlotStatus")).to_have_text("Свободно мест · 1" if lang == "ru" else "Free slots · 1")
    expect(p.locator("#devScope b")).to_have_text(["7", "4", "3"])
    assert p.locator("#s-devs").evaluate("e=>e.scrollWidth<=e.clientWidth")
    shot(p, "mini-device-hub-" + lang)
    p.locator("#devSort").select_option("name")
    query = p.locator("#devQ")
    query.fill("PIxel   happ")
    expect(p.locator("#devCount")).to_have_text("2 из 7" if lang == "ru" else "2 of 7")
    expect(p.locator("#devList")).to_be_hidden()
    expect(p.locator("#devRemoved .device-name b:visible")).to_have_text(["Pixel 2", "Pixel 10"])
    p.locator('[data-dev-scope="active"]').click()
    expect(p.locator("#devNoMatch")).to_be_visible()
    p.locator("#devReset").click()
    expect(query).to_be_focused()
    expect(query).to_have_value("")
    expect(p.locator("#devSort")).to_have_value("name")
    p.locator('[data-dev-scope="removed"]').click()
    query.fill("елКА")
    p.evaluate("loadAll()")
    expect(query).to_be_focused()
    expect(p.locator('[data-dev-scope="removed"]')).to_have_attribute("aria-pressed", "true")
    expect(p.locator("#devRemoved .device-name b:visible")).to_have_text(["Ёлка"])


def test_search_survives_move_to_removed_and_back(client, admin, mobile, db):
    from playwright.sync_api import expect

    p = mobile
    open_devices(p, client, admin, db, limit=4)
    query = p.locator("#devQ")
    query.fill("laptop")
    p.locator("#devList .row:visible .x").click()
    expect(p.locator("#devRemoved .device-name")).to_contain_text("Laptop")
    expect(query).to_be_visible()
    expect(query).to_have_value("laptop")
    expect(p.locator("#devCount")).to_have_text("1 из 4")
    expect(p.locator("#devSlotStatus")).to_have_text("Свободно мест · 1")
    p.locator("#devRemoved button.btn").click()
    expect(p.locator("#devScope")).to_be_hidden()
    expect(p.locator("#devList .device-name:visible")).to_contain_text("Laptop")
    expect(p.locator("#devSlotStatus")).to_have_text("Свободных мест нет")
    expect(query).to_have_value("laptop")
    p.locator("#devList .device-name:visible").evaluate("e=>{window.originalDevice=e;e.focus()}")
    p.evaluate("loadAll()")
    assert p.evaluate("originalDevice.isConnected && document.activeElement===originalDevice")


def test_missing_reply_rechecks_without_repeating_removal(client, admin, mobile, db):
    from playwright.sync_api import expect

    p = mobile
    open_devices(p, client, admin, db)
    p.evaluate("""() => {
      const call=API.call.bind(API);
      window.removals=0;
      API.call=async (path, options)=>{
        const response=await call(path,options);
        if(path.endsWith('/forget')){ ++removals; return {}; }
        return response;
      };
    }""")
    p.locator("#devList .row .x").first.click()
    expect(p.locator("#devError")).to_contain_text("Нет подтверждения")
    expect(p.locator("#devList .device-name")).to_have_count(4)
    p.route("**/api/app/me", lambda route: route.fulfill(status=503, json={}), times=1)
    p.locator("#devCheck").click()
    expect(p.locator("#devError")).to_contain_text("Список не обновился")
    expect(p.locator("#devCheck")).to_be_focused()
    expect(p.locator("#devList .device-name")).to_have_count(4)
    p.locator("#devCheck").click()
    expect(p.locator("#devFeedback")).to_be_hidden()
    expect(p.locator("#devList .device-name")).to_have_count(3)
    expect(p.locator("#devRemoved .device-name")).to_have_count(1)
    assert p.evaluate("removals") == 1


def test_rename_keeps_draft_during_slow_response(client, admin, mobile, db):
    from playwright.sync_api import expect

    p = mobile
    open_devices(p, client, admin, db)
    p.evaluate("""() => {
      const call=API.call.bind(API);
      API.call=async (path, options)=>{
        const response=await call(path,options);
        if(path.endsWith('/name') && !window.finishSave){
          await new Promise(resolve=>window.finishSave=resolve);
        }
        return response;
      };
    }""")
    name = p.locator("#devList .device-name").first
    name.click()
    field = p.locator("#deviceNameInput")
    submit = p.locator("#deviceNameForm button[type=submit]")
    field.fill("Первое имя")
    submit.click()
    p.wait_for_function("!!window.finishSave")
    field.fill("Второе имя")
    p.evaluate("finishSave()")
    expect(name).to_contain_text("Первое имя")
    expect(field).to_be_visible()
    expect(field).to_have_value("Второе имя")
    submit.click()
    expect(name).to_contain_text("Второе имя")
    expect(name).to_be_focused()


def test_renaming_last_match_recovers_focus(client, admin, mobile, db):
    from playwright.sync_api import expect

    p = mobile
    open_devices(p, client, admin, db)
    name = p.locator("#devList .device-name").first
    field = p.locator("#deviceNameInput")
    submit = p.locator("#deviceNameForm button[type=submit]")
    name.click()
    field.fill("Работа")
    p.route("**/api/app/devices/*/name", lambda route: route.fulfill(json={}), times=1)
    submit.click()
    expect(p.locator("#deviceNameError")).to_contain_text("Нет подтверждения")
    expect(name).to_contain_text("Phone")
    expect(field).to_have_value("Работа")
    submit.click()
    expect(name).to_contain_text("Работа")
    expect(p.locator("#devFeedback")).to_be_hidden()
    p.locator("#devQ").fill("Работа")
    name.click()
    field.fill("Дом")
    submit.click()
    expect(p.locator("#devReset")).to_be_focused()
    p.locator("#devReset").click()
    expect(name).to_contain_text("Дом")
    expect(p.locator("#devQ")).to_be_focused()


def test_removed_limit_and_failed_restore_preserve_selection(client, admin, mobile, db):
    from playwright.sync_api import expect

    p = mobile
    open_devices(p, client, admin, db, limit=4, removed=[f"Old {i}" for i in range(21)])
    scope = p.locator('[data-dev-scope="removed"]')
    scope.click()
    expect(p.locator("#devRemoved .device-name")).to_have_count(20)
    expect(p.locator("#devRemovedNote")).to_be_visible()
    p.locator("#devQ").fill("Old 20")
    expect(p.locator("#devNoMatch")).to_be_visible()
    expect(p.locator("#devRemovedNote")).to_be_visible()
    p.locator("#devQ").fill("Old 19")
    p.locator("#devRemoved button.btn:visible").click()
    expect(p.locator("#devError")).to_contain_text("Все места заняты")
    expect(p.locator("#devRemoved button.btn:visible")).to_be_enabled()
    expect(p.locator("#devCount")).to_have_text("1 из 20")
    expect(scope).to_have_attribute("aria-pressed", "true")
    expect(p.locator("#devQ")).to_have_value("Old 19")
