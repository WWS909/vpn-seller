"""Operator workflow through a local admin API, including delayed responses."""
import json
import os

import pytest

from test_delivery_browser import mobile  # noqa: F401
from test_panel_browser import owner

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="requires Chromium")


@pytest.fixture
def desk(db, mobile):
    from app.models import Device, GB, Transaction, User, now

    first = User(tg_id=837111, first_name="Ольга", username="customer_one", admin_note="Initial note",
                 device_limit=3, traffic_limit=8 * GB, traffic_used=3 * GB, last_node_activity=now() - 100)
    other = User(tg_id=837112, first_name="Alice", username="customer_two")
    db.add_all([first, other])
    db.flush()
    db.add_all([
        Device(user_id=first.id, hwid="phone", nickname="Android " + "X" * 53, os="Android"),
        Device(user_id=first.id, hwid="old", blocked=True),
        Transaction(user_id=first.id, status="paid", amount=99, currency="GBP"),
        Transaction(user_id=first.id, status="processing", amount=550),
        Transaction(user_id=first.id, status="success", amount=350, currency="RUB", paid_at=now()),
        Transaction(user_id=first.id, status="success", amount=10.75, currency="USD", paid_at=now()),
    ])
    db.commit()
    mobile.set_default_timeout(6000)
    mobile.set_viewport_size({"width": 320, "height": 690})
    errors = []
    mobile.on("pageerror", lambda e: errors.append(str(e)))
    yield mobile
    assert not errors


def _open(page, name="Ольга"):
    page.locator("#ulist .click").filter(has_text=name).click()
    page.locator("#drawer.show #customerName").filter(has_text=name).wait_for()


def _delay(page, path):
    page.evaluate("""path => {
        const call = api;
        window.releaseCustomer = null;
        let held = false;
        api = async (url, options) => {
            if (url !== path || held) return call(url, options);
            held = true;
            const result = await call(url, options);
            return new Promise(resolve => window.releaseCustomer = () => resolve(result));
        };
    }""", path)


def test_summary_keeps_currencies_separate_and_opens_scoped_queue(desk):
    from playwright.sync_api import expect

    p = desk
    p.emulate_media(reduced_motion="reduce")
    owner(p, "users")
    _open(p)
    expect(p.locator("#customerMoney b")).to_have_text(["350 RUB", "10,75 USD"])
    expect(p.locator("#customerTrafficMeter")).to_have_js_property("position", 3 / 8)
    expect(p.locator("#customerDeviceCount")).to_have_text("1 / 3")
    expect(p.locator("#customerNav [aria-current]")).to_have_text("Обзор")
    p.locator("#customerDeviceCount").click()
    expect(p.locator("#customerDevices")).to_be_focused()
    p.locator("#customerNav [aria-controls=customerMessage]").click()
    expect(p.locator("#uMsg")).to_be_focused()
    expect(p.locator("#customerNav [aria-current]")).to_have_text("Написать")
    assert p.locator("#drawer").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    p.locator("#customerNav [aria-controls=customerOverview]").click()
    p.locator("[data-queue=paid]").click()
    expect(p.locator("#orderContext")).to_contain_text("837111")
    expect(p.locator("#orderExact")).to_have_value("paid")
    expect(p.locator(".order-open")).to_have_count(1)
    p.locator(".order-user a").click()
    expect(p.locator("#customerName")).to_have_text("Ольга")
    p.keyboard.press("Escape")
    expect(p.locator(".order-user a")).to_be_focused()
    expect(p.locator("#orderExact")).to_have_value("paid")


def test_slow_refresh_save_and_message_keep_later_edits(desk, client, admin, monkeypatch):
    from app import notify
    from playwright.sync_api import expect

    p = desk
    sent = []
    monkeypatch.setattr(notify, "send", lambda uid, body: sent.append((uid, body)) or True)
    owner(p, "users")
    _open(p)
    note, message = p.locator("#customerNote"), p.locator("#uMsg")
    p.locator("[data-ct=note]").click()
    note.fill("Draft one")
    _delay(p, "/users/837111")
    p.locator("#customerRefresh").click()
    p.wait_for_function("!!window.releaseCustomer")
    note.fill("Draft two")
    p.evaluate("releaseCustomer()")
    expect(p.locator("#customerRefresh")).to_be_enabled()
    expect(note).to_have_value("Draft two")
    expect(note).to_be_focused()
    _delay(p, "/users/837111/note")
    p.locator("#saveNote").click()
    p.wait_for_function("!!window.releaseCustomer")
    note.fill("Draft three")
    p.evaluate("releaseCustomer()")
    expect(p.locator("#saveNote")).to_be_enabled()
    assert client.get("/api/admin/users/837111", headers=admin).json()["account"]["note"] == "Draft two"
    _delay(p, "/users/837111/action")
    message.fill("First message")
    p.locator("#sendCustomerMessage").click()
    p.wait_for_function("!!window.releaseCustomer")
    message.fill("Next message")
    p.evaluate("releaseCustomer()")
    expect(p.locator("#sendCustomerMessage")).to_be_enabled()
    expect(message).to_have_value("Next message")
    expect(note).to_have_value("Draft three")
    assert sent == [(837111, "First message")]
    p.keyboard.press("Escape")
    _open(p, "Alice")
    p.locator("[data-ct=note]").click()
    expect(note).to_have_value("")
    expect(message).to_have_value("")
    p.keyboard.press("Escape")
    _open(p)
    p.locator("[data-ct=note]").click()
    expect(note).to_have_value("Draft three")
    expect(message).to_have_value("Next message")
    p.evaluate("showLogin()")
    p.locator("#loginPass").fill("correct-horse-battery")
    p.locator(".lcard button").click()
    _open(p)
    p.locator("[data-ct=note]").click()
    expect(note).to_have_value("Draft two")
    expect(message).to_have_value("")


def test_english_note_conflict_and_staff_permissions(desk, client, admin):
    from conftest import tg
    from playwright.sync_api import expect

    p = desk
    staff = 837120
    assert client.post("/api/admin/team", headers=admin, json={"tg_id": staff, "sections": ["people"]}).is_success
    token = client.post("/api/admin/tg-login", headers=tg(staff)).json()["token"]
    p.add_init_script(f"""localStorage.setItem('kn_admin_lang','en');
        sessionStorage.setItem('kn_admin',{json.dumps(token)});""")
    p.goto("http://shop.test/admin#users")
    _open(p)
    expect(p.locator("#customerMoney b")).to_have_text(["350 RUB", "10.75 USD"])
    expect(p.locator(".customer-queue")).to_contain_text("Awaiting delivery")
    expect(p.locator("#clientOrders,[data-queue],[data-ct=offers],#customerOrders a[href]")).to_have_count(0)
    p.locator("[data-ct=note]").click()
    p.locator("#customerNote").fill("Local text")
    assert client.put("/api/admin/users/837111/note", headers=admin, json={"note": "Remote text"}).is_success
    p.locator("#saveNote").click()
    expect(p.locator("#customerNoteConflict")).to_be_visible()
    expect(p.locator("#customerNote")).to_have_value("Local text")
    p.locator("#customerNoteConflict summary").click()
    expect(p.locator("#customerNoteConflict p")).to_have_text("Remote text")
    assert p.locator("#drawer").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    p.locator("#customerNoteConflict button").click()
    expect(p.locator("#customerNote")).to_have_value("Remote text")
    expect(p.locator("#saveNote")).to_be_disabled()


def test_destructive_actions_ask_for_the_right_customer_and_failed_send_is_retained(desk, db, monkeypatch):
    from app import access, notify
    from app.models import Device, User
    from playwright.sync_api import expect

    monkeypatch.setattr(access, "push", lambda *args, **kwargs: {"ok": 0, "failed": 0})
    monkeypatch.setattr(notify, "send", lambda *args: False)
    p = desk
    owner(p, "users")
    _open(p)
    questions, posts = [], []
    p.on("request", lambda r: posts.append(r.post_data_json["action"])
         if r.method == "POST" and r.url.endswith("/action") else None)

    def confirm(dialog):
        questions.append(dialog.message)
        if len(questions) <= 2:
            dialog.dismiss()
        else:
            dialog.accept()

    p.on("dialog", confirm)
    p.locator("#blockCustomer").click()
    p.locator("#clearCustomerDevices").click()
    assert not posts and len(questions) == 2
    p.locator("#uMsg").fill("Keep if undelivered")
    p.locator("#sendCustomerMessage").click()
    expect(p.locator("#messageStatus")).to_have_text("Не доставлено")
    p.locator("#clearCustomerDevices").click()
    expect(p.locator("#clearCustomerDevices")).to_have_count(0)
    p.locator("#blockCustomer").click()
    expect(p.locator("#blockCustomer")).to_have_count(0)
    expect(p.locator("#uMsg")).to_have_value("Keep if undelivered")
    assert len(questions) == 4 and all("837111" in q and "Ольга" in q for q in questions)
    assert posts == ["message", "clear_devices", "block"]
    db.expire_all()
    assert db.query(User).filter_by(tg_id=837111).one().is_blocked
    assert db.query(Device).count() == 0


def test_late_send_cannot_clear_another_customers_draft(desk, monkeypatch):
    from app import notify
    from playwright.sync_api import expect

    p = desk
    sent = []
    monkeypatch.setattr(notify, "send", lambda uid, body: sent.append((uid, body)) or True)
    owner(p, "users")
    _open(p)
    _delay(p, "/users/837111/action")
    p.locator("#uMsg").fill("Only for the first customer")
    p.locator("#sendCustomerMessage").click()
    p.wait_for_function("!!window.releaseCustomer")
    p.keyboard.press("Escape")
    _open(p, "Alice")
    p.locator("#uMsg").fill("Draft for another person")
    p.evaluate("releaseCustomer()")
    p.wait_for_function("customerWrites.size === 0")
    expect(p.locator("#customerName")).to_have_text("Alice")
    expect(p.locator("#uMsg")).to_have_value("Draft for another person")
    p.locator("#sendCustomerMessage").focus()
    p.keyboard.press("Tab")
    expect(p.locator("#customerRefresh")).to_be_focused()
    p.keyboard.press("Shift+Tab")
    expect(p.locator("#sendCustomerMessage")).to_be_focused()
    p.keyboard.press("Escape")
    _open(p)
    expect(p.locator("#uMsg")).to_have_value("")
    assert sent == [(837111, "Only for the first customer")]
