"""Operator workflows on an isolated shop and two local node agents."""
import base64

import pytest

from conftest import tg
from test_node import agents  # noqa: F401
from test_team_probe_blacklist import _member_token

B = "/api/admin/users/batches"
S = "/api/admin/servers"


def stage(client, admin, action, ids, **extra):
    response = client.post(B+"/preview", headers=admin, json=dict(customers=ids, action=action, **extra))
    assert response.status_code == 200, response.text
    return B+"/"+response.json()["token"]


def test_groups_on_two_native_nodes(client, admin, env, monkeypatch, agents, db):
    from app import access

    monkeypatch.setenv("PAYMENTS_TEST_MODE", "1")
    env.__init__()
    ids = []
    for name, agent in zip(("North", "East"), agents):
        r = client.post(S, headers=admin, json={"name":name, "kind":"node", "url":agent.line})
        assert r.is_success, r.text
        ids.append(r.json()["id"])
    uid = 7799988
    plan = client.get("/api/app/config").json()["plans"][0]
    order = client.post("/api/app/order", json={"plan_id":plan["id"]}, headers=tg(uid)).json()
    assert order["status"] == "success"
    email = f"{env.xui_email_prefix}{uid}"
    assert all(email in a.xray()["users"]["vless-tcp"] for a in agents)
    previous = client.get("/api/app/me", headers=tg(uid)).json()
    url = previous["sub_url"].replace("https://shop.example.com","")
    assert previous["location_ids"] is None
    def keys():
        return base64.b64decode(client.get(url, headers={"X-HWID":"sample"}).text).decode().splitlines()
    assert len(keys()) == 4
    group = client.post(S+"/groups", headers=admin, json={"name":"North only","ids":[ids[0]]}).json()
    op = stage(client,admin,"pool",[uid],code=group["code"])
    assert client.post(op+"/confirm",headers=admin).is_success
    assert client.get(op,headers=admin).json()["counts"]["ok"] == 1
    assert email in agents[0].xray()["users"]["vless-tcp"]
    assert email not in agents[1].xray()["users"]["vless-tcp"]
    assert len(keys()) == 2
    assert client.get("/api/app/me",headers=tg(uid)).json()["location_ids"] == [ids[0]]
    assert client.delete(S+"/groups/"+group["code"],headers=admin).status_code == 409
    assert client.delete(S+"/"+str(ids[0]),headers=admin).status_code == 409
    assert access.refresh_load(db) == 2
    access.collect_traffic(db)
    health = client.get(S+"/monitor",headers=admin).json()
    assert health["items"][0]["health"]["agent"] and "password" not in str(health)
    op = stage(client,admin,"pool",[uid])
    assert client.post(op+"/confirm",headers=admin).is_success
    assert len(keys()) == 4
    assert client.delete(S+"/groups/"+group["code"],headers=admin).is_success


def test_review_once_skip_if_renewed_and_resume(client, admin, db, monkeypatch):
    from app import access, operations
    from app.models import AdminBatch, User, now
    from app.vip import FOREVER

    stop = now()+7200
    db.add_all(User(tg_id=794000+i, expires_at=FOREVER if i==3 else stop) for i in range(4))
    db.commit()
    ids = [794000+i for i in range(4)]
    calls = []
    def push(db, user):
        calls.append(user.tg_id)
        return {"failed":int(user.tg_id==ids[2]),"ok":1}
    monkeypatch.setattr(access,"push",push)
    op = stage(client,admin,"extend",ids,value=7)
    users = db.query(User).order_by(User.tg_id).all()
    assert users[0].expires_at == stop and not calls
    users[1].expires_at += 5000
    db.commit()
    with monkeypatch.context() as ctx:
        ctx.setattr(operations,"drain",lambda:None)
        assert client.post(op+"/confirm",headers=admin).json()["counts"]["waiting"] == 2
    operations.resume(db)
    assert client.post(op+"/confirm",headers=admin).is_success
    assert calls == [ids[0],ids[2]]
    done = client.get(op,headers=admin).json()
    assert done["counts"] == dict(ready=0,waiting=0,ok=1,failed=1,skipped=2)
    db.expire_all()
    assert [u.expires_at for u in users] == [stop+7*86400,stop+5000,stop+7*86400,FOREVER]
    stale = stage(client,admin,"devices",ids,value=4)
    db.query(AdminBatch).filter_by(token=stale.split("/")[-1]).update({"created_at":now()-700})
    db.commit()
    assert client.post(stale+"/confirm",headers=admin).status_code == 409
    for bad in ({"customers":ids*2}, {"customers":ids,"value":-1}, {"customers":[2**95]},
                {"customers":[True]}, {"customers":ids, "value":True}, {"customers":ids,"mask":1}):
        assert client.post(B+"/preview",headers=admin,json=dict(action="quota",**bad)).is_client_error


def test_permission_boundaries(client, admin, db):
    from app.models import User
    db.add(User(tg_id=693001))
    db.commit()
    def staff(tgid, role):
        client.post("/api/admin/team",headers=admin,json={"tg_id":tgid,"sections":[role]})
        return {"Authorization":"Bearer "+_member_token(client,tgid).json()["token"]}
    ppl, sys = staff(7600443,"people"),staff(7600444,"system")
    assert client.get(S+"/monitor",headers=ppl).status_code == 403
    assert client.get(S+"/monitor/1/samples",headers=ppl).status_code == 403
    assert client.get("/api/admin/users/usage/rank",headers=sys).status_code == 403
    assert client.post(B+"/preview",headers=ppl,json={"customers":[693001],"action":"pool"}).status_code == 403
    op = stage(client,admin,"sync",[693001])
    assert client.post(op+"/confirm",headers=ppl).status_code == 404
    assert client.post(op+"/confirm",headers=sys).status_code == 403


def test_traffic_deltas_health_and_filters(client, admin, db, monkeypatch):
    from app import access, monitor
    from app.models import User, Server, now, GB, ServerSample
    stamp = now()
    t = [stamp-360]
    monkeypatch.setattr(access,"now",lambda:t[0])
    s = Server(name="East",url="https://east.test",kind="node")
    u = User(tg_id=688221,first_name="Lee",expires_at=stamp+3600,traffic_limit=100*GB)
    db.add_all([u,s])
    db.commit()
    meter = [80*GB]
    class Sample:
        def info(self, fresh):
            return {"online":17,"agent":"1.2","system":{"load":1.5,"cpus":4,"mem_total":4,
                    "mem_used":2,"net_rx":1000*t[0],"uptime":8700},"secret":"example"}
        def traffic_snapshot(self):
            return {access.email_for(u):meter[0]}, {access.email_for(u)}
    monkeypatch.setattr(access,"panel_for",lambda *args,**kwargs:Sample())
    for volume in (80*GB,82*GB,83*GB):
        meter[0] = volume
        access.refresh_load(db)
        access.collect_traffic(db)
        t[0] += 120
    info = client.get(S+"/monitor?days=7",headers=admin).json()
    assert info["usage"]["bytes"] == 3*GB
    assert info["items"][0]["health"]["rx_bps"] == 8000
    assert info["items"][0]["health"]["ram"] == 50
    rows = client.get(S+f"/monitor/{s.id}/samples",headers=admin).json()["items"]
    assert len(rows) == 3 and rows[0]["rx_bps"] is None
    assert rows[-1]["rx_bps"] == 8000 and rows[-1]["ram"] == 50
    assert not {"secret","tg_id","agent","xray"}.intersection(rows[-1])
    assert client.get(S+"/monitor/2353271/samples",headers=admin).status_code == 404
    assert "secret" not in db.query(ServerSample).first().metrics
    for activity in ["waiting","quota","recent"]:
        assert client.get("/api/admin/users?activity="+activity,headers=admin).json()["total"] == 1
    meter[0] = 20
    access.collect_traffic(db)
    assert monitor.usage(db,7,uid=u.id)["bytes"] == 3*GB+20
    assert client.get("/api/admin/users/688221/usage",headers=admin).json()["locations"][0]["bytes"] == 3*GB+20
    assert client.get("/api/admin/users/usage/rank",headers=admin).json()["items"][0]["tg_id"] == u.tg_id
    assert client.get(S+"/monitor?days=2",headers=admin).status_code == 400


def test_excluded_node_does_not_complete_a_sale(client, db, monkeypatch):
    from app import access
    from app.models import User, Server, AccessPool, PoolLocation, now
    a,b,p = Server(name="A",url="https://a.test"),Server(name="B",url="https://b.test"),AccessPool(name="One")
    db.add_all([a,b,p])
    db.flush()
    user = User(tg_id=736001, pool_code=p.code, expires_at=now()+600)
    db.add_all([user,PoolLocation(pool_id=p.id,server_id=a.id)])
    db.commit()
    class Panel:
        def ensure(self,spec):
            if spec.enable:
                raise access.PanelError("unavailable")
    monkeypatch.setattr(access,"panel_for",lambda *args,**kwargs:Panel())
    with pytest.raises(access.AccessError):
        access.push(db,user,required=True)


def test_manual_new_only_no_charge_or_message(client, admin, db, monkeypatch):
    from app import access, notify
    from app.models import User, Server, Transaction, GB
    db.add(Server(name="East",url="https://east.test"))
    db.commit()
    body = {"tg_id":700301,"name":"Anna","devices":3,"gb":7,"days":10}
    url = "/api/admin/users/manual/create"
    monkeypatch.setattr(access,"push",lambda *a,**kw:{"ok":1,"failed":0})
    monkeypatch.setattr(notify,"send",lambda *a,**kw:pytest.fail("unexpected message"))
    client.post("/api/admin/team",headers=admin,json={"tg_id":7400512,"sections":["people"]})
    staff = {"Authorization":"Bearer "+_member_token(client,7400512).json()["token"]}
    assert client.post(url,headers=staff,json=body).status_code == 403
    assert client.post(url,headers=admin,json={**body,"tg_id":0}).is_client_error
    assert client.post(url,headers=admin,json=body).json()["synced"]
    assert client.post(url,headers=admin,json={**body,"gb":0}).status_code == 409
    u=db.query(User).filter_by(tg_id=body["tg_id"]).one()
    assert u.device_limit == 3 and u.traffic_limit == 7*GB and not db.query(Transaction).count()

def test_monitor_resets_gaps_and_missing_online(db):
    from app import monitor
    from app.models import Server, ServerSample, now

    s = Server(name="Test",url="https://test.invalid",kind="node")
    db.add(s)
    db.flush()
    timestamp = now()
    for seconds,up,rx in [(90000,500,100), (840,84000,100), (720,400,101),
                          (600,520,90), (120,990,105), (0,1110,225)]:
        data = monitor.safe_metrics({"system":{"uptime":up,"net_rx":rx}})
        db.add(ServerSample(at=timestamp-seconds,server_id=s.id,metrics=data))
    db.commit()
    rows = monitor.samples(db,s.id)["items"]
    assert [r["rx_bps"] for r in rows] == [None,None,None,None,8]
    assert all(r["online"] is None for r in rows)
