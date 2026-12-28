"""Moderation at phone widths, and access for a People-only moderator."""
import json
import os

import pytest
from test_delivery_browser import mobile  # noqa: F401
from test_panel_browser import owner
from test_review_photos import photo_payload

pytestmark = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for mobile browser")


def test_review_queue_controls_preserve_filters_and_reward_draft(client, admin, db, mobile):
    from app.models import User, Review
    from app.reviews import normalize_photo
    from playwright.sync_api import expect

    user = User(tg_id=762001, first_name="Анна")
    db.add(user)
    db.flush()
    special = Review(user_id=user.id, text="Самый старый отзыв", stars=2, photo=normalize_photo(photo_payload()))
    db.add(special)
    db.flush()
    first = special.id
    db.add_all(Review(user_id=user.id, text=f"Отзыв {i}", stars=5) for i in range(26))
    db.commit()
    p = mobile
    p.set_default_timeout(5000)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    owner(p, "reviews")
    expect(p.locator("#rwList .review")).to_have_count(25)
    expect(p.locator("#rwTabs [data-rstatus=pending]")).to_contain_text("27")
    p.locator("#rwDays").fill("12")
    p.locator("#rwNext").click()
    expect(p.locator("#rwList .review")).to_have_count(2)
    expect(p.locator(f'[data-review-id="{first}"]')).to_be_visible()
    p.locator("#rwSort").select_option("oldest")
    expect(p.locator("#rwList .review").first).to_have_attribute("data-review-id", str(first))
    p.locator("#rwStars").select_option("2")
    expect(p.locator("#rwList .review")).to_have_count(1)
    p.locator("#rwPhotos").select_option("with")
    expect(p.locator("#rwList .review")).to_have_count(1)
    p.locator("#rwQuery").fill("несуществующий")
    p.locator("#rwQuery").press("Enter")
    expect(p.locator("#rwList .review")).to_have_count(0)
    p.get_by_role("button", name="Сбросить", exact=True).click()
    expect(p.locator("#rwList .review")).to_have_count(25)
    expect(p.locator("#rwDays")).to_have_value("12")
    p.locator("#rwQuery").fill("Самый старый")
    p.locator("#rwQuery").press("Enter")
    expect(p.locator("#rwList .review")).to_have_count(1)
    p.get_by_role("button", name="Только текст").click()
    expect(p.locator("#rwList .review")).to_have_count(0)
    expect(p.locator("#rwTabs [data-rstatus=pending]")).to_contain_text("26")
    p.locator("#rwTabs [data-rstatus=published]").click()
    expect(p.locator(f'[data-review-id="{first}"]')).to_be_visible()
    expect(p.locator("#rwQuery")).to_have_value("Самый старый")
    expect(p.locator("#rwDays")).to_have_value("12")
    p.get_by_role("button",name="На проверку",exact=True).click()
    expect(p.locator("#rwList .review")).to_have_count(0)
    p.locator("#rwTabs [data-rstatus=pending]").click()
    expect(p.locator(f'[data-review-id="{first}"]')).to_be_visible()
    expect(p.locator("#rwTabs [data-rstatus=pending]")).to_contain_text("27")
    p.set_viewport_size({"width":320,"height":740})
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    assert not errors


def test_people_only_staff_can_open_review_queue(client, admin, db, mobile):
    from app import auth
    from app.models import TeamMember, User, Review
    from playwright.sync_api import expect

    db.add(TeamMember(tg_id=762002, name="Moderator", sections="people"))
    user=User(tg_id=762003)
    db.add(user)
    db.flush()
    db.add(Review(user_id=user.id, text="Moderate me", stars=5))
    db.commit()
    token=auth.create_token("Moderator",team_tg=762002)
    mobile.add_init_script("sessionStorage.setItem('kn_admin',"+json.dumps(token)+")")
    mobile.goto("http://shop.test/admin#reviews")
    expect(mobile.locator("#rwList .review")).to_have_count(1)
    expect(mobile.locator("#rwDays")).to_have_count(0)
    expect(mobile.locator("#rwReward")).not_to_contain_text("Загрузка")
    mobile.get_by_role("button",name="Опубликовать",exact=True).click()
    expect(mobile.locator("#rwList .review")).to_have_count(0)
    expect(mobile.locator("#rwTabs [data-rstatus=published]")).to_contain_text("1")
