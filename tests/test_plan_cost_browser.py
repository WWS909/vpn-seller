"""Plan comparison should show the price the customer takes to checkout."""
import os

import pytest

from test_checkout_browser import open_shop
from test_delivery_browser import mobile  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="requires Chromium")


def test_compare_device_costs_renewal_and_discount(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_shop(p, client, admin)
    p.set_viewport_size({"width": 320, "height": 640})
    p.evaluate("""() => {
        CFG.max_devices=6;
        CFG.sale={percent:10};
        ME.offer=null;
        ME.loyalty=null;
        ME.device_limit=5;
        ME.personal_plan={id:1,price:300,currency:CFG.currency};
        drawSub();
    }""")
    p.locator("#comparePlans").click()
    expect(p.locator("#compareLess")).to_be_disabled()
    expect(p.locator('[data-plan="2"].compare-opt')).to_contain_text("без доплаты")
    for _ in range(3):
        p.locator("#compareMore").click()
    expect(p.locator("#compareCount")).to_have_text("4")
    p.locator("#planSort button").nth(1).click()
    first = p.locator(".compare-opt").first
    expect(first).to_contain_text("75 дней")
    expect(first).to_contain_text("450")
    expect(first.locator(".included")).to_contain_text("· 2")
    assert p.locator("#sheet").evaluate("e=>e.scrollWidth<=e.clientWidth")
    first.click()
    assert p.evaluate("[shownTerms.amount,shownTerms.devices,pick.devices]") == [450, 4, 4]
    p.locator("#comparePlans").click()
    expect(p.locator("#compareCount")).to_have_text("4")
    p.locator("#compareMore").click()
    p.locator("#compareMore").click()
    expect(p.locator("#compareMore")).to_be_disabled()
    expect(p.locator("#compareRenew")).to_be_visible()
    expect(p.locator(".compare-opt")).to_have_count(1)
    p.keyboard.press("Escape")
    assert p.evaluate("shownTerms.devices") == 4


def test_compare_unlimited_english_and_revalidate_promo(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_shop(p, client, admin)
    p.evaluate("""() => {
        LANG="en";
        CFG.plans.push({id:8,name:"All devices",devices:0,price:600,days:30});
        ME.has_subscription=false;
        window.quotes=[];
        API.call=async (path,{body})=>{
          if (!path.endsWith('/quote')) throw Error(path);
          quotes.push(body);
          return {amount:500,promo:body.promo,promo_applied:true};
        };
        drawSub();
    }""")
    p.locator("#promoIn").fill("WELCOME")
    p.locator("#promoApply").click()
    expect(p.locator("#payBtn")).to_be_enabled()
    p.locator("#comparePlans").click()
    for _ in range(3):
        p.locator("#compareMore").click()
    unlimited = p.locator('.compare-opt[data-plan="8"]')
    expect(unlimited).to_contain_text("Unlimited devices")
    expect(unlimited).to_contain_text("600")
    unlimited.click()
    expect(p.locator("#payBtn")).to_be_enabled()
    assert p.evaluate("quotes.at(-1)") == {"plan_id": 8, "devices": 0, "promo": "WELCOME"}
    assert p.evaluate("[shownTerms.amount,shownTerms.devices]") == [500, 0]


def test_comparison_requires_reselection_if_price_changes(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_shop(p, client, admin)
    p.locator("#comparePlans").click()
    p.evaluate("CFG.plans.find(plan=>plan.id===1).price=390")
    card = p.locator('.compare-opt[data-plan="1"]')
    card.click()
    expect(p.locator("#sheet.on .compare-opt[data-plan='1']")).to_contain_text("390")
    assert p.evaluate("pick.planId") == 2
    card.click()
    assert p.evaluate("[pick.planId,shownTerms.amount]") == [1, 390]


def test_device_fractions_match_billing_and_leave_no_phantom_discount(client, admin, mobile):
    from playwright.sync_api import expect
    from app.billing import device_months

    p = mobile
    open_shop(p, client, admin)
    p.evaluate("""() => {
        ME.has_subscription=false;
        CFG.device_price=20.55;
        CFG.plans[0]={...CFG.plans[0],days:7,price:199,devices:3};
        setPlan(1);
    }""")
    p.locator("#comparePlans").click()
    for _ in range(3):
        p.locator("#compareMore").click()
    card = p.locator('.compare-opt[data-plan="1"]')
    expect(card).to_contain_text("203,79")
    card.click()
    assert p.evaluate("shownTerms.amount") == 203.79
    expect(p.locator("#costLines .saving")).to_have_count(0)
    cases = [[price, days, n] for price in (3.75, 11.25, 20.55, 33.33, 1.75)
             for days in (1, 3, 7, 14, 21, 29, 30, 45, 75, 365) for n in range(1, 7)]
    assert p.evaluate("""cases=>cases.map(([price,days,n])=>{
        CFG.device_price=price; return devCost(days,n);
    })""", cases) == [round(n * price * device_months(days), 2) for price, days, n in cases]


def test_expired_renewal_does_not_promise_retained_slots(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_shop(p, client, admin)
    p.evaluate("ME.device_limit=5;ME.expires_at=observationTime()-1;drawSub()")
    expect(p.locator("#planInfo")).to_contain_text("3 устройства")
    p.locator("#comparePlans").click()
    card = p.locator('.compare-opt[data-plan="2"]')
    expect(card).not_to_contain_text("без доплаты")
    for _ in range(3):
        p.locator("#compareMore").click()
    expect(card).to_contain_text("4 устройства")
    card.click()
    assert p.evaluate("[shownTerms.amount,shownTerms.devices]") == [2100, 4]


def test_expiry_while_looking_at_checkout_requires_new_confirmation(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    open_shop(p, client, admin)
    p.evaluate("""() => {
        ME.device_limit=5;
        drawSub();
        ME.expires_at=observationTime()-1;
        window.writes=0;
        API.call=async()=>{writes++;throw Error("unexpected write")};
    }""")
    expect(p.locator("#planInfo")).to_contain_text("5 устройств")
    p.locator("#payBtn").click()
    expect(p.locator("#planNotice")).to_be_visible()
    expect(p.locator("#planInfo")).to_contain_text("3 устройства")
    assert p.evaluate("writes") == 0
