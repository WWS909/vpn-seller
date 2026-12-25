"""Owner and People staff can moderate the entire review queue, without system settings."""
from app.models import Review, User
from app.reviews import normalize_photo
from test_review_photos import photo_payload


def test_review_queue_paging_search_and_counts(client, admin, db):
    first = User(tg_id=754001, username="user_review", first_name="Анна")
    second = User(tg_id=754002, username="different")
    db.add_all([first, second])
    db.flush()
    oldest = Review(user_id=first.id, text="Хороший сервис 100%_тест", stars=2, photo=normalize_photo(photo_payload()))
    db.add(oldest)
    db.flush()
    first_id = oldest.id
    db.add_all([Review(user_id=second.id, text=f"Review {i}", stars=5) for i in range(210)])
    db.add_all([Review(user_id=first.id, status="published", text="Published", stars=4),
                Review(user_id=second.id, status="rejected", text="Rejected", stars=1)])
    db.commit()
    url = "/api/admin/reviews/page"

    def page(**params):
        r = client.get(url, params=params, headers=admin)
        assert r.is_success
        return r.json()

    newest = page()
    assert newest["counts"] == {"pending": 211, "published": 1, "rejected": 1}
    assert newest["total"] == 211 and len(newest["items"]) == 25
    assert newest["items"][0]["id"] > newest["items"][-1]["id"] > first_id
    oldest_page = page(sort="oldest", limit=20)
    assert oldest_page["items"][0]["id"] == first_id
    final = page(page=999, limit=20)
    assert final["page"] == 11 and len(final["items"]) == 11
    for term in ("АННА", "@user_review", "754001", "100%_тест"):
        items = page(q=term)["items"]
        assert [r["id"] for r in items] == [first_id]
        assert items[0]["has_photo"] and "photo" not in items[0]
    assert page(q="100%_wrong")["total"] == 0
    assert page(q="999999999999999999999999999999")["total"] == 0
    assert page(stars=2, photos="with")["total"] == 1
    assert page(stars=2, photos="without")["total"] == 0
    assert page(status="published")["total"] == 1
    assert page(status="")["total"] == 213
    assert len(client.get("/api/admin/reviews", headers=admin).json()) == 200  # legacy API preserved
    assert client.post(f"/api/admin/reviews/{first_id}/published_with_photo", headers=admin).is_success
    assert page()["counts"] == {"pending": 210, "published": 2, "rejected": 1}
    assert page(stars=2, photos="with")["total"] == 0
    assert page(status="published", stars=2, photos="with")["items"][0]["photo_published"]
    assert client.get(url, params={"stars": 9}, headers=admin).status_code == 422
    assert client.get(url, params={"limit": 101}, headers=admin).status_code == 422
    assert client.get(url, params={"status": "unknown"}, headers=admin).status_code == 422
    assert client.get(url).status_code == 401


def test_review_queue_people_staff_can_moderate_but_not_set_reward(client, admin, db):
    from app import auth
    from app.models import TeamMember

    db.add_all([TeamMember(tg_id=755001, name="People", sections="people"),
                TeamMember(tg_id=755002, name="System", sections="people,system"),
                TeamMember(tg_id=755003, name="Support", sections="support")])
    user = User(tg_id=755004)
    db.add(user)
    db.flush()
    review = Review(user_id=user.id, text="Waiting")
    db.add(review)
    db.commit()
    rid = review.id
    assert client.post("/api/admin/settings", headers=admin, json={"review_reward_days": "5"}).is_success
    headers = lambda uid: {"Authorization": "Bearer " + auth.create_token("staff", team_tg=uid)}
    url = "/api/admin/reviews/page"
    people = headers(755001)
    result = client.get(url, headers=people).json()
    assert result["reward_days"] == 5 and result["can_edit_reward"] is False
    assert result["total"] == 1 and result["items"][0]["id"] == rid
    assert set(result) == {"items", "total", "page", "limit", "counts", "reward_days", "can_edit_reward"}
    assert client.get("/api/admin/settings", headers=people).status_code == 403
    assert client.post("/api/admin/settings", headers=people, json={"review_reward_days":"6"}).status_code == 403
    assert client.post(f"/api/admin/reviews/{rid}/published", headers=people).is_success
    assert client.get(url, headers=admin).json()["counts"]["published"] == 1
    assert client.get(url, headers=headers(755002)).json()["can_edit_reward"] is True
    assert client.get(url, headers=headers(755003)).status_code == 403
