"""Exercise first startup on the schema that existed before 1.5.0."""
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text


@pytest.fixture()
def previous_shop(env):
    from app import backup, db, migrate
    from app.main import app
    from app.models import Review, SupportMessage, Transaction, User

    with TestClient(app):
        assert not backup.listing()
        with db.SessionLocal() as session:
            user = User(tg_id=48101, first_name="Анна", expires_at=1940000000, device_limit=3)
            session.add(user)
            session.flush()
            session.add_all([
                Transaction(user_id=user.id, kind="purchase", amount=290, status="paid"),
                SupportMessage(user_id=user.id, text="Подключить телефон", from_admin=False),
                Review(user_id=user.id, text="Сработало", stars=5, status="published"),
            ])
            session.commit()
    with db.engine.begin() as conn:
        conn.execute(text("DROP INDEX uq_support_user_request"))
        conn.execute(text("ALTER TABLE support_messages DROP COLUMN request_id"))
        conn.execute(text("ALTER TABLE reviews DROP COLUMN photo_published"))
        conn.execute(text("ALTER TABLE reviews DROP COLUMN photo"))
    assert migrate.changes_pending(db.engine)
    db.engine.dispose()
    return app


def test_first_start_copies_previous_schema_and_can_restore_it(previous_shop):
    from app import backup, db, migrate
    from app.models import Review, SupportMessage, Transaction, User

    with TestClient(previous_shop) as c:
        assert c.get("/health").json()["ok"]
        assert not migrate.changes_pending(db.engine)
        archive, = backup.listing()
        assert archive["name"].endswith("-before-upgrade.zip")
        path = backup.file_of(archive["name"])
        assert backup.verify_archive(path)["orders"] == 1
        with zipfile.ZipFile(path) as z:
            data = json.loads(z.read("db.json"))["tables"]
            assert json.loads(z.read("meta.json"))["purpose"] == "before_upgrade"
            assert "photo" not in data["reviews"][0] and "request_id" not in data["support_messages"][0]
            assert data["support_messages"][0]["text"] == "Подключить телефон"
            assert data["transactions"][0]["status"] == "paid"
            assert data["users"][0]["tg_id"] == 48101
    db.engine.dispose()
    with TestClient(previous_shop):
        assert backup.listing() == [archive]
    db.engine.dispose()
    backup.restore(str(path), force=True)
    with db.SessionLocal() as s:
        assert s.query(SupportMessage).one().request_id is None
        assert s.query(Review).one().photo == ""
        assert s.query(Transaction).one().amount == 290
        assert s.query(User).one().device_limit == 3


@pytest.mark.parametrize("fault", ["space", "verification"])
def test_failed_first_backup_stops_schema_writes(previous_shop, monkeypatch, fault):
    from app import backup, db, migrate

    def fail(*args, **kwargs):
        raise OSError("test failure before migration")

    with monkeypatch.context() as patch:
        patch.setattr(backup, "_archive_data" if fault == "verification" else "_read_snapshot", fail)
        with pytest.raises(OSError, match="before migration"):
            with TestClient(previous_shop):
                pytest.fail("the app started without an archive")
    assert not backup.listing()
    assert not list(backup.backup_dir().glob(".backup-*"))
    assert migrate.changes_pending(db.engine)
    assert "request_id" not in {col["name"] for col in inspect(db.engine).get_columns("support_messages")}
    assert "photo" not in {col["name"] for col in inspect(db.engine).get_columns("reviews")}
    db.engine.dispose()
    with TestClient(previous_shop):
        assert len(backup.listing()) == 1
        assert not migrate.changes_pending(db.engine)
