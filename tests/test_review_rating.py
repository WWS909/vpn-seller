"""The public rating selector filters the feed, never the store's reputation."""
from app.models import Review, User
from test_review_photos import photo_payload

REVIEWS = "/api/app/reviews"


def test_rating_and_public_photo_filters_page_together(client, db):
    user = User(tg_id=42181, first_name="Demo")
    db.add(user)
    db.flush()
    photo = photo_payload()

    def review(stars, text, status="published", image=photo, approved=True):
        return Review(user_id=user.id, stars=stars, text=text, status=status,
                      photo=image, photo_published=approved)

    db.add_all([
        review(4, "First"),
        review(1, "One"),
        review(4, "Text only", approved=False),
        review(5, "Five"),
        review(4, "Second"),
        review(4, "Missing file", image=""),
        review(4, "Pending", status="pending"),
        review(4, "Rejected", status="rejected"),
    ])
    db.commit()

    def feed(**params):
        response = client.get(REVIEWS, params=params)
        assert response.is_success
        body = response.json()
        assert set(body) == {"count", "average", "ratings", "items", "matching", "next_offset"}
        assert body["ratings"] == [1, 0, 0, 4, 1]
        assert body["count"] == 6 and body["average"] == 3.7
        assert all(set(i) == {"id", "stars", "text", "at", "name", "photo_id"} for i in body["items"])
        return body

    assert feed()["matching"] == 6
    for rating, count in enumerate([1, 0, 0, 4, 1], start=1):
        result = feed(rating=rating)
        assert result["matching"] == len(result["items"]) == count
        assert all(row["stars"] == rating for row in result["items"])
        assert result["next_offset"] is None
    rows = feed(rating=4)["items"]
    assert [r["text"] for r in rows] == ["Missing file", "Second", "Text only", "First"]
    assert rows[0]["photo_id"] is None and rows[2]["photo_id"] is None

    for sort in ("recent", "highest", "lowest"):
        params = dict(rating=4, photos=True, limit=1, sort=sort)
        first = feed(**params)
        second = feed(**params, offset=first["next_offset"])
        assert first["matching"] == second["matching"] == 2
        assert first["next_offset"] == 1 and second["next_offset"] is None
        assert first["items"] == [rows[1]] and second["items"] == [rows[3]]
        assert all(row["photo_id"] == row["id"] for row in (rows[1], rows[3]))
    past_end = feed(rating=4, photos=True, offset=2)
    assert past_end["matching"] == 2 and not past_end["items"] and past_end["next_offset"] is None
    assert feed(rating=2, photos=True)["matching"] == 0


def test_rating_validation_and_reviews_disabled(client, db, admin):
    for value in ("", "0", "6", "-1", "2.5", "five"):
        assert client.get(REVIEWS, params={"rating": value}).status_code == 422
    user = User(tg_id=42182)
    db.add(user)
    db.flush()
    db.add(Review(user_id=user.id, stars=5, text="Visible", status="published"))
    db.commit()
    assert client.get(REVIEWS, params={"rating": 5}).json()["matching"] == 1
    assert client.post("/api/admin/settings", headers=admin, json={"reviews_enabled": "0"}).is_success
    assert client.get(REVIEWS, params={"rating": 5}).json() == {
        "average": 0, "count": 0, "ratings": [0] * 5, "items": [], "matching": 0, "next_offset": None,
    }
