"""Telegram stub and local shop handlers, with individual responses held in transit."""
import os

import pytest

from conftest import Fake
from test_delivery_browser import mobile  # noqa: F401
from test_mobile_account_browser import open_shop

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="requires Chromium")


@pytest.fixture
def checkout(client, admin, db, mobile):
    from app import core
    from app.models import Server, User

    db.add(Server(name="Test", url="http://127.0.0.1:9/"))
    db.add(User(tg_id=7301, first_name="Test", ref_balance=5000))
    db.commit()
    core.put(db, "ref_balance_pay", "1")
    core.put(db, "gifts_enabled", "1")
    errors = []
    mobile.on("pageerror", lambda e: errors.append(str(e)))
    open_shop(mobile, client, admin, section="home", layout="fuji")
    mobile.locator(".nav [data-tab=sub]").click()
    mobile.locator(".plan-grid .plan").first.click()
    yield mobile
    assert not errors


def _hold_reply(page, endpoint):
    # Let the real handler finish before the user navigates or another read starts.
    page.evaluate("""endpoint => {
        const call = API.call.bind(API);
        let held = false;
        API.call = async (path, options) => {
            const match = endpoint === 'status' ? /^\\/api\\/app\\/order\\/\\d+$/.test(path)
                : path === '/api/app/' + endpoint;
            if (!match || held) return call(path, options);
            held = true;
            const result = await call(path, options);
            return new Promise(resolve => window.releaseReply = () => resolve(result));
        };
    }""", endpoint)


def test_balance_order_cannot_charge_twice_while_awaiting_delivery(checkout, db, monkeypatch):
    from app import access
    from app.models import Transaction, User

    def unavailable(session, *args, **kwargs):
        session.rollback()
        raise access.AccessError("test panel unavailable")

    monkeypatch.setattr(access, "push", unavailable)
    p = checkout
    submitted = []
    p.on("request", lambda req: submitted.append(req.post_data_json)
         if req.method == "POST" and req.url.endswith("/api/app/order") else None)
    p.evaluate("setPay('balance')")
    amount = p.evaluate("shownTerms.amount")
    _hold_reply(p, "me")
    p.locator("#payBtn").click()
    p.locator("#checkPayment").wait_for()
    p.wait_for_function("!!window.releaseReply")
    # Close and tap again before the profile has learned about the debit.
    p.evaluate("""() => {
        $('sheet').querySelector('.sheet-x').click();
        $('payBtn')?.click();
        releaseReply();
    }""")
    p.wait_for_function("!creatingOrder && !loading")
    assert len(submitted) == 1 and submitted[0]["expected_balance"] == 5000
    db.expire_all()
    assert db.query(User).filter_by(tg_id=7301).one().ref_balance == 5000 - amount
    tx = db.query(Transaction).one()
    assert (tx.method, tx.amount, tx.status) == ("balance", amount, "paid")


def test_profile_read_started_before_invoice_cannot_erase_it(checkout, db):
    from app.models import Transaction

    p = checkout
    _hold_reply(p, "me")
    p.evaluate("window.earlierProfile = loadAll(); void 0")
    p.wait_for_function("!!window.releaseReply")
    p.locator("#payBtn").click()
    p.wait_for_function("__invoices.length === 1")
    p.evaluate("releaseReply(); earlierProfile")
    p.evaluate("__invoiceCb('cancelled')")
    p.locator("#payBtn").click()
    p.wait_for_function("__invoices.length === 2")
    assert p.evaluate("__invoices[0] === __invoices[1]")
    assert len(Fake.sent("createInvoiceLink")) == 1
    assert db.query(Transaction).count() == 1


@pytest.mark.parametrize("method,endpoint", [("stars", "order"), ("balance", "status")])
def test_late_gift_reply_leaves_support_chat_open(checkout, db, method, endpoint):
    from app.models import Transaction
    from playwright.sync_api import expect

    p = checkout
    _hold_reply(p, endpoint)
    p.evaluate("method => { setPay(method); sheetGift(); }", method)
    p.locator("#sheet .rows button").first.click()
    p.wait_for_function("!!window.releaseReply")
    p.locator("#sheet .sheet-x").click()
    p.evaluate("sheetSupport()")
    chat = p.locator("#chatIn")
    chat.fill("Как проверить статус подарка?")
    p.evaluate("releaseReply()")
    p.wait_for_function("!creatingOrder")
    expect(chat).to_be_visible()
    expect(chat).to_have_value("Как проверить статус подарка?")
    assert p.evaluate("__invoices") == []
    tx = db.query(Transaction).one()
    assert (tx.kind, tx.method) == ("gift", method)
    assert tx.status == ("pending" if method == "stars" else "success")


def test_plan_switch_invalidates_resume_of_previous_invoice(checkout, db):
    from app.models import Transaction

    p = checkout
    p.locator("#payBtn").click()
    p.wait_for_function("__invoices.length === 1")
    p.evaluate("__invoiceCb('cancelled')")
    _hold_reply(p, "status")
    p.locator("#payBtn").click()
    p.wait_for_function("!!window.releaseReply")
    p.locator(".plan-grid .plan").last.click()
    selected = p.evaluate("pick.planId")
    assert selected != db.query(Transaction).one().plan_id
    p.evaluate("releaseReply()")
    p.wait_for_function("resumingOrder === null")
    assert p.evaluate("pick.planId") == selected
    assert p.evaluate("__invoices.length") == 1
    assert len(Fake.sent("createInvoiceLink")) == 1
