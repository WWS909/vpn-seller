"""
The mobile white list (app/whitelist.py): the copy, the checks, the admin
endpoint, the daily refresh.
"""

import os
import time

import pytest

CIDR = "# networks\n2.63.0.0/17\n95.167.0.0/16\n95.167.10.0/24\n188.72.103.0/24\n2a00:1::/32\nnot-a-net\n"
IPS = "2.78.58.1\n"
DOMAINS = "ya.ru\nmax.ru\nm.vk.com\nsun1-1.userapi.com\n"


@pytest.fixture()
def wl(client, monkeypatch):
    from app import whitelist
    from app.config import settings as env
    folder = whitelist._dir()
    folder.mkdir(parents=True, exist_ok=True)
    for k, text in (("cidr", CIDR), ("ip", IPS), ("domains", DOMAINS)):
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
    assert whitelist.check_ip("2.78.58.1")["listed"] is True              # a single address
    assert whitelist.check_ip("31.58.79.216")["listed"] is False
    assert whitelist.check_ip("2a00:1::5")["listed"] is None               # IPv6: no answer
    assert whitelist.check_ip("nonsense")["listed"] is None

    assert whitelist.check_domain("YA.ru.")["listed"] is True
    vk = whitelist.check_domain("vk.com")
    assert vk["listed"] is False and vk["near"] == ["m.vk.com"]
    assert whitelist.check_domain("abc.cdn.twcstorage.ru") == {"domain": "abc.cdn.twcstorage.ru", "listed": False, "near": []}
    assert whitelist.sni_hints() == ["ya.ru", "max.ru"]
    i = whitelist.info()
    assert i["ok"] and i["nets"] == 4 and i["ips"] == 1 and i["domains"] == 4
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

    new = {"cidrwhitelist.txt": "10.0.0.0/8\n", "ipwhitelist.txt": "", "whitelist.txt": "gosuslugi.ru\n"}
    monkeypatch.setattr(whitelist, "_download", lambda name: new[name])
    assert whitelist.refresh(force=True) is True
    assert whitelist.check_ip("10.1.2.3")["listed"] and not whitelist.check_ip("95.167.10.7")["listed"]
    assert whitelist.check_domain("gosuslugi.ru")["listed"]


def test_no_copy_no_answer(client, monkeypatch):
    from app import whitelist
    for n in whitelist.FILES.values():
        (whitelist._dir() / n).unlink(missing_ok=True)
    whitelist._mem.update(loaded=0.0, tried=time.time())     # as if a download was just tried
    assert whitelist.info()["ok"] is False
    assert whitelist.check_ip("95.167.10.7")["listed"] is None
    assert whitelist.check_domain("ya.ru")["listed"] is None
    whitelist._mem.update(tried=0.0)
