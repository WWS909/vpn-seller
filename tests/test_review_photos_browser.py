"""The new photo workflow in the actual mini app and mobile admin panel."""
import json
import os

import pytest

from conftest import init_data
from test_delivery_browser import mobile  # noqa: F401



pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for mobile browser")


@pytest.mark.parametrize("furai", [False, True])
def test_review_photo_sent_privately_and_moderated_on_mobile(client, admin, db, mobile, furai):
    from app.models import User, now
    from e2e.e2e import STUB
    from playwright.sync_api import expect

    uid = 86001
    db.add(User(tg_id=uid, first_name="Тест", expires_at=now() + 86400))
    db.commit()
    settings = {"splash": "0"}
    if furai:
        settings.update(layout="flow", brand_name="FURAI VPN", theme_mode="dark")
    assert client.post("/api/admin/settings", headers=admin, json=settings).is_success
    mobile.add_init_script(STUB % {"init": json.dumps(init_data(uid)), "scheme": '"dark"',
                                  "user": json.dumps({"id": uid, "language_code": "ru"})})
    mobile.route("**/telegram-web-app.js", lambda route: route.fulfill(body="", content_type="application/javascript"))
    errors = []
    mobile.on("pageerror", lambda e: errors.append(str(e)))
    mobile.goto("http://shop.test/app")
    mobile.wait_for_function("() => ME?.tg_id === 86001")
    # Use the actual storefront shortcut, not a script-only entry.
    review_entry=mobile.locator("#quickRows button[onclick='sheetReviews()']")
    expect(review_entry).to_be_visible()
    review_entry.click()
    expect(mobile.locator("#rvCompose")).to_be_visible()
    mobile.locator("#rvCompose").click()
    expect(mobile.locator("#rvText")).to_be_visible()
    expect(mobile.locator("#rvStars button[aria-pressed='true']")).to_have_count(0)
    mobile.locator("#rvText").fill("Всё отлично")
    expect(mobile.locator("#rvCount")).to_have_text("11 / 1000")
    mobile.locator("#rvSubmit").click()
    expect(mobile.locator("#toast")).to_contain_text("Выберите оценку")
    mobile.evaluate("window.__ratingNode=document.querySelectorAll('#rvStars button')[3]")
    mobile.locator("#rvStars button").nth(3).click()
    expect(mobile.locator("#rvStars button").nth(3)).to_have_attribute("aria-pressed", "true")
    assert mobile.evaluate("() => __ratingNode===document.querySelectorAll('#rvStars button')[3] && document.activeElement===__ratingNode")
    mobile.locator(".rv-back").click()
    mobile.locator("#rvCompose").click()
    expect(mobile.locator("#rvText")).to_have_value("Всё отлично")
    # Synthetic picture, not an actual measured VPN benchmark.
    import io
    from PIL import Image, ImageDraw
    pic = Image.new("RGB", (480, 300), "#192238")
    draw = ImageDraw.Draw(pic)
    draw.rounded_rectangle((12, 12, 468, 288), radius=22, fill="#23314a", outline="#e76052", width=2)
    draw.ellipse((300, 42, 402, 144), fill="#efb17f")
    draw.polygon(((44, 226), (170, 87), (259, 185), (322, 128), (439, 226)), fill="#495979")
    draw.polygon(((170, 87), (207, 135), (170, 126), (146, 132)), fill="#d9e8ed")
    draw.text((34, 248), "FURAI / DEMO PHOTO", fill="#ffffff", font_size=16)
    out = io.BytesIO()
    pic.save(out, format="JPEG")
    fixture = {"name":"demo.jpg", "mimeType":"image/jpeg", "buffer":out.getvalue()}
    mobile.locator("#rvFile").set_input_files(fixture)
    expect(mobile.locator("#rvImage")).to_be_visible()
    mobile.locator("#rvRemove").click()
    expect(mobile.locator("#rvImage")).to_be_hidden()
    mobile.locator("#rvFile").set_input_files(fixture)
    expect(mobile.locator("#rvImage")).to_be_visible()
    mobile.locator("#rvSubmit").click()
    expect(mobile.locator("#toast")).to_contain_text("после проверки")
    expect(mobile.locator(".rv-own")).to_contain_text("На проверке")
    expect(mobile.locator(".rv-own")).to_contain_text("Всё отлично")
    expect(mobile.locator(".rv-own")).to_contain_text("Фото не опубликовано")
    assert mobile.locator(".review .rv-photo").count() == 0
    assert not errors

    mobile.goto("http://shop.test/admin#reviews")
    mobile.locator("#loginPass").fill("correct-horse-battery")
    mobile.locator(".lcard button").click()
    mobile.get_by_role("button", name="Посмотреть фото").click()
    expect(mobile.locator(".review-photobox img")).to_be_visible()
    # Approve only text: photo stays private. Then explicitly approve with photo.
    mobile.get_by_role("button", name="Только текст").click()
    mobile.get_by_role("button", name="Опубликован", exact=False).first.click()
    mobile.get_by_role("button", name="Посмотреть фото").click()
    expect(mobile.locator(".review-photobox img")).to_be_visible()
    mobile.on("dialog", lambda dialog: dialog.accept())
    mobile.get_by_role("button", name="Опубликовать с фото").click()
    expect(mobile.locator(".review-photobox")).to_contain_text("Фото опубликовано")
    mobile.goto("http://shop.test/app")
    mobile.wait_for_function("() => ME?.tg_id === 86001")
    mobile.evaluate("sheetReviews()")
    expect(mobile.locator(".rv-summary")).to_contain_text("4")
    expect(mobile.locator(".rv-own")).to_contain_text("Опубликован")
    expect(mobile.locator(".rv-own")).to_contain_text("Фото опубликовано")
    expect(mobile.locator(".review .rv-photo")).to_be_visible()
    mobile.locator(".rv-thumb").click()
    expect(mobile.locator("#rvViewerImage")).to_be_visible()
    mobile.keyboard.press("Escape")
    expect(mobile.locator("#rvViewer")).to_be_hidden()
    # If a published photo disappears or the request fails, retain the
    # viewer's close action and let the customer explicitly retry.
    pattern="**/api/app/reviews/*/photo?view=*"
    fail=lambda route: route.fulfill(status=503,body="temporary unavailable")
    mobile.route(pattern,fail)
    mobile.locator(".rv-thumb").click()
    expect(mobile.locator("#rvViewerStatus")).to_contain_text("Фото не загрузилось")
    expect(mobile.locator("#rvViewerRetry")).to_be_visible()
    expect(mobile.locator("#rvViewerImage")).to_be_hidden()
    mobile.locator("#rvViewerClose").focus()
    mobile.keyboard.press("Shift+Tab")
    expect(mobile.locator("#rvViewerRetry")).to_be_focused()
    assert mobile.locator("#sheet .sheet-x").evaluate("el=>el.inert || el.closest('.sheet-heading')?.inert")
    mobile.unroute(pattern,fail)
    mobile.locator("#rvViewerRetry").click()
    expect(mobile.locator("#rvViewerImage")).to_be_visible()
    expect(mobile.locator("#rvViewerRetry")).to_be_hidden()
    mobile.locator("#rvViewerClose").click()
    expect(mobile.locator("#rvViewer")).to_be_hidden()
    assert mobile.locator(".rv-thumb").evaluate("el=>document.activeElement===el")
    mobile.locator("#rvOnlyPhotos").click()
    expect(mobile.locator("#rvResults")).to_contain_text("С фото: 1")
    mobile.set_viewport_size({"width":320,"height":740})
    assert mobile.locator("#rvPanel").evaluate("el=>el.scrollWidth <= el.clientWidth + 1")
    assert not errors
    mobile.set_viewport_size({"width":390,"height":844})
    if furai and os.getenv("REVIEW_SHEET_SCREENSHOT"):
        mobile.screenshot(path=os.environ["REVIEW_SHEET_SCREENSHOT"], animations="disabled")
