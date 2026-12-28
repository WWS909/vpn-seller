"""The update, migration and restore paths share one host and one command queue."""
import concurrent.futures
import datetime as dt
import fcntl
import json
import subprocess
import tarfile
import threading

import pytest

from conftest import Fake, init_data
from test_backup_reliability import _shell_function
from test_updates import _ready, _status, github  # noqa: F401


def test_update_and_move_cannot_overwrite_each_other(env):
    from app import updates
    commands = [{"by": "owner", "to": "1.5.0"}, {"by": "other", "action": "postgres"}]
    barrier = threading.Barrier(2)

    def push(command):
        barrier.wait(timeout=5)
        try:
            updates.publish_request(command)
            return command
        except ValueError as exc:
            assert str(exc) == "running"

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        winner, = [c for c in pool.map(push, commands) if c]
    assert json.loads((env.data_dir / "update.request").read_text()) == winner
    assert not list(env.data_dir.glob(".request-*"))


def test_update_version_and_queue_are_checked(client, admin, env, github, monkeypatch):
    _ready(env)
    client.post("/api/admin/updates/check", headers=admin)
    run = "/api/admin/updates/run?expected="
    assert client.post(run + "1.3.0", headers=admin).json()["detail"] == "check_version"
    monkeypatch.setenv("UPDATE_BRANCH", "different")
    assert not client.get("/api/admin/updates", headers=admin).json()["latest"]
    assert client.post(run + "1.2.0", headers=admin).status_code == 409
    monkeypatch.delenv("UPDATE_BRANCH")
    assert not (env.data_dir / "update.request").exists()
    assert client.post(run + "1.2.0", headers=admin).json()["requested_at"]
    assert client.post(run + "1.2.0", headers=admin).json()["detail"] == "running"
    (env.data_dir / "update.request").unlink()
    _status(env, state="running", phase="health")
    status = client.get("/api/admin/updates", headers=admin).json()
    assert status["running"] and status["status"]["phase"] == "health"
    _status(env, state="running", phase="wrong", at="9"*5000)
    status = client.get("/api/admin/updates", headers=admin).json()
    assert not status["running"] and not status["status"]["phase"]


def test_stale_auto_update_or_restore_does_not_consume_retry(client, db, admin, env, github):
    from app import core, updates
    _ready(env)
    client.post("/api/admin/updates/auto", headers=admin, json={"auto": True, "hour": dt.datetime.now().hour})
    updates.check(db)
    github["code"] = 500
    assert updates.check(db)["error"]
    updates.tick(db)
    assert not (env.data_dir / "update.request").exists()
    github["code"] = 200
    updates.check(db)
    with (env.data_dir / "update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        updates.tick(db)
        assert not core.get(db, "auto_update_tried")
        assert not (env.data_dir / "update.request").exists()
    updates.tick(db)
    assert json.loads((env.data_dir / "update.request").read_text())["to"] == "1.2.0"
    assert core.get(db, "auto_update_tried") == "1.2.0"


def test_only_owner_can_make_local_copy_without_delivery(client, admin, db):
    from app import core
    assert client.post("/api/admin/team", headers=admin, json={"tg_id": 7600002, "name": "Оля",
                                                             "sections": ["system"]}).is_success
    token = client.post("/api/admin/tg-login", headers={"X-Init-Data": init_data(7600002)}).json()["token"]
    path = "/api/admin/updates/backup"
    assert client.post(path).status_code == 401
    assert client.post(path, headers={"Authorization": "Bearer " + token}).status_code == 403
    Fake.reset()
    before = core.get(db, "backup_delivery_json")
    info = client.post(path, headers=admin).json()
    assert info["size"] > 0 and info == client.get("/api/admin/backups", headers=admin).json()["items"][0]
    assert not Fake.sent("sendDocument") and core.get(db, "backup_delivery_json") == before
    assert client.post("/api/admin/backups/" + info["name"] + "/verify", headers=admin).json()["format"] == 3


@pytest.mark.parametrize("bad", ["invalid", "partial"])
def test_bad_or_partially_written_tarball_keeps_installed_app(tmp_path, bad):
    source = tmp_path / "source"
    install = tmp_path / "shop"
    for root, version in ((install, "1.4.0"), (source, "1.5.0" if bad == "partial" else "???")):
        (root / "app").mkdir(parents=True)
        (root / "app/main.py").write_text(version)
        for name in ("VERSION", "docker-compose.yml", "install.sh"):
            (root / name).write_text(version)
    (install / "data").mkdir()
    (install / ".env").write_text("local")
    with tarfile.open(tmp_path / "source.tgz", "w:gz") as tar:
        tar.add(source, arcname="source")
    script = r"""
set -Eeuo pipefail
DIR="$1/shop"; LOG="$1/shop.log"; BRANCH=main; GITHUB_API=local; ARCHIVE="$1/source.tgz"
t(){ printf '%s' "$2"; }
get_env(){ :; }
upd_fail(){ echo "$1"; }
curl(){ command cp "$ARCHIVE" "${!#}"; }
cp(){ echo partial > "$DIR/app/main.py"; echo partial > "$DIR/VERSION"; return 1; }
"""
    for function in ("snapshot_code", "restore_code", "fetch_tarball"):
        script += _shell_function(function) + "\n"
    result = subprocess.run(["bash", "-c", script + 'snapshot_code\nfetch_tarball shop/repo', "test", str(tmp_path)],
                            text=True, capture_output=True)
    assert result.returncode == 1, result.stderr
    assert ("previous files restored" if bad == "partial" else "does not look like VPN Seller") in result.stdout
    assert (install / "app/main.py").read_text() == (install / "VERSION").read_text() == "1.4.0"
    assert (install / ".env").read_text() == "local"


def test_installer_writes_readable_progress_after_long_unicode_logs(tmp_path):
    (tmp_path / "log").write_text("😃" * 30000 + "\nСборка продолжается\n")
    script = """
set -Eeuo pipefail
DIR="$1"; LOG="$DIR/log"
FROM_VER=1.4.0; TO_VER=1.5.0
""" + _shell_function("json_str_esc") + "\n" + _shell_function("upd_status") + '\nupd_status running "" build'
    subprocess.run(["bash", "-c", script, "test", str(tmp_path)], check=True)
    status = json.loads((tmp_path / "data" / "update.status").read_text())
    assert status["phase"] == "build" and status["log"] == "Сборка продолжается"
    assert status["from"] == "1.4.0" and status["to"] == "1.5.0"
