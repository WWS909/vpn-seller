"""
The mobile white list (app/whitelist.py): the copy, the checks, the admin
endpoint, the daily refresh.
"""

import json
import os
import time

import pytest

CIDR = "# networks\n2.63.0.0/17\n95.167.0.0/16\n95.167.10.0/24\n188.72.103.0/24\n2.78.58.0/24\n2a00:1::/32\nnot-a-net\n"
DOMAINS = "ya.ru\nmax.ru\nozon.ru\nm.vk.com\nuserapi.com\n"
STATUS = json.dumps({"generated_at": "2026-11-21T01:38:17Z", "sources": [
    {"name": "hxehex-cidr", "kind": "ip", "count": 30228, "updated_at": "2026-05-09T10:41:42Z"},
    {"name": "d010b", "kind": "ip", "count": 876, "updated_at": "2026-11-20T13:22:35Z"},
    {"name": "kirilllavrov", "kind": "sni", "count": 0, "updated_at": None}]})


@pytest.fixture()
def wl(client, monkeypatch):
    from app import whitelist
    from app.config import settings as env
    folder = whitelist._dir()
    folder.mkdir(parents=True, exist_ok=True)
    for k, text in (("cidr", CIDR), ("domains", DOMAINS), ("status", STATUS)):
        (folder / whitelist.FILES[k]).write_text(text)
    whitelist._mem.update(loaded=0.0, tried=0.0)
    calls = []
    monkeypatch.setattr(whitelist, "_download", lambda name: calls.append(name) or "")
    yield whitelist, calls
    for n in whitelist.FILES.values():
        (folder / n).unlink(missing_ok=True)
    whitelist._mem.update(loaded=0.0, tried=0.0)
    assert str(folder).startswith(str(env.data_dir))


def test_addresses_and_names(wl):
    whitelist, calls = wl
    assert whitelist.check_ip("95.167.10.7") == {"ip": "95.167.10.7", "listed": True, "net": "95.167.10.0/24"}
    assert whitelist.check_ip("95.167.200.1")["net"] == "95.167.0.0/16"
    assert whitelist.check_ip("2.78.58.1")["net"] == "2.78.58.0/24"
    assert whitelist.check_ip("31.58.79.216")["listed"] is False
    assert whitelist.check_ip("2a00:1::5")["listed"] is None               # IPv6: no answer
    assert whitelist.check_ip("nonsense")["listed"] is None

    assert whitelist.check_domain("YA.ru.")["listed"] is True
    assert whitelist.check_domain("sun1-1.userapi.com")["match"] == "userapi.com"   # a name and its subdomains
    vk = whitelist.check_domain("vk.com")
    assert vk["listed"] is False and vk["near"] == ["m.vk.com"]
    assert whitelist.check_domain("abc.cdn.twcstorage.ru") == {"domain": "abc.cdn.twcstorage.ru", "listed": False,
                                                               "match": "", "near": []}
    assert whitelist.check_domain("ru")["listed"] is False                   # a bare zone is never a match
    assert whitelist.sni_hints() == ["ya.ru", "max.ru", "ozon.ru", "www.ozon.ru"]
    i = whitelist.info()
    assert i["ok"] and i["nets"] == 5 and i["domains"] == 5
    assert i["date"] == 1795225097 and i["oldest"] == 1778323302 and i["newest"] == 1795180955
    assert [x["name"] for x in i["sources"]] == ["hxehex-cidr", "d010b", "kirilllavrov"]
    assert calls == []                      # a fresh copy is not downloaded again


def test_admin_endpoint(client, admin, wl):
    r = client.get("/api/admin/whitelist", params={"ip": "188.72.103.9", "domain": "vk.com"}, headers=admin)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ip"]["listed"] and d["ip"]["net"] == "188.72.103.0/24"
    assert d["domain"]["listed"] is False and d["domain"]["near"] == ["m.vk.com"]
    assert d["list"]["ok"] and "ya.ru" in d["hints"]
    assert client.get("/api/admin/whitelist").status_code == 401


def test_refresh_keeps_the_old_copy_on_a_bad_download(wl, monkeypatch):
    whitelist, calls = wl
    folder = whitelist._dir()
    old = time.time() - 2 * whitelist.FRESH
    for n in whitelist.FILES.values():
        os.utime(folder / n, (old, old))
    assert whitelist.refresh() is False                      # the download came empty
    assert calls and (folder / whitelist.FILES["cidr"]).read_text() == CIDR
    calls.clear()
    assert whitelist.refresh() is False and calls == []      # no new try right away

    new = {"ru-mobile-whitelist-ip.txt": "10.0.0.0/8\n", "ru-mobile-whitelist-sni.txt": "gosuslugi.ru\n",
           "status.json": "not json"}
    monkeypatch.setattr(whitelist, "_download", lambda name: new[name])
    assert whitelist.refresh(force=True) is True
    assert whitelist.check_ip("10.1.2.3")["listed"] and not whitelist.check_ip("95.167.10.7")["listed"]
    assert whitelist.check_domain("www.gosuslugi.ru")["listed"]
    assert whitelist.info()["oldest"] == 0                     # a broken status.json: no dates, lists still work


def test_no_copy_no_answer(client, monkeypatch):
    from app import whitelist
    for n in whitelist.FILES.values():
        (whitelist._dir() / n).unlink(missing_ok=True)
    whitelist._mem.update(loaded=0.0, tried=time.time())     # as if a download was just tried
    assert whitelist.info()["ok"] is False
    assert whitelist.check_ip("95.167.10.7")["listed"] is None
    assert whitelist.check_domain("ya.ru")["listed"] is None
    whitelist._mem.update(tried=0.0)


def test_admins_hear_when_a_bridge_leaves_the_list(client, db, wl, monkeypatch):
    from app import core, jobs, notify
    from app.models import Server
    said = []
    monkeypatch.setattr(notify, "admins", said.append)
    s = Server(name="Мост", country="RU", kind="node", url="https://188.72.103.9:8443/#" + "a" * 64,
               api_token="t")
    db.add(s)
    db.add(Server(name="Panel", kind="3xui", url="https://95.167.10.7:2053/"))      # not a node: not watched
    db.commit()
    jobs.job_whitelist(db)
    assert said == [] and core.get_json(db, "whitelist_seen", {}) == {str(s.id): True}

    whitelist, _ = wl
    (whitelist._dir() / whitelist.FILES["cidr"]).write_text("10.0.0.0/8\n")     # the bridge's network left
    whitelist._mem.update(loaded=0.0)
    jobs.job_whitelist(db)
    assert len(said) == 1 and "188.72.103.9" in said[0] and "больше нет" in said[0]
    jobs.job_whitelist(db)
    assert len(said) == 1                                    # told once, not every day

    (whitelist._dir() / whitelist.FILES["cidr"]).write_text(CIDR)
    whitelist._mem.update(loaded=0.0)
    jobs.job_whitelist(db)
    assert len(said) == 2 and "появился" in said[1]
