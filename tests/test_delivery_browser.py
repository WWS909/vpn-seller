"""Owner and recipient delivery screens exercised through the shop API."""
import json
import os
from urllib.parse import urlsplit

import pytest

from conftest import init_data
from test_remnawave import rw  # noqa: F401


pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to run the mobile browser")


@pytest.fixture()
def mobile(client):
    from playwright.sync_api import sync_playwright

    def route_shop(route):
        req = route.request
        url = urlsplit(req.url)
        if url.netloc != "shop.test":
            return route.abort()
        headers = {k: v for k, v in req.headers.items() if k in ("authorization", "content-type", "x-init-data")}
        response = client.request(req.method, url.path + ("?" + url.query if url.query else ""),
                                  headers=headers, content=req.post_data_buffer)
        route.fulfill(status=response.status_code, content_type=response.headers.get("content-type", ""),
                      body=response.content)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ["CHROME_PATH"], args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 390, "height": 844}, locale="ru-RU")
        page.route("**/*", route_shop)
        yield page
        browser.close()


def test_owner_can_find_and_recover_an_order_on_mobile(client, db, admin, rw, mobile):
    from playwright.sync_api import expect
    from app.models import Plan, Transaction, User, now

    page = mobile
    user = User(tg_id=981234, username="demo_customer")
    plan = db.query(Plan).filter_by(is_trial=False).order_by(Plan.sort).first()
    db.add(user)
    db.flush()

    def order(status, **extra):
        return Transaction(user_id=user.id, plan_id=plan.id, kind="purchase", amount=199,
                           currency="RUB", method="card", gateway="platega", status=status, **extra)

    unpaid = order("pending")
    db.add(unpaid)
    db.add_all(order("success") for _ in range(50))
    queued = order("paid", money_at=now() - 600, next_try_at=now() + 180, tries=2,
                   error="Finland · соединение с сервером прервано")
    db.add(queued)
    db.commit()

    page.goto("http://shop.test/admin")
    page.locator("#loginPass").fill("correct-horse-battery")
    page.locator(".lcard button").click()
    page.get_by_role("button", name="Открыть очередь").click()
    retry = page.get_by_role("button", name="Повторить выдачу")
    expect(retry).to_be_visible()
    expect(page.get_by_text("Неудачных повторов · 2")).to_be_visible()
    box = retry.bounding_box()
    assert box and 0 <= box["x"] < box["x"] + box["width"] <= 390
    assert page.locator(".delivery-table").evaluate("(el) => el.scrollWidth <= el.clientWidth")
    if os.getenv("ORDER_QUEUE_SCREENSHOT"):
        page.screenshot(path=os.environ["ORDER_QUEUE_SCREENSHOT"], animations="disabled")
    retry.click()
    expect(page.get_by_text("Неудачных повторов · 3")).to_be_visible()
    result = client.post("/api/admin/servers", headers=admin, json={
        "name": "Finland", "country": "FI", "kind": "remnawave", "url": rw["url"],
        "api_token": rw["token"], "inbound_ids": rw["squads"]})
    assert result.status_code == 200
    retry.click()
    expect(retry).to_have_count(0)
    expect(page.locator("#olist .empty")).to_be_visible()
    db.refresh(queued)
    assert queued.status == "success"
    page.locator(".order-filters button").first.click()
    page.get_by_role("button", name="Следующие заказы").click()
    expect(page.locator("#olist tbody tr")).to_have_count(1)
    page.get_by_role("button", name="Предыдущие заказы").click()
    expect(page.locator("#olist tbody tr")).to_have_count(50)
    page.get_by_role("textbox", name="Номер заказа").fill(str(unpaid.id))
    page.get_by_role("button", name="Найти", exact=True).click()
    expect(page.locator("#olist tbody tr")).to_have_count(1)
    expect(page.locator("#olist .order-id")).to_have_text(str(unpaid.id))
    expect(page.get_by_role("button", name="Выдать", exact=True)).to_have_count(1)
    expect(retry).to_have_count(0)


def test_recipient_sees_their_reserved_gift_after_reopening(client, db, mobile):
    from playwright.sync_api import expect
    from app.models import Gift, Plan
    from e2e.e2e import STUB

    plan = db.query(Plan).filter_by(is_trial=False).order_by(Plan.sort).first()
    db.add(Gift(code="MOBI-2345", plan_id=plan.id))
    db.commit()

    uid = 981235
    mobile.add_init_script(STUB % {"init": json.dumps(init_data(uid)), "scheme": '"dark"',
                                  "user": json.dumps({"id": uid, "language_code": "ru"})})
    mobile.route("**/telegram-web-app.js", lambda route: route.fulfill(body="", content_type="application/javascript"))
    mobile.goto("http://shop.test/app?gift=MOBI2345")
    expect(mobile.locator("#rcode")).to_have_value("MOBI-2345")
    mobile.get_by_role("button", name="Активировать", exact=True).click()
    message = mobile.locator("#homePurchaseStatus")
    expect(message).to_contain_text("Подарок закреплён за вами")
    mobile.goto("http://shop.test/app")
    expect(message).to_be_visible()
    expect(message).to_contain_text("Повторно вводить код не нужно")
    if os.getenv("GIFT_WAIT_SCREENSHOT"):
        mobile.locator("html:not(.splashing)").wait_for()
        mobile.screenshot(path=os.environ["GIFT_WAIT_SCREENSHOT"], animations="disabled")
