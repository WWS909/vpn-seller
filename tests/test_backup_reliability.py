"""Backup integrity and fail-closed updates; no live shop or network required."""
import json
import stat
import subprocess
import zipfile
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from conftest import tg


def test_backup_snapshots_match_even_when_customer_changes_after_copy(client, db, tmp_path, monkeypatch):
    from app import backup, db as dbmod
    from app.models import User
    import sqlite3

    if db.get_bind().dialect.name != 'sqlite':
        pytest.skip('SQLite raw snapshot check')
    client.get('/api/app/me', headers=tg(9121))
    original = backup._sqlite_copy

    def copy_then_write(src, dest):
        original(src, dest)
        with Session(dbmod.engine) as writer:
            writer.add(User(tg_id=9122, first_name='Later customer'))
            writer.commit()

    monkeypatch.setattr(backup, '_sqlite_copy', copy_then_write)
    archive = backup.make(db)
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        raw = tmp_path / 'check.db'
        raw.write_bytes(z.read('vpn.db'))
        ids = {row['tg_id'] for row in json.loads(z.read('db.json'))['tables']['users']}
    with sqlite3.connect(raw) as sqlite:
        raw_ids = {row[0] for row in sqlite.execute('SELECT tg_id FROM users')}
    assert ids == raw_ids and 9121 in ids and 9122 not in ids
    assert backup.verify_archive(archive)['users'] == len(ids)


def test_backup_failure_keeps_previous_archive_and_never_lists_partial(client, admin, db, monkeypatch):
    from app import backup, core
    first = backup.make(db)
    last = core.get_int(db, 'backup_last')
    original = zipfile.ZipFile.writestr

    def fail_mid_archive(z, name, *args, **kwargs):
        if name == 'db.json':
            raise OSError('simulated disk write failure')
        return original(z, name, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, 'writestr', fail_mid_archive)
    with pytest.raises(OSError):
        backup.make(db)
    assert first.is_file()
    assert [row['name'] for row in backup.listing()] == [first.name]
    assert core.get_int(db, 'backup_last') == last
    assert not list(backup.backup_dir().glob('.backup-*'))
    verified = client.post(f'/api/admin/backups/{first.name}/verify', headers=admin)
    assert verified.is_success and verified.json()['users'] >= 0
    assert client.post(f'/api/admin/backups/{first.name}/verify').status_code == 401


def test_distinct_backups_and_invalid_restore_preflight(client, admin, db, monkeypatch):
    from app import backup, db as dbmod
    from app.models import User
    client.get('/api/app/me', headers=tg(9123))
    one = backup.make(db)
    two = backup.make(db)
    assert one != two and one.exists() and two.exists()
    bad = backup.backup_dir() / 'backup-incomplete.zip'
    with zipfile.ZipFile(bad, 'w') as z:
        z.writestr('meta.json', '{}')
        z.writestr('db.json', json.dumps({'tables': {'users': []}}))
    assert client.post(f'/api/admin/backups/{bad.name}/verify', headers=admin).status_code == 400
    # No engine setup (or deletes) may happen for an incomplete archive.
    monkeypatch.setattr(dbmod, 'init_engine', lambda *a, **k: pytest.fail('restore touched DB before validation'))
    with pytest.raises(ValueError, match='Incomplete backup'):
        backup.restore(str(bad), force=True)
    assert db.query(User).filter(User.tg_id == 9123).one()


def _shell_function(name):
    text = (Path(__file__).resolve().parents[1] / 'install.sh').read_text()
    start = text.index(name + '() {')
    end = text.index('\n}', start) + 2
    return text[start:end]


@pytest.mark.parametrize('failed', ['backup', 'code'])
def test_update_guard_stops_before_download_or_restart(tmp_path, failed):
    data = tmp_path / 'data'; data.mkdir()
    (data / 'update.request').write_text('{"to":"1.5.0"}')
    script = r'''
set -Eeuo pipefail
DIR="$1"; FAILED="$2"; FROM_PANEL=1; LOG="$DIR/log"
t(){ printf '%s' "$2"; }
need_root(){ :; }; installed(){ :; }; load_env(){ :; }; step(){ :; }; info(){ :; }
code_version(){ echo 1.4.0; }
upd_status(){ printf '%s\n' "$*" >> "$DIR/events"; }
die(){ echo "$*"; exit 1; }
spin(){ echo "SPIN:$1" >> "$DIR/events"; [[ "$FAILED" != backup ]]; }
snapshot_code(){ echo SNAPSHOT >> "$DIR/events"; [[ "$FAILED" != code ]]; }
repo_slug(){ echo example/shop; }
fetch_code(){ echo FETCH >> "$DIR/events"; }
compose(){ echo COMPOSE >> "$DIR/events"; }
'''+_shell_function('cmd_update')+'\ncmd_update\n'
    result = subprocess.run(['bash','-c',script,'test',str(tmp_path),failed], capture_output=True, text=True)
    assert result.returncode == 1, result.stdout + result.stderr
    events = (tmp_path/'events').read_text()
    assert 'running' in events and 'failed' in events and 'update stopped' in events
    assert 'FETCH' not in events and 'COMPOSE' not in events and 'Rebuilding' not in events
    assert ('SNAPSHOT' in events) == (failed == 'code')
    assert not (data/'update.request').exists()


def test_previous_code_snapshot_corruption_preserves_old_copy(tmp_path):
    data = tmp_path / 'data'; data.mkdir()
    prev = data / 'update-prev.tgz'; prev.write_bytes(b'previous archive')
    script = r'''
set -Eeuo pipefail
DIR="$1"; LOG="$DIR/log"
tar(){ if [[ "$1" == '-czf' ]]; then printf broken > "$2"; else command tar "$@"; fi; }
'''+_shell_function('snapshot_code')+'\nsnapshot_code\n'
    r = subprocess.run(['bash','-c',script,'test',str(tmp_path)], capture_output=True, text=True)
    assert r.returncode != 0
    assert prev.read_bytes() == b'previous archive'
    assert not list(data.glob('.update-prev.*'))


def test_failed_telegram_delivery_does_not_claim_off_server_copy(client, admin, db, monkeypatch):
    from app import backup, core
    import httpx
    archive = backup.make(db)
    monkeypatch.setattr(backup.httpx, 'post', lambda *a, **k: httpx.Response(200, json={'ok': False}))
    assert backup.send(db, archive) == 0
    status = core.get_json(db, 'backup_delivery_json', {})
    assert status['name'] == archive.name and status['sent'] == 0 and status['targets'] == 1
    assert client.get('/api/admin/backups', headers=admin).json()['delivery'] == status
    assert archive.is_file()
    # A separate owner-only /backup operation must not overwrite the all-admin delivery history.
    assert backup.send(db, archive, [999]) == 0
    assert core.get_json(db, 'backup_delivery_json', {}) == status


def test_concurrent_update_does_not_consume_request(tmp_path):
    import fcntl
    data=tmp_path/'data'; data.mkdir()
    request=data/'update.request'; request.write_text('{"to":"1.5.0"}')
    script = r'''
set -Eeuo pipefail
DIR="$1"
t(){ printf '%s' "$2"; }
need_root(){ :; }; installed(){ :; }
die(){ echo "$*"; exit 1; }
'''+_shell_function('cmd_update')+'\ncmd_update\n'
    with (data/'update.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = subprocess.run(['bash','-c',script,'test',str(tmp_path)], capture_output=True, text=True)
    assert r.returncode==1 and 'another update is already running' in r.stdout
    assert request.exists()


@pytest.mark.parametrize('actual,expected,rc', [('1.4.0','1.5.0',1),('1.5.0','1.5.0',0),('1.4.0','',0)])
def test_healthy_update_checks_running_version(tmp_path, actual, expected, rc):
    shim=tmp_path/'health.py'
    shim.write_text('''import io,json,sys,urllib.request
code,expected,actual=sys.argv[1:]
response=io.BytesIO(json.dumps({"ok":True,"version":actual}).encode())
response.status=200
urllib.request.urlopen=lambda *a,**k:response
sys.argv=["-c",expected]
exec(code)
''')
    script=r'''
set -Eeuo pipefail
SHIM="$1"; ACTUAL="$2"; EXPECTED="$3"
compose(){ python3 "$SHIM" "$6" "$7" "$ACTUAL"; }
'''+_shell_function('app_healthy')+'\napp_healthy "$EXPECTED"\n'
    r=subprocess.run(['bash','-c',script,'test',str(shim),actual,expected], capture_output=True)
    assert r.returncode==rc


def test_backup_restores_paid_pending_and_parked_orders_as_they_were(client, db, tmp_path, monkeypatch):
    from app import backup, db as dbmod
    from app.config import settings
    from app.models import Plan, Transaction, User, now
    client.get('/api/app/me', headers=tg(9124))
    user=db.query(User).filter_by(tg_id=9124).one()
    plan=db.query(Plan).filter(Plan.is_trial.is_(False)).first()
    user.plan_id=plan.id; user.expires_at=now()+86400; user.ref_balance=42
    expected_customer=(user.expires_at,user.ref_balance,user.plan_id)
    stamps=now()-60
    txs=[Transaction(user_id=user.id, plan_id=plan.id, method='card', gateway='platega',
                     currency='RUB', amount=amount, external_id='mock-'+status, status=status,
                     money_at=stamps if status!='pending' else 0,
                     paid_at=stamps if status=='success' else 0, tries=3 if status=='paid' else 0,
                     next_try_at=now()+300 if status=='paid' else 0)
         for status,amount in [('success',100),('pending',200),('paid',300)]]
    db.add_all(txs);db.commit()
    expected={t.external_id:(t.status,t.amount,t.money_at,t.paid_at,t.tries,t.next_try_at) for t in txs}
    archive=backup.make(db)
    other=tmp_path/'roundtrip';other.mkdir()
    monkeypatch.setattr(settings,'database_url',f'sqlite:///{other}/fresh.db')
    monkeypatch.setattr(settings,'data_dir',other)
    try:
        backup.restore(str(archive))
        with dbmod.SessionLocal() as fresh:
            restored=fresh.query(User).filter_by(tg_id=9124).one()
            assert (restored.expires_at,restored.ref_balance,restored.plan_id)==expected_customer
            actual={t.external_id:(t.status,t.amount,t.money_at,t.paid_at,t.tries,t.next_try_at)
                    for t in fresh.query(Transaction).filter_by(user_id=restored.id)}
            assert actual==expected
    finally:
        monkeypatch.undo();dbmod.init_engine()


@pytest.mark.parametrize('failed', ['verify','restore'])
def test_restore_validates_before_stop_and_restarts_on_failure(tmp_path, failed):
    data=tmp_path/'data';data.mkdir()
    supplied=tmp_path/'source.zip';supplied.write_bytes(b'fixture')
    script=r'''
set -Eeuo pipefail
DIR="$1"; INPUT="$2"; FAILED="$3"
t(){ printf '%s' "$2"; }
need_root(){ :; }; confirm(){ :; }; db_kind(){ echo sqlite; }; wait_app(){ :; }
ok(){ echo "OK:$*"; }; die(){ echo "$*"; exit 1; }
compose(){
 echo "$*" >> "$DIR/events"
 case " $* " in *" verify "*) [[ "$FAILED" != verify ]];;
   *" restore "*) [[ "$FAILED" != restore ]];; *) return 0;; esac
}
'''+_shell_function('cmd_restore')+'\ncmd_restore "$INPUT"\n'
    r=subprocess.run(['bash','-c',script,'test',str(tmp_path),str(supplied),failed], capture_output=True,text=True)
    assert r.returncode==1 and 'OK:' not in r.stdout
    events=(tmp_path/'events').read_text()
    assert ' verify ' in events and supplied.read_bytes()==b'fixture'
    if failed=='verify':
        assert 'stop app' not in events and ' restore ' not in events
    else:
        assert events.index(' verify ')<events.index('stop app')<events.index(' restore ')<events.index('start app')
    assert not list(data.glob('.restore.*'))


@pytest.mark.parametrize('healthy,mode', [('yes','exec -T -u app app'),('no','run --rm app')])
def test_backup_also_works_when_shop_is_stopped(healthy,mode):
    script=r'''
set -Eeuo pipefail
HEALTHY="$1"
app_healthy(){ [[ "$HEALTHY" == yes ]]; }
compose(){ echo "$*"; }
'''+_shell_function('update_database_backup')+'\nupdate_database_backup\n'
    r=subprocess.run(['bash','-c',script,'test',healthy], capture_output=True,text=True)
    assert r.returncode==0 and r.stdout.strip()==mode+' python -m app.backup make'


def test_local_update_backup_does_not_suppress_daily_telegram_archive(client, admin, db):
    from datetime import datetime
    from app import backup, core
    from conftest import Fake
    core.put_many(db, {'backup_enabled':'1','backup_hour':str(datetime.now().hour)})
    local = backup.make(db)
    assert core.get_int(db,'backup_last') > 0
    Fake.calls.clear()
    assert backup.run_daily(db) is True
    assert len(Fake.sent('sendDocument')) == 1
    delivery=core.get_json(db,'backup_delivery_json',{})
    assert delivery['name']!=local.name and delivery['sent']==delivery['targets']==1
    assert backup.run_daily(db) is False
    assert len(Fake.sent('sendDocument'))==1


def test_daily_telegram_failure_remains_visible_without_duplicate_attempts(client, db, monkeypatch):
    from datetime import datetime
    from app import backup, core
    import httpx
    attempts=[]
    core.put_many(db, {'backup_enabled':'1','backup_hour':str(datetime.now().hour)})
    def reject(*a,**k):
        attempts.append(1)
        return httpx.Response(200,json={'ok':False})
    monkeypatch.setattr(backup.httpx,'post',reject)
    assert backup.run_daily(db) is True
    assert len(attempts)==1
    assert core.get_json(db,'backup_delivery_json',{})['sent']==0
    assert backup.run_daily(db) is False
    assert len(attempts)==1


def test_overview_warns_about_failed_backup_delivery_but_not_when_disabled(client, admin, db):
    from app import core
    core.put_many(db, {'backup_enabled':'1','backup_delivery_json':json.dumps({'sent':0,'targets':1,'at':123})})
    assert 'backup_delivery' in {p['code'] for p in client.get('/api/admin/overview',headers=admin).json()['problems']}
    core.put(db,'backup_delivery_json',json.dumps({'sent':1,'targets':1,'at':123}))
    assert 'backup_delivery' not in {p['code'] for p in client.get('/api/admin/overview',headers=admin).json()['problems']}
    core.put_many(db,{'backup_enabled':'0','backup_delivery_json':json.dumps({'sent':0,'targets':1,'at':123})})
    assert 'backup_delivery' not in {p['code'] for p in client.get('/api/admin/overview',headers=admin).json()['problems']}


def test_interrupted_daily_send_is_marked_unconfirmed_without_retry(client, db, monkeypatch):
    from datetime import datetime
    from app import backup, core
    core.put_many(db, {'backup_enabled':'1','backup_hour':str(datetime.now().hour)})
    def interrupted(*a,**k): raise RuntimeError('simulated process interruption')
    monkeypatch.setattr(backup.httpx,'post',interrupted)
    with pytest.raises(RuntimeError,match='simulated process interruption'):
        backup.run_daily(db)
    details=core.get_json(db,'backup_delivery_json',{})
    assert details['state']=='pending' and details['targets']==1
    assert backup.run_daily(db) is False


@pytest.mark.parametrize('corrupted', [False, True])
def test_code_rollback_keeps_new_database_and_environment_untouched(tmp_path, corrupted):
    data=tmp_path/'data';data.mkdir();app=tmp_path/'app';app.mkdir()
    (tmp_path/'VERSION').write_text('1.4.0');(app/'fixture.txt').write_text('old code')
    (tmp_path/'.env').write_text('old fixture');(data/'customer-data.txt').write_text('before')
    script=r'''
set -Eeuo pipefail
DIR="$1"; LOG="$DIR/log"; CORRUPTED="$2"
'''+_shell_function('snapshot_code')+'\n'+_shell_function('restore_code')+r'''
snapshot_code
printf 1.5.0 > "$DIR/VERSION"
printf 'new code' > "$DIR/app/fixture.txt"
printf 'new fixture' > "$DIR/.env"
printf 'payment after snapshot' > "$DIR/data/customer-data.txt"
if [[ "$CORRUPTED" == yes ]]; then printf broken > "$PREV_TGZ"; fi
restore_code
'''
    r=subprocess.run(['bash','-c',script,'test',str(tmp_path),'yes' if corrupted else 'no'],capture_output=True,text=True)
    assert (r.returncode!=0)==corrupted
    assert (tmp_path/'VERSION').read_text()==('1.5.0' if corrupted else '1.4.0')
    assert (app/'fixture.txt').read_text()==('new code' if corrupted else 'old code')
    assert (tmp_path/'.env').read_text()=='new fixture'
    assert (data/'customer-data.txt').read_text()=='payment after snapshot'


def test_missing_bot_token_keeps_backup_local(client, admin, db, monkeypatch):
    from app import backup, core
    from app.config import settings
    archive=backup.make(db)
    monkeypatch.setattr(settings,'bot_token','')
    monkeypatch.setattr(backup.httpx,'post',lambda *a,**k: pytest.fail('attempted archive upload without a configured bot'))
    assert backup.send(db,archive)==0 and archive.is_file()
    status=core.get_json(db,'backup_delivery_json',{})
    assert status['sent']==0 and status['targets']==1 and status['state']=='finished'
    result=client.post('/api/admin/backups',headers=admin)
    assert result.is_success and result.json()['sent']==0
    assert core.get_json(db,'backup_delivery_json',{})['name']==result.json()['name']


def test_review_photos_over_delivery_limit_leave_valid_local_archive(client, admin, db, monkeypatch):
    import base64
    import io
    import random
    from PIL import Image
    from app import backup, core, reviews
    from app.models import Review, User
    from conftest import Fake

    core.put(db, "backup_enabled", "1")
    baseline = backup.make(db)
    # Scale only the Telegram sender threshold, not archive generation or
    # verification. Use distinct bounded JPEG photos to grow the real ZIP.
    cap = baseline.stat().st_size + 4096
    monkeypatch.setattr(backup, "TELEGRAM_LIMIT", cap)
    rng = random.Random(2026)
    for n in range(4):
        user = User(tg_id=52600 + n)
        db.add(user)
        db.flush()
        image = Image.frombytes("RGB", (320, 320), rng.randbytes(320 * 320 * 3))
        encoded = io.BytesIO()
        image.save(encoded, format="JPEG")
        photo = reviews.normalize_photo(base64.b64encode(encoded.getvalue()).decode("ascii"))
        db.add(Review(user_id=user.id, text="Review", stars=5, photo=photo))
    db.commit()
    archive = backup.make(db)
    assert archive.stat().st_size > cap
    Fake.calls.clear()
    assert backup.send(db, archive) == 0
    assert not Fake.sent("sendDocument")
    assert Fake.sent("sendMessage") and archive.name in Fake.sent("sendMessage")[-1]["text"]
    status = core.get_json(db, "backup_delivery_json", {})
    assert status["name"] == archive.name and status["sent"] == 0 and status["targets"] == 1
    assert "backup_delivery" in {p["code"] for p in client.get("/api/admin/overview", headers=admin).json()["problems"]}
    assert client.post(f"/api/admin/backups/{archive.name}/verify", headers=admin).is_success
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        assert len(json.loads(z.read("db.json"))["tables"]["reviews"]) == 4


@pytest.mark.parametrize("missing", ["table", "row", "asset"])
def test_new_backup_manifest_detects_incomplete_exports(client, db, tmp_path, monkeypatch, missing):
    from app import backup
    from app.config import settings
    from app.models import Review, User
    user = User(tg_id=9126, first_name="Fixture")
    db.add(user)
    db.flush()
    db.add(Review(user_id=user.id, text="Keep this review"))
    db.commit()
    brand = settings.data_dir / "brand"
    brand.mkdir(exist_ok=True)
    (brand / "test-logo.txt").write_text("test asset")
    archive = backup.make(db)
    assert backup.verify_archive(archive)["format"] == 3
    incomplete = tmp_path / "incomplete.zip"
    with zipfile.ZipFile(archive) as src, zipfile.ZipFile(incomplete, "w") as dst:
        for name in src.namelist():
            raw = src.read(name)
            if missing == "asset" and name == "brand/test-logo.txt":
                continue
            if name == "db.json" and missing in ("table", "row"):
                data = json.loads(raw)
                if missing == "table":
                    del data["tables"]["reviews"]
                else:
                    data["tables"]["reviews"] = []
                raw = json.dumps(data)
            dst.writestr(name, raw)
    with zipfile.ZipFile(incomplete) as z:
        assert z.testzip() is None
    with pytest.raises(ValueError, match="manifest"):
        backup.verify_archive(incomplete)
    with pytest.raises(ValueError, match="manifest"):
        backup.restore(str(incomplete), force=True)
    assert db.query(Review).one().text == "Keep this review"
