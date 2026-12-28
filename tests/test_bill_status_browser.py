"""No real invoice or provider. Only the shop endpoints are replaced."""
import os

import pytest

from test_checkout_browser import open_shop
from test_delivery_browser import mobile  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="requires Chromium")


@pytest.fixture
def shop(client, admin, mobile):
    page = mobile
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    open_shop(page, client, admin)
    page.evaluate("""() => {
        const call = API.call;
        window.posts = 0;
        window.gets = 0;
        window.loads = 0;
        window.result = {status:'pending',pay:{type:'url',url:'/pay'}};
        window.hold = false;
        window.invoice = {type:'url', url:'https://shop.test/pay'};
        API.call = async (path, options) => {
          if (path === '/api/app/order' && options.method === 'POST'){
            posts++;
            return {order_id:72,amount:1500,currency:'RUB',pay:invoice,status:'pending'};
          }
          if (path === '/api/app/order/72'){
            gets++;
            if (hold) return new Promise(done => window.reply = done);
            if (result === 'error') throw Error('Network failed');
            return {order_id:72,kind:'purchase',...result};
          }
          return call(path,options);
        };
        reload = async () => { loads++; };
    }""")
    yield page
    assert not errors


def test_bill_updates_hide_payment_and_keep_the_total(shop):
    from playwright.sync_api import expect

    p = shop
    p.set_viewport_size({"width": 320, "height": 620})
    p.locator("#payBtn").click()
    expect(p.locator("#billNumber")).to_contain_text("#72")
    expect(p.locator("#payExternal")).to_be_visible()
    p.evaluate("hold=true")
    p.locator("#checkPayment").click()
    p.evaluate("paymentWatch.connection(); $('checkPayment').click(); void 0")
    assert p.evaluate("[posts,gets]") == [1, 1]
    p.evaluate("hold=false;reply({status:'processing',kind:'purchase'})")
    expect(p.locator("#payExternal")).to_be_hidden()
    expect(p.locator("#waitRow")).to_contain_text("Повторно платить не нужно")
    expect(p.locator("#billTitle")).to_have_text("Обрабатываем заказ")
    assert p.locator(".bill .amt").inner_text().replace("\xa0", "").startswith("1500")
    assert p.locator("#sheet").evaluate("s=>s.scrollWidth<=s.clientWidth")
    p.evaluate("result={status:'paid',kind:'purchase'}")
    p.locator("#checkPayment").click()
    expect(p.locator("#billTitle")).to_have_text("Оплата получена")
    assert p.evaluate("[posts, loads]") == [1, 1]
    p.evaluate("result={status:'success'};ME.active=true;window.successes=0;purchaseSuccess=()=>successes++;void 0")
    p.locator("#checkPayment").click()
    expect(p.locator("#sheet.on")).to_have_count(0)
    assert p.evaluate("[posts, loads, successes, paymentWatch]") == [1, 2, 1, None]


def test_payment_check_after_loss_of_connection_or_telegram_pause(shop):
    from playwright.sync_api import expect

    p = shop
    p.evaluate("result='error'")
    p.locator("#payBtn").click()
    p.locator("#checkPayment").click()
    expect(p.locator("#billIssue")).to_contain_text("Повторим автоматически")
    p.context.set_offline(True)
    expect(p.locator("#billIssue")).to_contain_text("Нет сети")
    p.locator("#checkPayment").click()
    p.evaluate("telegramInactive=true;result={status:'pending',pay:invoice}")
    p.context.set_offline(False)
    p.evaluate("backAgain()")
    assert p.evaluate("[posts,gets]") == [1, 1]
    p.evaluate("telegramInactive=false;backAgain()")
    expect(p.locator("#billIssue")).to_be_empty()
    assert p.evaluate("[posts,gets]") == [1, 2]
    p.evaluate("result={status:'pending',checkout_message:'Цена изменилась <b>выберите тариф</b>'}")
    p.locator("#checkPayment").click()
    expect(p.locator("#waitRow")).to_contain_text("Цена изменилась <b>")
    expect(p.locator("#payExternal")).to_be_hidden()
    assert not p.locator("#waitRow b").count()


@pytest.mark.parametrize("outcome", ["cancelled", "success"])
def test_late_order_response_preserves_support_and_new_draft(shop, outcome):
    from playwright.sync_api import expect

    p = shop
    p.locator("#payBtn").click()
    p.evaluate("hold=true")
    p.locator("#checkPayment").click()
    p.locator("#sheet .sheet-x").click()
    p.evaluate("promoDraft='NEXT';sheetSupport()")
    chat = p.locator("#chatIn")
    chat.fill("Состояние заказа 72")
    p.evaluate("status=>reply({status,kind:'purchase'})", outcome)
    p.wait_for_function("loads===1 && !paymentWatch")
    expect(chat).to_be_focused()
    expect(chat).to_have_value("Состояние заказа 72")
    assert p.evaluate("[posts,promoDraft]") == [1, "NEXT"]


def test_pending_resume_coalesces_and_does_not_steal_focus(shop):
    from playwright.sync_api import expect

    p = shop
    p.locator("#payBtn").click()
    p.locator("#sheet .sheet-x").click()
    expect(p.locator("#checkoutResume")).to_contain_text("#72")
    p.evaluate("hold=true;startPay();resumeCheckout();startPay();void 0")
    assert p.evaluate("[posts, gets]") == [1, 1]
    p.evaluate("sheetSupport();reply({status:'paid',order_id:72});void 0")
    p.wait_for_function("resumingOrder===null")
    expect(p.locator("#chatIn")).to_be_visible()
    assert p.evaluate("paymentWatch") is None


def test_stars_callback_waits_for_server_and_late_result_has_no_effect(shop):
    from playwright.sync_api import expect

    p = shop
    p.evaluate("""() => {
        invoice = {type:'invoice',link:'https://t.me/$invoice'};
        tg = {openInvoice:(_,cb)=>window.finishedInvoice=cb};
    }""")
    p.locator("#payBtn").click()
    p.evaluate("finishedInvoice('paid')")
    expect(p.locator("#billTitle")).to_have_text("Проверяем оплату")
    p.evaluate("hold=true")
    p.locator("#checkPayment").click()
    p.evaluate("""() => {
        billSheet({order_id:118,amount:44,currency:'RUB',pay:{url:'/new'}},'New',null);
        reply({status:'cancelled'});
    }""")
    expect(p.locator("#billNumber")).to_contain_text("#118")
    expect(p.locator("#payExternal")).to_be_visible()
    assert p.evaluate("loads") == 0


def test_malformed_checkout_reply_does_not_discard_draft_or_start_polling(shop):
    from playwright.sync_api import expect

    p = shop
    p.evaluate("""() => {
        const call=API.call;
        window.removed=0;
        forgetCheckout=()=>{removed++};
        API.call=async(path,options)=>{
          if (path==='/api/app/order'){ posts++; return {}; }
          return call(path,options);
        };
    }""")
    p.locator("#payBtn").click()
    expect(p.locator("#payBtn")).to_be_enabled()
    assert p.evaluate("[removed, posts, gets, paymentWatch, sheetOpen()]") == [0, 1, 0, None, False]


def test_paid_balance_blocks_second_tap_even_if_profile_is_slow(shop):
    from playwright.sync_api import expect

    p = shop
    p.evaluate("""() => {
        invoice={type:"paid"};
        ME.ref_balance=4200.25;
        pick.method="balance";
        const old=API.call;
        API.call=async(path,options)=>{
          if(path==='/api/app/order') window.expected=options.body.expected_balance;
          return old(path,options);
        };
        reload=()=>new Promise(done=>window.updated=done);
    }""")
    p.locator("#payBtn").click()
    expect(p.locator("#billTitle")).to_have_text("Оплата получена")
    p.locator(".sheet-x").click()
    p.evaluate("startPay();void 0")
    expect(p.locator("#payBtn")).to_have_count(0)
    assert p.evaluate("[posts,expected,ME.subscription_preparing]") == [1, 4200.25, True]
    p.evaluate("updated()")


def test_invalid_or_unrelated_status_does_not_confirm_invoice(shop):
    from playwright.sync_api import expect

    p = shop
    p.locator("#payBtn").click()
    for bad_reply in [{}, {"status": "success", "order_id": 11}]:
        p.evaluate("s=>{result=s; $('billIssue').textContent=''}", bad_reply)
        p.locator("#checkPayment").click()
        expect(p.locator("#billIssue")).to_contain_text("Не удалось проверить статус")
        expect(p.locator("#payExternal")).to_be_visible()
    assert p.evaluate("[posts, loads, !!paymentWatch]") == [1, 0, True]
