"""Mobile checkout, support and order navigation against a local shop."""
import os

import pytest

from test_delivery_browser import mobile  # noqa: F401
from test_panel_browser import owner

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to run the mobile browser")


def open_shop(page, client, admin):
    assert client.post("/api/admin/settings", headers=admin, json={
        "layout": "fuji", "icons": "pulse", "motion": "off", "splash": "0"
    }).is_success
    cfg = client.get("/api/app/config").json()
    cfg.update(servers=[{"name": "London", "id": 5, "country": "GB"}],
               methods=[{"id": "stars"}], support_chat=True, device_price=50,
               plans=[dict(id=1, name="75 дней", days=75, price=360, devices=2),
                      dict(id=2, name="1 год", days=365, price=1500, devices=3)])
    page.route("**/api/app/config*", lambda r: r.fulfill(json=cfg))
    page.set_default_timeout(4000)
    page.goto("http://shop.test/app?preview=1&lang=ru", timeout=15000)
    page.locator(".nav [data-tab=sub]").click()
    page.locator("#comparePlans").wait_for()


def test_comparison_discount_and_single_submit(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    errors = []
    p.on("pageerror", lambda error: errors.append(str(error)))
    open_shop(p, client, admin)
    expect(p.locator(".plan-grid .on")).to_contain_text("1 год")
    p.evaluate("ME.device_limit=5;drawSub()")
    expect(p.locator(".stepper")).to_contain_text("без доплаты")
    assert p.evaluate("shownTerms.amount") == 1500
    p.locator("#comparePlans").click()
    expect(p.locator(".compare-opt").first).to_contain_text("1 год")
    p.locator("#planSort button").last.click()
    expect(p.locator(".compare-opt").first).to_contain_text("75 дней")
    p.locator(".compare-opt").first.click()
    p.locator(".stepper button").last.click()
    assert p.evaluate("shownTerms.amount") == 460
    p.evaluate("""() => {
        window.requests = [];
        API.call = async (url, opts) => {
          if (url.endsWith('/quote')) {
            if (opts.body.promo === 'OLD') return new Promise((resolve,reject)=>window.old=reject);
            if (opts.body.promo !== 'SAVE') throw Error('invalid code');
            return {amount:400, promo:'SAVE', bonus_days:3, promo_applied:true};
          }
          if (url.endsWith('/order')) {
            requests.push(opts.body);
            return new Promise((resolve,reject)=>window.endOrder=reject);
          }
          throw Error(url);
        };
    }""")
    field, pay = p.locator("#promoIn"), p.locator("#payBtn")
    field.fill("BAD")
    expect(pay).to_be_disabled()
    field.press("Enter")
    expect(p.locator("#promoMsg")).to_have_text("invalid code")
    expect(pay).to_be_disabled()
    p.locator("#promoReset").click()
    expect(pay).to_be_enabled()
    field.fill("OLD")
    field.press("Enter")
    expect(pay).to_be_disabled()
    field.fill("SAVE")
    p.locator("#promoApply").click()
    p.evaluate("old(new Error('late error'))")
    expect(pay).to_be_enabled()
    expect(p.locator("#planInfo")).to_contain_text("+3")
    expect(p.locator("#costLines")).to_contain_text("−60")
    p.evaluate("startPay();startPay();void 0")
    expect(pay).to_be_disabled()
    assert p.evaluate("requests.length") == 1
    assert p.evaluate("requests[0].expected") == {
        "amount": 400, "days": 78, "devices": 3, "currency": "RUB", "traffic_gb": 0, "bypass_gb": 0}
    p.evaluate("endOrder(new Error('offline'))")
    expect(pay).to_be_enabled()
    assert not errors


def test_changed_price_needs_another_tap(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_shop(p, client, admin)
    p.evaluate("""() => {
        window.posts=0;
        const call=API.call;
        API.live = true;
        API.call=async (path,options) => {
          if(path.endsWith('/order')){
            ++posts;
            throw Object.assign(Error('changed'),{status:409});
          }
          if(path.endsWith('/quote')) return {amount:1550, promo:''};
          return call(path,options);
        };
    }""")
    p.locator("#payBtn").click()
    expect(p.locator("#planNotice")).to_be_visible()
    expect(p.locator("#payBtn")).to_be_enabled()
    assert p.evaluate("[posts, shownTerms.amount]") == [1, 1550]


def test_platform_import_and_chat_draft(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_shop(p, client, admin)
    p.evaluate("""() => {
        CFG.apps=[{id:'demo',name:'Client',get:{ios:'https://shop.test/ios'},link:'test://{enc}'}];
        sheetConnect();
    }""")
    p.locator(".os-pick button").nth(2).click()
    expect(p.locator("#connBody")).to_contain_text("Нет ссылки")
    expect(p.locator("#connBody .steps")).to_have_count(0)
    p.locator(".os-pick button").first.click()
    expect(p.locator(".steps li").nth(1)).to_contain_text("Открыть Client")
    expect(p.locator("#connBody .btn.pri")).to_have_text("Открыть Client")
    p.locator("#checkImport").click()
    expect(p.locator("#importState")).to_have_attribute("data-waiting", "1")
    p.evaluate("""() => {
        window.nSent=0;
        API.call=async (path,options) => {
          if (options?.method === 'POST'){
            nSent++;
            return new Promise(resolve=>window.sent=()=>resolve({messages:[{text:'first',at:123}]}));
          }
          throw Error("offline");
        };
        sheetSupport();
    }""")
    expect(p.locator("#chatUpdate")).to_be_visible()
    p.locator("#chatIn").fill("first")
    p.locator("#chatIn").press("Control+Enter")
    p.locator("#chatIn").press("Control+Enter")
    p.locator("#chatIn").fill("second")
    p.evaluate("sent()")
    assert p.evaluate("nSent") == 1
    expect(p.locator("#chatIn")).to_have_value("second")
    p.evaluate("closeSheet();sheetSupport()")
    expect(p.locator("#chatIn")).to_have_value("second")


def test_dashboard_drilldown_and_support_drafts(db, mobile):
    from app.models import User, SupportMessage, Transaction, now
    from playwright.sync_api import expect

    p = mobile
    p.set_default_timeout(4000)
    a = User(tg_id=701, first_name="Анна", support_at=123)
    b = User(tg_id=702, first_name="Олег", support_at=101, support_answered_at=102)
    db.add_all([a, b])
    db.flush()
    db.add_all([SupportMessage(user_id=a.id, text="Планшет"), SupportMessage(user_id=b.id, text="Спасибо"),
                Transaction(user_id=a.id, amount=60, status="success", paid_at=now()),
                Transaction(user_id=b.id, amount=0, status="success", paid_at=now())])
    db.commit()
    owner(p)
    p.locator("#dayOrders").click()
    expect(p.locator("#orderContext")).to_be_visible()
    expect(p.locator("#olist .order-id")).to_have_count(1)
    expect(p.locator("#daySummary b")).to_contain_text("60")
    day = p.locator("#orderDay").input_value()
    p.locator('button[onclick="exportModal()"]').click()
    expect(p.locator("#exP")).to_have_value("own")
    expect(p.locator("#exA")).to_have_value(day)
    expect(p.locator("#exB")).to_have_value(day)
    p.keyboard.press("Escape")
    p.locator("#orderDay").fill("2001-01-01")
    expect(p.locator("#daySummary b")).to_contain_text("0")
    expect(p.locator("#olist .order-id")).to_have_count(0)
    p.locator("#orderContext button").click()
    expect(p.locator("#olist .order-id")).to_have_count(2)
    p.locator("#dock [href='#users']").click()
    p.locator("#uq").fill("анна")
    expect(p.locator("#ulist tr.click")).to_have_count(1)
    p.locator("#ulist tr.click").click()
    p.locator("#clientOrders").click()
    expect(p.locator("#orderContext")).to_contain_text("701")
    expect(p.locator("#olist .order-id")).to_have_count(1)
    p.locator("#dock [href='#dash']").click()
    p.locator(".queue-link.blue").click()
    expect(p.locator("[data-waiting='1']")).to_have_attribute("aria-pressed", "true")
    expect(p.locator("#threadRows tr.click")).to_have_count(1)
    expect(p.locator("#threadRows .tag.y")).to_have_text("ждёт ответа")
    p.locator("#threadRows tr.click").click()
    expect(p.locator("#supMore")).to_contain_text("Новые сообщения")
    p.locator(".reply-tools button").first.click()
    draft = p.locator("#supIn").input_value()
    assert draft
    p.keyboard.press("Escape")
    p.locator("[data-waiting='0']").click()
    p.locator("#threadSearch").fill("олег")
    expect(p.locator("#threadRows .uname")).to_have_text(["Олег"])
    p.locator("#threadRows tr.click").click()
    expect(p.locator("#supIn")).to_have_value("")
    p.evaluate("supportThread(701)")
    expect(p.locator("#supIn")).to_have_value(draft)


def test_invoice_reopens_only_for_unchanged_terms(client, admin, db, mobile):
    """Exercise the Mini App, actual order handler and a fake Telegram gateway together."""
    import json

    from app.models import Plan, Server, Transaction
    from conftest import Fake, init_data
    from e2e.e2e import STUB
    from playwright.sync_api import expect

    uid = 981256
    db.add(Server(name="Test", url="https://shop.test"))
    db.commit()
    assert client.post("/api/admin/settings", headers=admin, json={
        "layout": "fuji", "motion": "off", "splash": "0"
    }).is_success
    p = mobile
    p.set_default_timeout(5000)
    p.add_init_script(STUB % {"init": json.dumps(init_data(uid)), "scheme": '"dark"',
                              "user": json.dumps({"id": uid, "language_code": "ru"})})
    p.route("**/telegram-web-app.js", lambda r: r.fulfill(body="", content_type="application/javascript"))
    p.goto("http://shop.test/app")
    p.locator(".nav [data-tab=sub]").click()
    p.locator(".plan-grid .plan").first.click()
    plan = db.get(Plan, p.evaluate("pick.planId"))
    plan.price += 10
    db.commit()

    pay = p.locator("#payBtn")
    pay.click()
    expect(p.locator("#planNotice")).to_be_visible()
    expect(pay).to_be_enabled()
    assert p.evaluate("shownTerms.amount") == plan.price
    assert not Fake.sent("createInvoiceLink")
    pay.click()
    p.wait_for_function("window.__invoices.length === 1")
    p.evaluate("window.__invoiceCb('cancelled')")
    pay.click()
    p.wait_for_function("window.__invoices.length === 2")
    assert p.evaluate("window.__invoices[0] === window.__invoices[1]")
    assert len(Fake.sent("createInvoiceLink")) == 1
    assert db.query(Transaction).one().amount == plan.price
    p.evaluate("window.__invoiceCb('cancelled')")
    p.locator(".stepper button").last.click()
    pay.click()
    p.wait_for_function("window.__invoices.length === 3")
    assert p.evaluate("window.__invoices[2] !== window.__invoices[1]")
    assert len(Fake.sent("createInvoiceLink")) == 2
