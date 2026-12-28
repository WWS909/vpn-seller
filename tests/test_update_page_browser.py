"""Owner's upgrade screen on a narrow phone, backed by the real admin API."""
import os

import pytest

from conftest import Fake
from test_delivery_browser import mobile  # noqa: F401
from test_panel_browser import owner
from test_updates import _ready, _status, github  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH to test the update screen")


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_check_download_and_stage_progress(client, admin, env, github, mobile, lang):
    from playwright.sync_api import expect

    p = mobile
    ru = lang == "ru"
    p.set_viewport_size({"width": 320, "height": 680})
    p.add_init_script(f"localStorage.setItem('kn_admin_lang','{lang}')")
    _ready(env)
    owner(p, "updates")
    p.locator("#updCheck").click(timeout=5000)
    expect(p.locator("#updGo")).to_contain_text("1.2.0")
    Fake.reset()
    p.locator("#updMake").click()
    result = p.locator("#updBackupResult")
    expect(result).to_contain_text("создана" if ru else "created")
    assert not Fake.sent("sendDocument")
    p.locator("#updVerify").click()
    expect(result).to_contain_text("заказов 0" if ru else "orders 0")
    with p.expect_download() as downloading:
        p.locator("#updBackup button", has_text="ZIP").click()
    archive = downloading.value
    assert archive.suggested_filename.endswith(".zip") and archive.path().read_bytes()[:2] == b"PK"
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
    p.on("dialog", lambda dialog: dialog.accept())
    p.locator("#updGo").click()
    expect(p.locator(".updrun")).to_be_visible()
    expect(p.locator("#updGo")).to_be_disabled()
    expect(p.locator("#updAutoOn")).to_be_disabled()
    (env.data_dir / "update.request").unlink()
    _status(env, state="running", phase="health", to="1.2.0")
    p.evaluate("updPoll()")
    expect(p.locator("#updStage")).to_contain_text("5 / 5")
    _status(env, state="running", phase="rollback", to="1.2.0")
    p.evaluate("updPoll()")
    expect(p.locator("#updStage")).to_contain_text("Восстановление" if ru else "Restoring")
    _status(env, state="failed", to="1.2.0", reason="Failed to start")
    p.evaluate("updPoll()")
    expect(p.locator(".alert.r")).to_contain_text("1.1.0")
    expect(p.locator(".alert.r")).to_contain_text("Failed to start")
    expect(p.locator("#updGo")).to_be_enabled()
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")


def test_late_check_cannot_replace_another_page_and_failed_auto_is_reconciled(client, env, github, mobile):
    from playwright.sync_api import expect

    p = mobile
    _ready(env)
    owner(p, "updates")
    p.route("**/updates/auto", lambda route: route.fulfill(status=503, json={"detail": "Unavailable"}))
    p.locator("#updHour").select_option("7")
    expect(p.locator("#updHour")).to_have_value("1")
    p.locator("#updAutoOn").click()
    expect(p.locator("#updAutoOn")).to_be_enabled()
    expect(p.locator("#updAutoOn")).to_have_attribute("aria-pressed", "false")
    p.evaluate("""() => {
        const orig = window.fetch;
        window.fetch = async (path,opts)=>{
          const r = await orig(path,opts);
          if (path.endsWith('/updates/check')) await new Promise(res=>window.finishCheck=res);
          return r;
        };
    }""")
    p.locator("#updCheck").click()
    p.wait_for_function("typeof finishCheck === 'function'")
    p.evaluate("location.hash='#orders'")
    p.wait_for_function("page==='orders' && !document.getElementById('updHour')")
    p.evaluate("finishCheck()")
    p.wait_for_timeout(180)
    expect(p.locator("#updGo,#updHour")).to_have_count(0)
    assert p.evaluate("UPD===null && page==='orders'")
