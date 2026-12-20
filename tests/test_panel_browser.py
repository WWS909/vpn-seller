"""Owner shortcuts and customer locations on a small phone."""
import os

import pytest

from test_delivery_browser import mobile  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to run the mobile browser")


def owner(page, section="dash"):
    page.goto("http://shop.test/admin#" + section)
    page.locator("#loginPass").fill("correct-horse-battery")
    page.locator(".lcard button").click()
    page.locator("#dock a").first.wait_for(timeout=6000)


def test_owner_metrics_quick_search_and_logout(client, db, mobile):
    from playwright.sync_api import expect
    from app.models import User, Transaction, now

    p = mobile
    p.set_default_timeout(3000)
    user = User(tg_id=810005, username="test_client", first_name="Анна", expires_at=now()+3600)
    db.add(user)
    db.flush()
    payment = Transaction(user_id=user.id, amount=150, status="success", paid_at=now())
    db.add(payment)
    db.commit()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    owner(p)
    plot = p.locator("#revenuePlot")
    expect(plot).to_have_attribute("aria-valuenow", "30")
    plot.press("Home")
    expect(plot).to_have_attribute("aria-valuenow", "1")
    plot.press("End")
    expect(p.locator("#dayValue")).to_contain_text("150")
    p.locator("[data-span='7']").click()
    expect(plot).to_have_attribute("aria-valuemax", "7")
    p.locator(".metric").nth(2).click()
    expect(p.locator("#ulist .uname")).to_have_text("Анна")
    expect(p.locator("[data-status=expiring]")).to_have_attribute("aria-pressed", "true")
    p.locator("#uq").fill("unrelated")
    p.locator("#dock [href='#orders']").click()
    p.wait_for_timeout(320)
    expect(p.locator("#olist .order-id")).to_have_text(str(payment.id))
    expect(p.locator(".order-filters .on")).to_have_count(1)
    p.keyboard.press("Control+k")
    p.locator("#jumpQ").fill("@test_client")
    p.locator("#jumpQ").press("Enter")
    expect(p.locator("#uq")).to_have_value("@test_client")
    p.locator("#ulist tr.click").click()
    expect(p.locator("#drawer")).to_contain_text("Анна")
    p.keyboard.press("Escape")
    p.locator(".mobile-find").click()
    p.locator("#jumpQ").fill("#" + str(payment.id))
    p.locator("#jumpQ").press("Enter")
    expect(p.locator(".order-search input")).to_have_value(str(payment.id))
    p.locator(".burger").click()
    p.locator(".who .out").click()
    expect(p.locator("#loginBox")).to_be_visible()
    expect(p.locator("#dock")).to_be_hidden()
    expect(p.locator("#content")).to_be_empty()
    expect(p.locator("#drawer")).to_be_empty()
    assert not errors


def test_delayed_reply_stays_with_its_recipient(mobile):
    from playwright.sync_api import expect

    p = mobile
    p.set_default_timeout(3000)
    owner(p, "support")
    p.locator("#content .card").first.wait_for()
    # A slow reply and out-of-order reads, with no messages sent externally.
    p.evaluate("""() => {
        const orig = api;
        window.writes = [];
        api = async (url, opts) => {
          if (!url.startsWith('/support/')) return orig(url,opts);
          if (opts?.method === 'POST') {
            writes.push(url);
            return new Promise(resolve=>window.finishSend = () => resolve({messages:[]}));
          }
          const id = Number(url.split('/').pop());
          const d = {user:{tg_id:id,name:'Person '+id},messages:[]};
          if (id === 111) return new Promise(resolve=>window.finishRead = ()=>resolve(d));
          return d;
        };
        supportThread(111);
        return supportThread(222);
    }""")
    p.evaluate("finishRead()")
    expect(p.locator("#supIn")).to_have_attribute("data-recipient", "222")
    p.locator("#supIn").fill("test message")
    p.locator("#supIn").press("Control+Enter")
    p.locator("#supIn").press("Control+Enter")
    assert p.evaluate("writes") == ["/support/222"]
    p.evaluate("supportThread(333)")
    p.locator("#supIn").fill("draft")
    p.evaluate("finishSend()")
    expect(p.locator("#supIn")).to_have_value("draft")
    expect(p.locator("#supIn")).to_have_attribute("data-recipient", "333")


def test_quick_search_respects_permissions_and_empty_state(mobile):
    from playwright.sync_api import expect

    p = mobile
    p.set_default_timeout(3000)
    p.route("**/api/admin/me", lambda r: r.fulfill(json={"owner": False, "sections": ["stats"]}))
    owner(p)
    expect(p.locator("#income .empty")).to_be_visible()
    expect(p.locator("#income svg path.gl")).to_have_count(0)
    expect(p.locator("#dock a")).to_have_count(1)
    expect(p.locator("button.metric")).to_have_count(0)
    p.locator(".mobile-find").click()
    p.locator("#jumpQ").fill("#789")
    expect(p.locator("#jumpList button")).to_have_count(0)
    p.locator("#jumpQ").fill("@anna")
    expect(p.locator("#jumpList button")).to_have_count(0)


def test_location_favourites_and_low_load(client, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    p.set_default_timeout(3000)
    cfg = client.get("/api/app/config").json()
    cfg["servers"] = [
        {"id": 7, "name": "Tokyo", "country": "JP", "load": {"level": "low"}},
        {"id": 8, "name": "Berlin", "country": "DE", "load": {"level": "high"}},
        {"id": 9, "name": "Paris", "country": "FR", "incident": True, "load": {"level": "low"}},
        {"id": 10, "name": "Madrid", "country": "ES", "load": None},
    ]
    assert client.post("/api/admin/settings", headers=admin, json={
        "icons": "pulse", "motion": "lively", "layout": "fuji", "splash": "0"
    }).is_success
    p.route("**/api/app/config*", lambda r: r.fulfill(json=cfg))
    p.emulate_media(reduced_motion="reduce")
    p.goto("http://shop.test/app?preview=1&lang=ru")
    p.locator(".nav [data-tab=locs]").click()
    expect(p.locator(".nav [data-tab=locs] use")).to_have_attribute("href", "#pu-globe")
    p.evaluate("applyLook({attrs:{motion:'lively'}})")
    expect(p.locator("html")).to_have_attribute("data-motion", "off")
    p.locator("[data-server='8']").click()
    p.locator("[data-filter=fav]").click()
    expect(p.locator("#locList .loc")).to_have_count(1)
    expect(p.locator("#locList")).to_contain_text("Berlin")
    p.locator("[data-server='8']").click()
    expect(p.locator("#locList .empty")).to_be_visible()
    p.locator("[data-filter=low]").click()
    expect(p.locator("#locList .loc")).to_have_count(1)
    expect(p.locator("#locList")).to_contain_text("Tokyo")
    p.locator("#locQ").fill("Berlin")
    expect(p.locator("#locList .empty")).to_be_visible()
    empty = p.locator("#locList .empty")
    empty.get_by_role("button", name="Искать во всех локациях").click()
    expect(p.locator("#locQ")).to_have_value("Berlin")
    expect(p.locator("#locList .loc")).to_have_count(1)
    expect(p.locator("#locList")).to_contain_text("Berlin")
    p.locator("[data-filter=low]").click()
    empty.get_by_role("button", name="Сбросить фильтры").click()
    expect(p.locator("#locQ")).to_have_value("")
    expect(p.locator("#locList .loc")).to_have_count(4)
    assert p.evaluate("localStorage.getItem('kv_locations')") is None
    p.goto("http://shop.test/app")
    p.locator(".nav [data-tab=locs]").click()
    p.locator("[data-server='8']").click()
    p.reload()
    p.locator(".nav [data-tab=locs]").click()
    expect(p.locator("[data-server='8']")).to_have_attribute("aria-pressed", "true")


def test_latest_customer_filter_wins_and_double_extension_is_ignored(client, db, mobile):
    from playwright.sync_api import expect
    from app.models import User, now

    db.add(User(tg_id=751234, first_name="Роман", expires_at=now()+600))
    db.commit()
    p = mobile
    owner(p, "users")
    expect(p.locator("#ulist .uname")).to_have_text("Роман")
    p.evaluate("""() => {
      const orig = api;
      window.actions = [];
      api = async (url, opts) => {
        if (url.includes('status=blocked')) {
          return new Promise(resolve=>window.finishBlocked = ()=>resolve({items:[],total:0}));
        }
        if (url === '/users/751234/action'){
          actions.push(opts.body);
          return new Promise(resolve=>window.finishAction = ()=>resolve({}));
        }
        return orig(url,opts);
      };
    }""")
    p.locator("[data-status=blocked]").click()
    p.locator("[data-status=active]").click()
    expect(p.locator("#ulist")).not_to_have_attribute("aria-busy", "true")
    p.evaluate("finishBlocked()")
    expect(p.locator("#ulist .uname")).to_have_text("Роман")
    p.locator("#ulist .click").click()
    button = p.locator("#drawer .acts-grid button").first
    button.wait_for()
    button.evaluate("b=>{ b.click(); b.click(); }")
    assert p.evaluate("actions") == [{"action":"extend", "days":7}]
    p.keyboard.press("Escape")
    p.evaluate("finishAction()")
    expect(p.locator("#drawer.show")).to_have_count(0)
    expect(p.locator("#dock")).to_be_visible()
