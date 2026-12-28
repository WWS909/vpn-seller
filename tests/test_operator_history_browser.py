"""Cursor-based operator history in the real inbox, with test-only data."""
import os

import pytest

from test_delivery_browser import mobile  # noqa: F401
from test_panel_browser import owner
from test_support_desk_browser import _customer

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for browser history")


def _append(db, user, start, end):
    from app.models import SupportMessage

    db.add_all(SupportMessage(user_id=user.id, text=f"Line {n}" + (" find" if n in (9, 55, 233) else ""))
               for n in range(start, end+1))
    db.commit()


def test_load_earlier_preserves_screen_search_poll_and_send(db, mobile):
    from playwright.sync_api import expect

    p = mobile
    p.set_default_timeout(6000)
    p.set_viewport_size({"width": 320, "height": 390})
    user = _customer(db, 88201, "Иван", "Oldest")
    _append(db, user, 2, 415)
    owner(p, "support")
    p.locator("[data-thread]").click()
    messages = p.locator("#supChat .m")
    expect(messages).to_have_count(200)
    p.locator("#supIn").fill("Draft")
    p.locator("#supFindToggle").click()
    p.locator("#supQuery").fill("find")
    expect(p.locator("#supResults")).to_have_text("1 / 1")
    older = p.locator("#supChat .sup-history")
    p.evaluate("""() => {
        const box=$('supChat');
        box.scrollTop=0;
        window.anchor=box.querySelector('.m');
        window.startY=anchor.getBoundingClientRect().top;
    }""")
    older.click()
    expect(messages).to_have_count(400)
    expect(p.locator("#supResults")).to_have_text("2 / 2")
    expect(p.locator("#supChat .current")).to_contain_text("Line 233")
    assert p.evaluate("anchor.isConnected && Math.abs(anchor.getBoundingClientRect().top-startY)<2")
    assert p.evaluate("$('supChat').scrollWidth <= $('supChat').clientWidth + 1")
    older.click()
    expect(messages).to_have_count(415)
    expect(older).to_have_count(0)
    expect(messages.first).to_contain_text("Oldest")
    expect(p.locator("#supResults")).to_have_text("3 / 3")
    p.locator("#supOlder").click()
    expect(p.locator("#supChat .current")).to_contain_text("Line 55")
    _append(db, user, 416, 416)
    p.evaluate("$('supRetry').click()")
    expect(messages).to_have_count(416)
    expect(messages.last).to_contain_text("Line 416")
    expect(p.locator("#supChat .current")).to_contain_text("Line 55")
    expect(p.locator("#supIn")).to_have_value("Draft")
    p.locator("#supReply").click()
    expect(messages).to_have_count(417)
    expect(messages.first).to_contain_text("Oldest")
    expect(messages.last).to_contain_text("Draft")
    expect(older).to_have_count(0)


def test_delayed_history_cannot_replace_another_customer(db, mobile):
    from playwright.sync_api import expect

    p = mobile
    p.set_default_timeout(6000)
    user = _customer(db, 88202, "Иван", "Old question")
    _append(db, user, 2, 210)
    _customer(db, 88203, "Лена", "New question")
    owner(p, "support")
    p.locator("[data-thread='88202']").click()
    expect(p.locator("#supChat .sup-history")).to_have_count(1)
    p.evaluate("""() => {
        const orig=api;
        window.olderReads=0;
        api=(path,opts)=>{
            if (!path.includes('before_id=')) return orig(path,opts);
            olderReads++;
            return new Promise(resolve=>window.finishHistory=()=>resolve({
                user:{tg_id:88202},messages:[{id:1,text:'Old question'}],has_more:false
            }));
        };
        const older=$('supChat').querySelector('.sup-history');
        older.click();older.click();
    }""")
    assert p.evaluate("olderReads===1")
    _append(db, user, 211, 211)
    p.evaluate("$('supRetry').click()")
    expect(p.locator("#supChat .m")).to_have_count(201)
    p.keyboard.press("Escape")
    p.locator("[data-thread='88203']").click()
    expect(p.locator("#supIn")).to_have_attribute("data-recipient", "88203")
    p.locator("#supIn").fill("Different answer")
    p.evaluate("finishHistory()")
    expect(p.locator("#supChat .tx")).to_have_text(["New question"])
    expect(p.locator("#supIn")).to_have_value("Different answer")


def test_first_older_page_after_send_retry_and_long_absence(db, mobile):
    from playwright.sync_api import expect

    p = mobile
    p.set_default_timeout(6000)
    p.add_init_script("localStorage.setItem('kn_admin_lang','en')")
    user = _customer(db, 88204, "Jane", "Oldest")
    _append(db, user, 2, 200)
    owner(p, "support")
    p.locator("[data-thread]").click()
    history = p.locator("#supChat .sup-history")
    messages = p.locator("#supChat .m")
    expect(messages).to_have_count(200)
    expect(history).to_have_count(0)
    p.locator("#supIn").fill("Answer")
    p.locator("#supReply").click()
    expect(history).to_have_text("Load earlier messages")
    expect(messages).to_have_count(200)
    p.route("**/api/admin/support/88204?before_id=*", lambda r: r.fulfill(status=503, json={}), times=1)
    history.click()
    expect(history).not_to_have_text("Load earlier messages")
    expect(history).to_be_enabled()
    expect(messages).to_have_count(200)
    history.click()
    expect(messages).to_have_count(201)
    _append(db, user, 202, 407)
    p.evaluate("$('supRetry').click()")
    expect(history).to_have_text("Load missing messages")
    history.click()
    expect(history).to_have_count(0)
    expect(messages).to_have_count(407)
    ids = messages.evaluate_all("els=>els.map(el=>Number(el.dataset.mid))")
    assert ids == sorted(set(ids))
