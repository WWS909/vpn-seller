"""Order triage and read-only navigation using the local admin API."""
import os

import pytest

from test_delivery_browser import mobile  # noqa: F401
from test_panel_browser import owner

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to run Chromium")


def seed(db, statuses):
    from app.models import User, Transaction

    user = User(tg_id=883715, username="customer_for_orders", first_name="Ирина")
    db.add(user)
    db.flush()
    rows = [Transaction(user_id=user.id, status=status, amount=199, currency="USD",
                        gateway="platega", method="card", kind="purchase")
            for status in statuses]
    db.add_all(rows)
    db.commit()
    return rows


def test_exact_status_and_return_from_search_and_customer(db, mobile):
    from playwright.sync_api import expect

    rows = seed(db, ["failed"] * 51 + ["pending", "success"])
    rows[0].external_id = "payment<&>".ljust(128, "x")
    rows[0].error = "Ошибка <b>платежа</b>"
    db.commit()

    p = mobile
    p.set_default_timeout(5000)
    p.set_viewport_size({"width": 320, "height": 720})
    owner(p, "orders")
    p.locator("#orderExact").select_option("failed")
    expect(p.locator("#orderCount")).to_have_text("Заказов · 51")
    expect(p.locator("#olist tbody tr")).to_have_count(50)
    p.locator("#olist .pager button").last.click()
    number = p.locator("#olist .order-open")
    expect(number).to_have_text(str(rows[0].id))
    number.click()
    card = p.locator("#orderCard")
    expect(card.locator(".keybox span")).to_have_text(rows[0].external_id)
    expect(card.locator(".alert.r")).to_have_text(rows[0].error)
    expect(card.locator(".order-total strong")).to_have_text("199 USD")
    assert p.locator("#drawer").evaluate("el => el.scrollWidth <= el.clientWidth")
    p.keyboard.press("Escape")
    expect(number).to_be_focused()
    customer = p.locator("#olist .order-user a")
    customer.click()
    expect(p.locator("#drawer.show h3")).to_have_text("Ирина")
    assert p.url.endswith("#orders")
    p.keyboard.press("Escape")
    expect(customer).to_be_focused()
    p.locator(".order-search input").fill(f"#{rows[-2].id}")
    p.locator(".order-search button[type=submit]").click()
    expect(number).to_have_text(str(rows[-2].id))
    p.locator("#orderReset").click()
    expect(p.locator("#orderExact")).to_have_value("failed")
    expect(number).to_have_text(str(rows[0].id))
    expect(p.locator(".pager button").last).to_be_disabled()
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_order_refresh_recovery_keeps_last_results_read_only(db, mobile):
    from playwright.sync_api import expect

    paid, = seed(db, ["paid"])
    p = mobile
    p.set_default_timeout(5000)
    p.add_init_script("localStorage.setItem('kn_admin_lang','en')")
    p.route("**/api/admin/orders?*", lambda r: r.fulfill(status=503, json={"detail": "offline"}), times=1)
    owner(p, "orders")
    p.set_viewport_size({"width": 1180, "height": 800})
    notice = p.locator("#orderNotice")
    expect(notice).to_contain_text("Could not load orders")
    notice.locator("button").click()
    expect(p.locator(".order-open")).to_have_text(str(paid.id))
    p.locator("#orderExact").select_option("paid")
    action = p.locator(".order-action button")
    expect(action).to_be_enabled()
    p.route("**/api/admin/orders?*", lambda r: r.fulfill(json={}), times=1)
    p.locator("#orderReload").click()
    expect(notice).to_contain_text("Previous results are shown")
    expect(action).to_be_disabled()
    expect(p.locator(".order-open")).to_have_text(str(paid.id))
    db.refresh(paid)
    assert paid.status == "paid" and not paid.tries
    paid.status = "success"
    db.commit()
    notice.locator("button").click()
    expect(p.locator("#olist .empty")).to_have_text("No orders with this status.")
    expect(notice).to_be_hidden()
    expect(p.locator("#orderCount")).to_have_text("Orders · 0")


def test_late_response_cannot_replace_new_filter_or_expose_user_controls(db, mobile):
    from playwright.sync_api import expect

    _, pending = seed(db, ["failed", "pending"])
    p = mobile
    p.set_default_timeout(5000)
    p.route("**/api/admin/me", lambda r: r.fulfill(json={"owner": False, "sections": ["sales"]}))
    owner(p, "orders")
    p.set_viewport_size({"width": 1180, "height": 800})
    p.evaluate("""() => {
        const request = api;
        api = (path, options) => path.startsWith('/orders?status=failed')
            ? new Promise(resolve => window.finishOlder = () => resolve({items: [], total: 0}))
            : request(path, options);
    }""")
    p.locator("#orderExact").select_option("failed")
    expect(p.locator("#orderReload")).to_be_disabled()
    expect(p.locator("#olist")).to_have_attribute("aria-busy", "true")
    p.locator("#orderExact").select_option("pending")
    expect(p.locator(".order-open")).to_have_text(str(pending.id))
    p.evaluate("window.finishOlder()")
    expect(p.locator("#orderCount")).to_have_text("Заказов · 1")
    expect(p.locator(".order-user a[href]")).to_have_count(0)
    p.locator(".order-open").click()
    expect(p.locator("#drawer.show h3")).to_have_text(f"Заказ №{pending.id}")
    expect(p.locator(".order-client")).to_have_count(0)


def test_profile_and_receipt_retry_on_narrow_screen(db, mobile):
    from playwright.sync_api import expect
    from app.models import now

    paid, = seed(db, ["success"])
    paid.external_id = "reference-50"
    paid.paid_at = now()
    paid.money_at = paid.paid_at - 30
    db.commit()
    p = mobile
    p.set_default_timeout(5000)
    p.add_init_script("""localStorage.setItem('kn_admin_lang','en');
      Object.defineProperty(navigator, 'clipboard', {value: {
        writeText: async value => window.copiedReference = value
      }});""")
    owner(p, "orders")
    p.locator(".order-open").click()
    card = p.locator("#orderCard")
    expect(card).to_contain_text("Payment confirmed")
    expect(card).to_contain_text("Completed")
    card.locator(".copy").click()
    assert p.evaluate("window.copiedReference") == paid.external_id
    card.locator(".order-client").click()
    expect(p.locator("#drawer .hrow b").last).to_have_text("199 USD")
    p.locator("#clientOrders").click()
    expect(p.locator("#orderContext")).to_contain_text("883715")
    p.locator("#orderExact").select_option("failed")
    expect(p.locator("#orderContext")).to_contain_text("883715")
    expect(p.locator("#olist .empty")).to_be_visible()
    p.locator(".order-search input").fill("999999")
    p.locator(".order-search input").press("Enter")
    expect(p.locator("#olist .empty")).to_have_text("No order with this number.")
    p.locator("#orderReset").click()
    expect(p.locator("#orderContext")).to_contain_text("883715")
    expect(p.locator("#orderExact")).to_have_value("failed")
    p.route("**/api/admin/receipts?*", lambda r: r.fulfill(status=503, json={}), times=1)
    p.locator(".order-filters button").last.click()
    expect(p.locator("#orderNotice")).to_contain_text("Could not load receipts")
    p.locator("#orderNotice button").click()
    expect(p.locator("#olist .alert")).to_be_visible()
    expect(p.locator("#orderNotice")).to_be_hidden()
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
