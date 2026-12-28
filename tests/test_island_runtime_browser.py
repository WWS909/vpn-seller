"""Exercise the shop's real WebGL scene, including Telegram sheet resizing."""
import os

import pytest

from test_delivery_browser import mobile  # noqa: F401
from test_flow_browser import _with_island

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for mobile browser")


def test_island_mesh_upload_and_collapsed_webview(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _with_island(client, admin, page)
    page.add_init_script("""(() => {
      window.meshes = [];
      const proto = WebGLRenderingContext.prototype;
      for (const name of ["bufferData", "bufferSubData", "drawArrays"]) {
        const original = proto[name];
        proto[name] = function(...args) {
          if (this.canvas.id === "windCanvas") {
            if (name === "bufferData") {
              meshes.push({allocated:args[1], end:0, chunks:0, contiguous:true, draws:0});
            } else {
              const record = meshes[meshes.length - 1];
              if (name === "bufferSubData") {
                record.contiguous &&= args[1] === record.end;
                record.end += args[2].byteLength;
                record.chunks++;
              } else record.draws++;
            }
          }
          return original.apply(this,args);
        };
      }
    })()""")
    page.goto("http://shop.test/app?preview=1&lang=ru")
    page.locator("#windOpen").wait_for()
    # Include a basic island and the largest city, with different final pages.
    for stage in (0, 5):
        page.evaluate("stage => openWind(false, stage)", stage)
        page.wait_for_function("() => meshes[meshes.length - 1].draws > 2")
        mesh = page.evaluate("meshes[meshes.length - 1]")
        assert mesh["contiguous"] and mesh["chunks"] > 1
        assert mesh["end"] == mesh["allocated"] > 0
        assert page.evaluate("windCanvas.getContext('webgl').getError()") == 0
        if stage == 0:
            page.locator("#wEnter").click()

    pins = page.locator("#windScreen [data-route]:visible")
    expect(pins).to_have_count(3)
    # Collapsing the canvas does not necessarily set document.hidden.
    page.evaluate("windCanvas.style.display='none'")
    expect(pins).to_have_count(0)
    assert not page.evaluate("document.hidden")
    draws = page.evaluate("meshes[1].draws")
    page.wait_for_timeout(200)
    assert page.evaluate("meshes[1].draws") == draws
    # Restoring the exact same dimensions while minimized must not restart it.
    page.evaluate("""() => {
      windScene.suspend(true);
      windCanvas.style.display = "";
      window.dispatchEvent(new Event("resize"));
    }""")
    page.wait_for_timeout(120)
    assert page.evaluate("meshes[1].draws") == draws
    page.evaluate("windScene.suspend(false)")
    page.wait_for_function("n => meshes[1].draws > n", arg=draws)
    expect(pins).to_have_count(3)
    assert page.evaluate("meshes.length") == 2
    page.locator("#wEnter").click()
    assert not errors


def test_island_keyboard_controls_with_motion_off(client, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    _with_island(client, admin, page, motion="off")
    page.goto("http://shop.test/app?preview=1&lang=en")
    page.locator("#windOpen").click()
    pin = page.locator('#windScreen [data-route="locs"]')
    expect(pin).to_be_visible()
    handle = pin.element_handle()
    initial = pin.evaluate("el => el.style.transform")
    previous = initial
    for key in ("ArrowLeft", "ArrowDown", "=", "-"):
        page.keyboard.press(key)
        page.wait_for_function("([el,last]) => el.style.transform !== last", arg=[handle, previous])
        previous = pin.evaluate("el => el.style.transform")
    page.keyboard.press("Home")
    page.wait_for_function("([el,start]) => el.style.transform === start", arg=[handle, initial])
    # Browser and accessibility zoom shortcuts remain available.
    assert page.evaluate("""windScreen.dispatchEvent(new KeyboardEvent("keydown",
        {key:"+",ctrlKey:true,cancelable:true}))""")
    pin.press("Enter")
    expect(page.locator("#s-locs")).to_be_visible()
