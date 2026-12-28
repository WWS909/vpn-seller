"""Rating filters and the public photo viewer in a phone-sized Telegram shop."""
import base64
import io
import json
import os
import re

import pytest
from PIL import Image

from app.models import Review, User, now
from conftest import init_data
from e2e.e2e import STUB
from test_delivery_browser import mobile  # noqa: F401

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for mobile browser")


def _jpeg(width, height, color):
    # Synthetic aspect-ratio fixtures for the viewer, no customer photos.
    out = io.BytesIO()
    Image.new("RGB", (width, height), color).save(out, "JPEG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def _open_reviews(page, client, admin, db, lang):
    from playwright.sync_api import expect

    reader = User(tg_id=86501, first_name="Тест", expires_at=now() + 86400)
    author = User(tg_id=86502, first_name="Анна")
    db.add_all([reader, author])
    db.flush()
    wide, tall = _jpeg(1100, 400, "#426777"), _jpeg(360, 1100, "#734558")

    def review(stars, text, photo="", approved=False, status="published"):
        return Review(user_id=author.id, stars=stars, status=status, text=text,
                      photo=photo, photo_published=approved)

    db.add_all([review(5, f"Тест {i}") for i in range(12)])
    db.add_all([
        review(1, "Без фотографии"),
        review(3, "Обычный отзыв"),
        review(5, "Другая оценка", wide, True),
        review(4, "Первая фотография", wide, True),
        review(4, "Вертикальный снимок", tall, True),
        review(4, "Фото скрыто", wide),
        review(4, "Хотелось бы больше локаций в Азии.", wide, True),
        review(4, "На проверке", tall, True, "pending"),
        review(4, "Скрытый отзыв", wide, True, "rejected"),
    ])
    db.commit()
    assert client.post("/api/admin/settings", headers=admin, json={
        "layout": "flow", "brand_name": "FURAI VPN", "theme_mode": "dark", "splash": "0",
    }).is_success
    page.add_init_script(STUB % {
        "init": json.dumps(init_data(reader.tg_id, lang=lang)), "scheme": '"dark"',
        "user": json.dumps({"id": reader.tg_id, "language_code": lang}),
    })
    page.set_viewport_size({"width": 320, "height": 740})
    page.goto(f"http://shop.test/app?lang={lang}")
    page.wait_for_function("() => ME?.tg_id === 86501")
    page.locator("#quickRows button[onclick='sheetReviews()']").click()
    expect(page.locator("#rvList .review")).to_have_count(12)


def test_rating_filter_focus_paging_and_empty_combination(client, admin, db, mobile):
    from playwright.sync_api import expect

    page = mobile
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _open_reviews(page, client, admin, db, "ru")
    score = page.locator(".rv-score strong").inner_text()
    counts = page.locator(".rv-distribution button > span:last-child")
    expect(counts).to_have_text(["13", "4", "1", "0", "1"])
    expect(page.locator('[data-rank="2"]')).to_be_disabled()
    page.locator('[data-rank="5"]').click()
    expect(page.locator("#rvResults")).to_have_text("5 ★ · Найдено: 13")
    page.locator("#rvMore").press("Enter")
    expect(page.locator("#rvList .review")).to_have_count(13)
    expect(page.locator("#rvMore")).to_be_hidden()
    expect(page.locator("#rvList .review").last).to_be_focused()
    rank = page.locator('[data-rank="4"]')
    rank.press("Enter")
    expect(page.locator("#rvResults")).to_have_text("4 ★ · Найдено: 4")
    expect(rank).to_be_focused()
    expect(rank).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".rv-thumb")).to_have_count(3)
    page.locator("#rvOnlyPhotos").click()
    expect(page.locator("#rvResults")).to_have_text("4 ★ · С фото: 3")
    page.locator("#rvSort").select_option("lowest")
    expect(page.locator("#rvList")).to_have_attribute("aria-busy", "false")
    expect(page.locator("#rvList .review")).to_have_count(3)
    expect(page.locator("#rvList")).not_to_contain_text("Фото скрыто")
    expect(page.locator(".rv-score strong")).to_have_text(score)
    expect(counts).to_have_text(["13", "4", "1", "0", "1"])
    assert page.locator("#rvPanel").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    if os.getenv("REVIEW_FILTER_SCREENSHOT"):
        page.evaluate("document.getElementById('sheet').scrollTop=0")
        page.screenshot(path=os.environ["REVIEW_FILTER_SCREENSHOT"], animations="disabled")
    assert page.locator('[data-rank="2"] i span').evaluate("el => el.offsetWidth") == 0
    page.locator('[data-rank="1"]').click()
    expect(page.locator("#rvList .empty")).to_contain_text("Нет отзывов с такими фильтрами")
    expect(page.locator("#rvResults")).to_have_text("1 ★ · С фото: 0")
    page.locator("#rvAllStars").press("Enter")
    expect(page.locator("#rvResults")).to_have_text("С фото: 4")
    expect(page.locator("#rvAllStars")).to_be_hidden()
    expect(page.locator("#rvOnlyPhotos")).to_have_attribute("aria-pressed", "true")
    assert page.locator("#rvPanel").evaluate("el => el.contains(document.activeElement)")
    assert not errors


def test_gallery_keyboard_swipe_and_small_viewports(client, admin, db, mobile):
    from playwright.sync_api import expect

    page = mobile
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    _open_reviews(page, client, admin, db, "en")
    page.locator('[data-rank="4"]').click()
    page.locator("#rvOnlyPhotos").click()
    expect(page.locator("#rvResults")).to_have_text("4 ★ · With photos: 3")
    thumbs = page.locator(".rv-thumb")
    ids = thumbs.evaluate_all("els => els.map(el => el.dataset.photo)")
    assert len(ids) == 3
    thumbs.last.click()
    viewer = page.locator("#rvViewer")
    image = page.locator("#rvViewerImage")
    close = page.locator("#rvViewerClose")

    def current(index):
        expect(page.locator("#rvPosition")).to_have_text(f"{index + 1} / 3")
        expect(image).to_have_attribute("src", re.compile(rf"/reviews/{ids[index]}/photo\?view="))
        expect(image).to_be_visible()
        expect(page.locator("#rvPrev")).to_have_attribute("aria-disabled", str(index == 0).lower())
        expect(page.locator("#rvNext")).to_have_attribute("aria-disabled", str(index == 2).lower())

    current(2)
    expect(close).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(page.locator("#rvNext")).to_be_focused()
    page.keyboard.press("Tab")
    expect(close).to_be_focused()
    page.keyboard.press("ArrowRight")
    current(2)
    page.keyboard.press("ArrowLeft")
    current(1)
    # A portrait image must leave both controls accessible, even in landscape.
    for w, h in ((812, 320), (320, 420), (320, 740)):
        page.set_viewport_size({"width": w, "height": h})
        for control in (close, image, page.locator("#rvGallery")):
            expect(control).to_be_in_viewport(ratio=0.99)
        assert viewer.evaluate("el => el.scrollWidth <= el.clientWidth + 1 && el.scrollHeight <= el.clientHeight + 1")
    page.get_by_role("button", name="Previous photo").click()
    current(0)
    # Dispatch real touch input rather than calling the navigation helper.
    session = page.context.new_cdp_session(page)
    session.send("Emulation.setTouchEmulationEnabled", {"enabled": True})

    def swipe(start, end):
        for kind, x in (("touchStart", start), ("touchMove", (start + end) // 2), ("touchMove", end)):
            session.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": 345}]})
        session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})

    swipe(200, 180)
    current(0)
    swipe(250, 70)
    current(1)
    swipe(70, 250)
    current(0)
    page.keyboard.press("Escape")
    expect(viewer).to_be_hidden()
    expect(thumbs.last).to_be_focused()
    expect(page.locator("#rvResults")).to_have_text("4 ★ · With photos: 3")
    thumbs.first.click()
    current(0)
    page.evaluate("tg.BackButton.cb()")
    expect(viewer).to_be_hidden()
    expect(thumbs.first).to_be_focused()
    expect(page.locator("#rvPanel")).to_be_visible()
    assert not errors


def test_draft_is_scoped_and_photos_are_never_kept_in_tab_storage(client, db, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    _open_reviews(page, client, admin, db, "ru")
    page.locator("#rvCompose").click()
    page.locator("#rvStars button").nth(2).click()
    page.locator("#rvText").fill("Пользуюсь на телефоне")
    page.locator("#rvFile").set_input_files({
        "name": "demo.jpg", "mimeType": "image/jpeg",
        "buffer": base64.b64decode(_jpeg(40, 40, "#ba8445")),
    })
    expect(page.locator("#rvImage")).to_be_visible()
    draft = json.loads(page.evaluate("sessionStorage.getItem('vpn.review.86501')"))
    assert draft == {"text": "Пользуюсь на телефоне", "stars": 3, "attached": True}
    page.reload()
    page.locator("#quickRows button[onclick='sheetReviews()']").click()
    expect(page.locator("#rvCompose")).to_have_text("Продолжить отзыв")
    page.locator("#rvCompose").click()
    expect(page.locator("#rvStars button").nth(2)).to_be_focused()
    expect(page.locator("#rvText")).to_have_value(draft["text"])
    expect(page.locator("#rvImage")).to_be_hidden()
    expect(page.locator("#rvPhotoHint")).to_be_visible()
    page.locator("#rvDiscard").click()
    expect(page.locator("#rvCompose")).to_be_visible()
    assert page.evaluate("sessionStorage.getItem('vpn.review.86501')") is None
    page.locator("#rvCompose").click()
    expect(page.locator("#rvStars button.on")).to_have_count(0)
    expect(page.locator("#rvText")).to_have_value("")


def test_failed_upload_preserves_review_and_late_success_clears_only_own_draft(client, db, admin, mobile):
    from playwright.sync_api import expect

    page = mobile
    _open_reviews(page, client, admin, db, "en")
    page.locator("#rvCompose").click()
    page.locator("#rvText").fill("Keep this draft")
    page.locator("#rvStars button").last.click()
    page.evaluate("""() => {
        const original = API.call.bind(API);
        window.sends = 0;
        API.call = async (path, opts) => {
          if (path==='/api/app/reviews' && opts?.method==='POST') {
            if (++sends === 1) return {};
            await new Promise(resolve => {window.finishReview=resolve});
          }
          return original(path, opts);
        };
    }""")
    page.locator("#rvSubmit").click()
    expect(page.locator("#rvWriteStatus")).not_to_be_empty()
    expect(page.locator("#rvText")).to_have_value("Keep this draft")
    page.locator("#rvSubmit").click()
    page.wait_for_function("!!window.finishReview")
    page.locator("#sheet .sheet-x").click()
    page.locator("#quickRows button[onclick='sheetReviews()']").click()
    expect(page.locator("#rvCompose")).to_be_disabled()
    page.evaluate("finishReview()")
    expect(page.locator("#rvCompose")).to_be_enabled()
    expect(page.locator("#rvMine")).to_contain_text("Keep this draft")
    assert page.evaluate("sends===2 && sessionStorage.getItem('vpn.review.86501')===null")
    page.locator("#rvCompose").click()
    expect(page.locator("#rvText")).to_have_value("")


def test_pending_filter_keeps_controls_still_and_ignores_an_older_response(client, admin, db, mobile):
    """Changing a filter must not move the next tap target during a slow read."""
    from playwright.sync_api import expect

    p = mobile
    _open_reviews(p, client, admin, db, "ru")
    p.locator("#sheet").evaluate("""sheet => Promise.allSettled(
        sheet.getAnimations({subtree:true}).filter(a=>Number.isFinite(a.effect.getComputedTiming().endTime))
            .map(a=>a.finished))""")
    photo = p.locator("#rvOnlyPhotos")
    p.evaluate("""() => {
        const api=API.call.bind(API);
        window.pendingFilters=[];
        API.call=(path,opts)=>{
            if(!path.startsWith('/api/app/reviews?'))return api(path,opts);
            const read=api(path,opts);
            return new Promise(resolve=>pendingFilters.push(async()=>resolve(await read)));
        };
        $('sheet').scrollTop=0;
    }""")
    y = photo.bounding_box()["y"]
    p.locator('[data-rank="4"]').click()
    expect(p.locator("#rvList")).to_have_attribute("aria-busy", "true")
    assert abs(photo.bounding_box()["y"]-y) < 2
    photo.click()
    assert abs(photo.bounding_box()["y"]-y) < 2
    p.evaluate("pendingFilters[1]()")
    expect(p.locator("#rvResults")).to_have_text("4 ★ · С фото: 3")
    assert abs(photo.bounding_box()["y"]-y) < 2
    p.evaluate("pendingFilters[0]()")
    expect(p.locator("#rvList .review")).to_have_count(3)
    expect(photo).to_have_attribute("aria-pressed", "true")
    p.locator('[data-rank="1"]').click()
    p.evaluate("pendingFilters[2]()")
    expect(p.locator("#rvList .empty")).to_be_visible()
    assert abs(photo.bounding_box()["y"]-y) < 2
    p.keyboard.press("Escape")
    expect(p.locator("#sheet")).not_to_have_class("sheet on")
