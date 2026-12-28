"""Customer checkout concurrency. Use the local shop and synthetic balance only."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app import access, billing, core, referral
from app.models import Transaction
from conftest import tg
from test_money_safety import _plan, _user, server  # noqa: F401
from test_remnawave import rw  # noqa: F401


ORDER = "/api/app/order"


def wallet(client, db, uid, balance, lang="ru"):
    core.put(db, "ref_balance_pay", "1")
    headers = tg(uid, lang=lang)
    assert client.get("/api/app/me", headers=headers).is_success
    user = _user(db, uid)
    user.ref_balance = balance
    db.commit()
    plan = _plan(client)
    assert plan["price"] == 199
    return headers, {"method": "balance", "plan_id": plan["id"]}


@pytest.mark.parametrize("legacy", [False, True])
def test_two_concurrent_balance_purchases_charge_once(client, db, server, monkeypatch, legacy):
    uid = 84201
    headers, body = wallet(client, db, uid, 650.10)
    if not legacy:
        body["expected_balance"] = 650.10
    # Both requests have passed the initial check and committed their own
    # pending order before either is allowed to attempt the real debit.
    ready = Barrier(2, timeout=15)
    debit = referral.pay_with_balance

    def simultaneous(*args, **kwargs):
        ready.wait()
        return debit(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(referral, "pay_with_balance", simultaneous)
        if legacy:
            # Without a balance snapshot, the first paid order must stay
            # visible to the second request even when delivery is unavailable.
            patch.setattr(access, "_parallel", lambda fn, items, **kw: [access.PanelError("offline") for _ in items])
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(client.post, ORDER, headers=headers, json=body) for _ in range(2)]
            success, conflict = sorted((j.result() for j in jobs), key=lambda r: r.status_code)
    assert success.status_code == 200, success.text
    assert conflict.status_code == 409, conflict.text
    reason = "purchase_preparing" if legacy else "balance_changed"
    assert conflict.json()["detail"] == core.t("ru", reason)
    user = _user(db, uid)
    assert user.ref_balance == pytest.approx(451.10)
    rows = db.query(Transaction).filter_by(user_id=user.id).all()
    assert len(rows) == 2
    paid, = [tx for tx in rows if tx.id == success.json()["order_id"]]
    rejected, = [tx for tx in rows if tx.status == "cancelled"]
    assert not rejected.money_at and not rejected.gateway and not rejected.external_id
    assert paid.gateway == "balance" and paid.money_at
    if legacy:
        assert paid.status == "paid" and success.json()["pay"]["type"] == "paid"
        me = client.get("/api/app/me", headers=headers).json()
        assert me["subscription_preparing"] and me["preparing_order"]["id"] == paid.id
        for method in ("balance", "stars", "card"):
            response = client.post(ORDER, headers=headers, json={**body, "method": method})
            assert response.status_code == 409 and response.json() == conflict.json()
        assert db.query(Transaction).filter_by(user_id=user.id).count() == 2
        assert billing.retry_paid(db) == 1
        assert billing.retry_paid(db) == 0
    user = _user(db, uid)
    assert paid.status == "success" and user.ref_balance == pytest.approx(451.10)
    first_expiry = user.expires_at
    # A real renewal after delivery is allowed at the newly approved balance.
    renewal = client.post(ORDER, headers=headers, json={**body, "expected_balance": 451.10})
    assert renewal.status_code == 200 and renewal.json()["status"] == "success", renewal.text
    user = _user(db, uid)
    assert user.expires_at == first_expiry + 30 * 86400
    assert user.ref_balance == pytest.approx(252.10)


def test_balance_snapshot_is_optional_finite_and_does_not_override_funds(client, db, server):
    headers, body = wallet(client, db, 84202, 120.05, lang="en")
    for value in (-1, "NaN", "Infinity", "-Infinity"):
        response = client.post(ORDER, headers=headers, json={**body, "expected_balance": value})
        assert response.status_code == 422
    assert db.query(Transaction).count() == 0
    for expected in (120.04, 120.06, 650, 0):
        response = client.post(ORDER, headers=headers, json={**body, "expected_balance": expected})
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == core.t("en", "balance_changed")
    for expected in ({"expected_balance": 120.05}, {}):
        response = client.post(ORDER, headers=headers, json={**body, **expected})
        assert response.status_code == 400 and response.json()["detail"] == core.t("en", "balance_low")
    assert _user(db, 84202).ref_balance == pytest.approx(120.05)
    assert db.query(Transaction).filter_by(status="cancelled").count() == 6


def test_preparing_rules_match_profile_and_allow_other_products(client, db, server):
    headers, body = wallet(client, db, 84203, 500.10 + 1e-10, lang="en")
    other, _ = wallet(client, db, 84204, 500.10)
    core.put(db, "gifts_enabled", "1")
    user = _user(db, 84203)
    processing = Transaction(user_id=user.id, kind="purchase", status="processing", gateway="stars", amount=199)
    db.add_all([processing, Transaction(user_id=user.id, kind="purchase", status="paid", gateway="test", amount=199),
                Transaction(user_id=user.id, kind="purchase", status="paid", method="free", amount=0),
                Transaction(user_id=user.id, kind="devices", status="paid", gateway="stars", amount=199)])
    db.commit()
    assert not client.get("/api/app/me", headers=headers).json()["subscription_preparing"]
    processing.money_at = 1
    db.commit()
    assert client.get("/api/app/me", headers=headers).json()["preparing_order"]["id"] == processing.id
    assert not client.get("/api/app/me", headers=other).json()["subscription_preparing"]
    refusal = client.post(ORDER, headers=headers, json=body)
    assert refusal.status_code == 409 and refusal.json()["detail"] == core.t("en", "purchase_preparing")
    # A gift for someone else has its own purpose and must remain available.
    gift = client.post(ORDER, headers=headers, json={**body, "kind": "gift", "expected_balance": 500.10})
    assert gift.status_code == 200 and gift.json()["status"] == "success", gift.text
    assert _user(db, 84203).ref_balance == pytest.approx(301.10)
    processing.method, processing.money_at, processing.amount = "gift", 0, 0
    db.commit()
    assert client.get("/api/app/me", headers=headers).json()["gift_preparing"]
    assert client.post(ORDER, headers=headers, json=body).status_code == 409
