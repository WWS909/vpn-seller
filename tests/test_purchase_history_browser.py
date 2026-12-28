"""A signed customer searches the entire personal order history from a phone."""
import json
import os

import pytest

from app.models import Transaction, User, now
from conftest import init_data
from e2e.e2e import STUB
from test_delivery_browser import mobile  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="requires Chromium")


@pytest.fixture
def history(db, mobile):
    page = mobile
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    uid = 901852
    user = User(tg_id=uid, first_name="Нина")
    db.add(user)
    db.flush()

    def order(status, kind):
        return Transaction(user_id=user.id, kind=kind, amount=1234.5, currency="RUB", status=status,
                           created_at=now(), method="card", gateway="platega")

    gift = order("paid", "gift")
    db.add(gift)
    db.add_all(order("success", "purchase") for _ in range(25))
    db.add(order("processing", "devices"))
    db.commit()
    page.set_default_timeout(6000)
    page.add_init_script(STUB % {"init": json.dumps(init_data(uid)), "scheme": '"dark"',
                                 "user": json.dumps({"id": uid, "language_code": "ru"})})
    page.route("**/telegram-web-app.js", lambda r: r.fulfill(body="", content_type="application/javascript"))
    page.goto("http://shop.test/app")
    page.wait_for_function("typeof ME !== 'undefined' && ME?.tg_id")
    page.evaluate("sheetHistory()")
    page.locator("#purchaseList button").first.wait_for()
    yield page, gift.id
    assert not errors


def test_customer_filters_older_purchases_and_back_restores_focus(history):
    from playwright.sync_api import expect

    p, gift = history
    p.set_viewport_size({"width": 320, "height": 568})
    assert not p.locator("#purchaseNumber").evaluate("el => el===document.activeElement")
    rows = p.locator("#purchaseList button")
    expect(rows).to_have_count(20)
    p.locator("#purchaseStatus").select_option("waiting")
    expect(rows).to_have_count(2)
    p.locator("#purchaseKind").select_option("gift")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(f"#{gift}")
    assert p.locator("#sheet").evaluate("el=>el.scrollWidth<=el.clientWidth")
    p.locator("#purchaseNumber").fill(f"#{gift}")
    p.locator("#purchaseNumber").press("Enter")
    rows.first.click()
    p.evaluate("""() => {
      Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>{window.copied=value}}});
    }""")
    p.locator("#copyOrder").click()
    assert p.evaluate("copied") == str(gift)
    p.keyboard.press("Escape")
    expect(p.locator("#purchaseStatus")).to_have_value("waiting")
    expect(p.locator("#purchaseKind")).to_have_value("gift")
    expect(p.locator("#purchaseNumber")).to_have_value(f"#{gift}")
    expect(rows.first).to_be_focused()
    p.locator("#purchaseReset").click()
    expect(rows).to_have_count(20)
    p.locator("#purchaseNumber").fill(str(gift))
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text(f"#{gift}")
    p.locator("#purchaseStatus").select_option("success")
    expect(p.locator("#purchaseList .empty")).to_be_visible()
    p.locator("#clearNumber").click()
    expect(rows).to_have_count(20)
    p.locator("#olderOrders").click()
    expect(rows).to_have_count(25)
    rows.last.click()
    p.keyboard.press("Escape")
    expect(rows.last).to_be_focused()
    expect(rows).to_have_count(25)


def test_customer_filters_discard_delayed_results_and_retry_failed_page(history):
    from playwright.sync_api import expect

    p, _ = history
    p.evaluate("""() => {
      const call=API.call;
      window.paths=[];
      API.call = async (path,opts)=>{
        if(!path.startsWith('/api/app/orders?'))return call(path,opts);
        paths.push(path);
        if(path.includes('kind=gift')) return new Promise(resolve=>window.release=resolve);
        if(!path.includes('before=0') && !window.retried){
          window.retried=true;
          throw Error('Временно недоступно');
        }
        return call(path,opts);
      };
    }""")
    p.locator("#purchaseKind").select_option("gift")
    p.wait_for_function("typeof window.release==='function'")
    p.locator("#purchaseKind").select_option("purchase")
    rows = p.locator("#purchaseList button")
    expect(rows).to_have_count(20)
    p.evaluate("release({items:[{id:9999,status:'paid',kind:'gift'}],next_before:null})")
    expect(rows).to_have_count(20)
    p.locator("#olderOrders").click()
    expect(p.locator("#purchaseProblem")).to_contain_text("Временно недоступно")
    expect(rows).to_have_count(20)
    p.locator("#olderOrders").click()
    expect(rows).to_have_count(25)
    assert p.evaluate("paths.at(-1)===paths.at(-2)")
    count = p.evaluate("paths.length")
    p.locator("#purchaseNumber").fill("12345x")
    expect(p.locator("#purchaseProblem")).to_contain_text("цифрами")
    p.locator("#purchaseNumber").fill("9223372036854775808")
    expect(p.locator("#purchaseProblem")).to_contain_text("цифрами")
    assert p.evaluate("paths.length") == count
