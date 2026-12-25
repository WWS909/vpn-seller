"""Review pictures must stay private until explicitly moderated."""
import base64
import io

import pytest
from PIL import Image

from conftest import tg
from app import reviews as review_mod
from app.models import Review, User


def photo_payload():
    img = Image.new("RGB", (200, 150), "red")
    exif = Image.Exif()
    exif[0x010F] = "private device"
    output = io.BytesIO()
    img.save(output, format="JPEG", exif=exif)
    return base64.b64encode(output.getvalue()).decode("ascii")


def customer(client, db, uid):
    assert client.get("/api/app/me", headers=tg(uid)).is_success
    user = db.query(User).filter(User.tg_id == uid).one()
    user.expires_at = 1
    db.commit()


def test_review_image_moderation_and_privacy(client, admin, db):
    customer(client, db, 8001)
    assert client.post("/api/app/reviews", headers=tg(8001), json={
        "stars": 4, "text": "Good connection", "photo": photo_payload()
    }).json()["status"] == "pending"
    rid = client.get("/api/admin/reviews", headers=admin).json()[0]["id"]
    row = db.get(Review, rid)
    assert len(base64.b64decode(row.photo)) <= review_mod.MAX_PHOTO_STORED
    public_image = f"/api/app/reviews/{rid}/photo"
    admin_image = f"/api/admin/reviews/{rid}/photo"
    assert client.get(public_image).status_code == 404
    assert client.get(admin_image).status_code == 401
    private = client.get(admin_image, headers=admin)
    assert private.status_code == 200 and private.headers["cache-control"] == "no-store"
    with Image.open(io.BytesIO(base64.b64decode(private.json()["photo"]))) as img:
        assert img.format == "JPEG" and not img.getexif()
    assert client.get("/api/app/reviews/mine").status_code == 401
    mine = client.get("/api/app/reviews/mine", headers=tg(8001)).json()["items"][0]
    assert mine == {"id": rid, "stars": 4, "status": "pending", "at": row.created_at,
                    "text": "Good connection", "has_photo": True, "photo_published": False}
    assert client.get("/api/app/reviews/mine", headers=tg(8002)).json()["items"] == []
    assert client.get("/api/app/reviews").json()["count"] == 0

    # Text can be published without disclosing the attached photo.
    assert client.post(f"/api/admin/reviews/{rid}/published", headers=admin).is_success
    result = client.get("/api/app/reviews").json()
    assert result["count"] == 1 and result["ratings"] == [0, 0, 0, 1, 0]
    assert result["items"][0]["photo_id"] is None
    assert "photo" not in result["items"][0] and "tg_id" not in result["items"][0]
    assert client.get(public_image).status_code == 404
    assert not client.get("/api/app/reviews/mine", headers=tg(8001)).json()["items"][0]["photo_published"]
    assert client.post(f"/api/admin/reviews/{rid}/published_with_photo", headers=admin).is_success
    assert client.get("/api/app/reviews/mine", headers=tg(8001)).json()["items"][0]["photo_published"]
    assert client.get("/api/app/reviews").json()["items"][0]["photo_id"] == rid
    pic = client.get(public_image)
    assert pic.headers["content-type"] == "image/jpeg"
    assert pic.headers["cache-control"] == "no-store"
    assert client.post(f"/api/admin/reviews/{rid}/hide_photo", headers=admin).is_success
    assert client.get(public_image).status_code == 404
    assert client.get("/api/app/reviews").json()["count"] == 1
    assert client.post(f"/api/admin/reviews/{rid}/published_with_photo", headers=admin).is_success
    assert client.post(f"/api/admin/reviews/{rid}/rejected", headers=admin).is_success
    assert client.get(public_image).status_code == 404
    assert client.get("/api/app/reviews/mine", headers=tg(8001)).json()["items"][0]["status"] == "rejected"
    assert client.post(f"/api/admin/reviews/{rid}/delete", headers=admin).is_success
    assert client.get(admin_image, headers=admin).status_code == 404


def test_invalid_and_oversized_images_are_rejected_without_review(client, admin, db):
    customer(client, db, 8003)
    bad = [base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'/>").decode(),
           "not base64", "A" * (review_mod.MAX_PHOTO_B64 + 4)]
    for payload in bad:
        result = client.post("/api/app/reviews", headers=tg(8003), json={
            "text": "Fast service", "photo": payload
        })
        assert result.status_code in (400, 422)
    # A tiny compressed input with huge dimensions must be rejected before load.
    out = io.BytesIO()
    Image.new("1", (4000, 4000), 0).save(out, format="PNG")
    payload = base64.b64encode(out.getvalue()).decode()
    assert client.post("/api/app/reviews", headers=tg(8003), json={
        "text": "Fast service", "photo": payload
    }).status_code == 400
    assert client.get("/api/admin/reviews", headers=admin).json() == []


def test_photo_moderation_reward_is_still_once_and_reviews_off_hides_image(client, admin, db):
    from app.models import Transaction, now
    customer(client, db, 8004)
    user = db.query(User).filter(User.tg_id == 8004).one()
    user.expires_at = now() + 86400
    before = user.expires_at
    db.add(Transaction(user_id=user.id, kind="purchase", amount=199,
                       currency="RUB", method="card", gateway="platega", status="success"))
    db.commit()
    assert client.post("/api/admin/settings", headers=admin, json={"review_reward_days": "5"}).is_success
    assert client.post("/api/app/reviews", headers=tg(8004), json={
        "text": "Great", "photo": photo_payload()
    }).is_success
    rid = client.get("/api/admin/reviews", headers=admin).json()[0]["id"]
    assert client.post(f"/api/admin/reviews/{rid}/published_with_photo", headers=admin).json()["reward_days"] == 5
    assert client.post(f"/api/admin/reviews/{rid}/published", headers=admin).json()["reward_days"] == 0
    assert client.post(f"/api/admin/reviews/{rid}/published_with_photo", headers=admin).json()["reward_days"] == 0
    db.expire_all()
    assert user.expires_at == before + 5 * 86400
    assert client.post("/api/admin/settings", headers=admin, json={"reviews_enabled": "0"}).is_success
    assert client.get(f"/api/app/reviews/{rid}/photo").status_code == 404
    assert client.get("/api/app/reviews").json()["count"] == 0


def test_legacy_review_migration_is_idempotent(tmp_path):
    import sqlite3
    from sqlalchemy import create_engine
    from app import migrate
    path = tmp_path / "legacy-reviews.db"
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE reviews (id INTEGER PRIMARY KEY, user_id INTEGER, stars INTEGER, text TEXT, status VARCHAR(16), created_at INTEGER)")
        con.execute("INSERT INTO reviews VALUES (1, 2, 5, 'Old review', 'published', 111)")
    engine = create_engine(f"sqlite:///{path}")
    assert set(migrate.run(engine)) == {"reviews.photo", "reviews.photo_published"}
    assert migrate.run(engine) == []
    with sqlite3.connect(path) as con:
        assert con.execute("SELECT text, status, photo, photo_published FROM reviews").fetchone() == (
            "Old review", "published", "", 0)
    engine.dispose()


def test_review_image_in_portable_backup_round_trip(client, admin, db, tmp_path, monkeypatch):
    from app import backup, db as dbmod
    from app.config import settings
    import json
    import zipfile
    customer(client, db, 8005)
    assert client.post("/api/app/reviews", headers=tg(8005), json={
        "text": "Private photo", "photo": photo_payload()
    }).is_success
    row = db.query(Review).one()
    expected_photo = row.photo
    archive = backup.make(db)
    with zipfile.ZipFile(archive) as z:
        backed = json.loads(z.read("db.json"))["tables"]["reviews"][0]
    assert backed["photo"] == expected_photo
    assert backed["photo_published"] is False
    other = tmp_path / "review_restore"
    other.mkdir()
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{other}/fresh.db")
    monkeypatch.setattr(settings, "data_dir", other)
    try:
        assert backup.restore(str(archive))["reviews"] == 1
        with dbmod.SessionLocal() as fresh:
            restored = fresh.query(Review).one()
            assert restored.photo == expected_photo and restored.status == "pending"
            assert restored.photo_published is False
    finally:
        monkeypatch.undo()
        dbmod.init_engine()


def test_public_review_paging_sorting_and_filter_does_not_change_truthful_summary(client, db):
    from app.models import Review, User
    user = User(tg_id=32103, first_name="Demo")
    db.add(user)
    db.flush()
    payload = review_mod.normalize_photo(photo_payload())
    db.add_all([
        Review(user_id=user.id, stars=5, text="Older five", status="published"),
        Review(user_id=user.id, stars=1, text="Hidden photo", status="published", photo=payload),
        Review(user_id=user.id, stars=4, text="New four", status="published", photo=payload, photo_published=True),
        Review(user_id=user.id, stars=5, text="Pending", status="pending", photo=payload, photo_published=True),
        Review(user_id=user.id, stars=1, text="Rejected", status="rejected", photo=payload, photo_published=True),
    ])
    db.commit()
    data = client.get("/api/app/reviews?sort=highest&limit=2").json()
    assert data["count"] == data["matching"] == 3
    assert data["ratings"] == [1, 0, 0, 1, 1]
    assert data["average"] == 3.3 and data["next_offset"] == 2
    assert [r["text"] for r in data["items"]] == ["Older five", "New four"]
    second = client.get("/api/app/reviews?sort=highest&limit=2&offset=2").json()
    assert [r["text"] for r in second["items"]] == ["Hidden photo"] and second["next_offset"] is None
    photos = client.get("/api/app/reviews?photos=true&sort=lowest&limit=1").json()
    assert photos["ratings"] == data["ratings"] and photos["average"] == data["average"]
    assert photos["count"] == 3 and photos["matching"] == 1
    assert [r["text"] for r in photos["items"]] == ["New four"] and photos["next_offset"] is None
    assert client.get("/api/app/reviews?offset=1000001").status_code == 422


@pytest.mark.parametrize("boundary", ["before_commit", "first_commit", "reward_commit"])
def test_review_publication_and_bonus_commit_together(client, admin, db, boundary):
    """An interrupted moderation must leave both entitlement writes or neither."""
    from sqlalchemy import event
    from app import db as dbmod
    from app.models import Transaction, now
    from app.routers.admin_api import moderate

    customer(client, db, 8010)
    user = db.query(User).filter_by(tg_id=8010).one()
    before = now() + 86400
    user.expires_at = before
    uid = user.id
    db.add(Transaction(user_id=uid, kind="purchase", amount=199,
                       currency="RUB", method="card", gateway="platega", status="success"))
    db.commit()
    assert client.post("/api/admin/settings", headers=admin, json={"review_reward_days": "5"}).is_success
    assert client.post("/api/app/reviews", headers=tg(8010), json={
        "text": "Great", "photo": photo_payload()
    }).is_success
    rid = client.get("/api/admin/reviews", headers=admin).json()[0]["id"]

    def interrupt(session):
        if boundary == "reward_commit":
            # Reopen the database to see whether the marker is already durable.
            with dbmod.SessionLocal() as check:
                if not check.get(User, uid).review_rewarded_at:
                    return
        raise RuntimeError("simulated interruption")

    with dbmod.SessionLocal() as interrupted:
        event.listen(interrupted, "before_commit" if boundary == "before_commit" else "after_commit", interrupt)
        with pytest.raises(RuntimeError, match="simulated interruption"):
            moderate(rid, "published_with_photo", db=interrupted, admin="test")

    with dbmod.SessionLocal() as check:
        saved, review = check.get(User, uid), check.get(Review, rid)
        if boundary == "before_commit":
            assert (saved.expires_at, saved.review_rewarded_at) == (before, 0)
            assert review.status == "pending" and not review.photo_published
        else:
            assert saved.review_rewarded_at > 0
            assert saved.expires_at == before + 5 * 86400
            assert review.status == "published" and review.photo_published

    # An independent request retries after the interrupted session has closed.
    retry = client.post(f"/api/admin/reviews/{rid}/published_with_photo", headers=admin)
    assert retry.json()["reward_days"] == (5 if boundary == "before_commit" else 0)
    assert client.post(f"/api/admin/reviews/{rid}/published_with_photo", headers=admin).json()["reward_days"] == 0
    with dbmod.SessionLocal() as check:
        saved, review = check.get(User, uid), check.get(Review, rid)
        assert saved.review_rewarded_at > 0 and saved.expires_at == before + 5 * 86400
        assert review.status == "published" and review.photo_published


@pytest.mark.parametrize("active", [False, True])
def test_simultaneous_review_approvals_award_once(client, admin, db, monkeypatch, active):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.models import Transaction, now

    customer(client, db, 8011)
    user = db.query(User).filter_by(tg_id=8011).one()
    at = now()
    user.expires_at = at + 86400 if active else at - 86400
    expected = max(at, user.expires_at) + 5 * 86400
    db.add(Transaction(user_id=user.id, kind="purchase", amount=199,
                       currency="RUB", method="card", gateway="platega", status="success"))
    db.commit()
    monkeypatch.setattr(review_mod, "now", lambda: at)
    assert client.post("/api/admin/settings", headers=admin, json={"review_reward_days": "5"}).is_success
    for text in ("Text review", "Photo review"):
        assert client.post("/api/app/reviews", headers=tg(8011),
                           json={"text": text, "photo": photo_payload()}).is_success
    ids = [r["id"] for r in client.get("/api/admin/reviews", headers=admin).json()]
    barrier = Barrier(2)

    def approve(rid):
        barrier.wait(timeout=5)
        res = client.post(f"/api/admin/reviews/{rid}/published_with_photo", headers=admin)
        assert res.is_success
        return res.json()["reward_days"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(approve, ids)) == [0, 5]
    db.expire_all()
    assert user.review_rewarded_at == at and user.expires_at == expected
    assert all(r.status == "published" and r.photo_published for r in db.query(Review).all())
