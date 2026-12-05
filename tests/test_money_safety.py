"""
Money: cases a review found going wrong, each fixed and kept here.

A one-time code or a personal discount used on several orders, an old
invoice paid after the person had renewed, a plan edited after the order,
"+1 device" on an unlimited plan, the same invoice paid twice, two
payments of one person closing at once.
"""

import threading
import time

import pytest

from conftest import Fake, tg
from test_remnawave import rw  # noqa: F401


def _bot(client, update):
    from app import notify
    return client.post("/api/bot/webhook", json=update,
                       headers={"X-Telegram-Bot-Api-Secret-Token": notify.webhook_secret()})


@pytest.fixture()
def server(client, admin, rw):  # noqa: F811
    r = client.post("/api/admin/servers", headers=admin, json={
        "name": "Finland", "country": "FI", "kind": "remnawave", "url": rw["url"],
        "api_token": rw["token"], "inbound_ids": rw["squads"]})
    assert r.status_code == 200, r.text
    return r.json()


def _plan(client):
    return [p for p in client.get("/api/app/config").json()["plans"] if not p["is_trial"]][0]


def _order(client, uid, **body):
    r = client.post("/api/app/order", headers=tg(uid), json=body)
    assert r.status_code == 200, r.text
    return r.json()


_upd = [700000]


def _pay(client, db, tx_id, uid, charge=""):
    """Telegram's "the stars are taken" for this order."""
    from app.models import Transaction
    db.expire_all()
    tx = db.get(Transaction, tx_id)
    _upd[0] += 1
    upd = {"update_id": _upd[0], "message": {
        "chat": {"id": uid, "type": "private"}, "from": {"id": uid},
        "successful_payment": {"currency": "XTR", "total_amount": tx.stars, "invoice_payload": f"tx:{tx.id}",
                               "telegram_payment_charge_id": charge or f"ch-{_upd[0]}"}}}
    assert _bot(client, upd).status_code == 200
    db.expire_all()
    return db.get(Transaction, tx_id)


def _pre(client, db, tx_id):
    """Telegram's "may I take the stars?" — returns our answer."""
    from app.models import Transaction
    db.expire_all()
    tx = db.get(Transaction, tx_id)
    _upd[0] += 1
    Fake.calls.clear()
    upd = {"update_id": _upd[0], "pre_checkout_query": {
        "id": f"pq{_upd[0]}", "from": {"id": tx.user.tg_id, "language_code": "ru"}, "currency": "XTR",
        "total_amount": tx.stars, "invoice_payload": f"tx:{tx_id}"}}
    assert _bot(client, upd).status_code == 200
    return Fake.sent("answerPreCheckoutQuery")[-1]


def _user(db, tg_id):
    from app.models import User
    db.expire_all()
    return db.query(User).filter(User.tg_id == tg_id).one()


def _days_left(user) -> float:
    return round((user.expires_at - time.time()) / 86400, 1)


# ---------------------------------------------------------------- promo codes
def test_one_time_promo_goes_with_one_order_only(client, admin, db, server):
    from app.models import Log, Promo, PromoUse
    db.add(Promo(code="HALF", kind="percent", value=50, limit=1, new_only=True))
    db.commit()
    plan = _plan(client)
    a = _order(client, 7001, plan_id=plan["id"], method="stars", promo="HALF")
    b = _order(client, 7001, plan_id=plan["id"], method="stars", promo="HALF")
    c = _order(client, 7002, plan_id=plan["id"], method="stars", promo="HALF")
    assert a["amount"] == b["amount"] == c["amount"] == 99.0      # all opened before any was paid

    assert _pre(client, db, a["order_id"])["ok"] is True
    assert _pay(client, db, a["order_id"], 7001).status == "success"

    # The other two are refused before Telegram takes the stars.
    for o in (b, c):
        answer = _pre(client, db, o["order_id"])
        assert answer["ok"] is False and "Промокод" in answer["error_message"]

    # Paid anyway (both invoices accepted a moment before): the money is in,
    # the order is granted — but the code is counted once and the admin sees it.
    assert _pay(client, db, b["order_id"], 7001).status == "success"
    db.expire_all()
    p = db.query(Promo).filter(Promo.code == "HALF").one()
    assert p.used == 1 and db.query(PromoUse).count() == 1
    assert db.query(Log).filter(Log.action == "Promo code was already used").count() == 1


def test_promo_code_is_not_spent_when_the_sale_is_cheaper(client, admin, db, server):
    from app import marketing
    from app.models import Promo, PromoUse
    marketing.set_sale(db, 50)
    db.add(Promo(code="TEN", kind="percent", value=10, limit=1))
    db.commit()
    plan = _plan(client)
    q = client.post("/api/app/quote", headers=tg(7011), json={"plan_id": plan["id"], "promo": "TEN"}).json()
    assert q["amount"] == 99.0 and q["promo_applied"] is False      # the sale won
    o = _order(client, 7011, plan_id=plan["id"], method="stars", promo="TEN")
    assert _pay(client, db, o["order_id"], 7011).status == "success"
    db.expire_all()
    assert db.query(PromoUse).count() == 0
    assert db.query(Promo).filter(Promo.code == "TEN").one().used == 0   # still there for a later purchase


# ---------------------------------------------------------------- personal offers
def test_personal_discount_is_spent_by_one_order(client, admin, db, server):
    from app import marketing
    from app.models import Log, Offer
    client.get("/api/app/me", headers=tg(7101))
    marketing.give_offer(db, _user(db, 7101), 40, 3, "test")
    plan = _plan(client)
    a = _order(client, 7101, plan_id=plan["id"], method="stars")
    b = _order(client, 7101, plan_id=plan["id"], method="stars")
    assert a["amount"] == b["amount"] == 119.0
    assert _pay(client, db, a["order_id"], 7101).status == "success"
    answer = _pre(client, db, b["order_id"])
    assert answer["ok"] is False and "Скидка" in answer["error_message"]
    assert _pay(client, db, b["order_id"], 7101).status == "success"      # paid anyway: granted
    db.expire_all()
    offer = db.query(Offer).one()
    assert offer.tx_id == a["order_id"]                                  # spent once, by the first
    assert db.query(Log).filter(Log.action == "Personal discount used twice").count() == 1


def test_expired_discount_cannot_be_paid_later(client, admin, db, server):
    from app import marketing
    from app.models import Offer
    client.get("/api/app/me", headers=tg(7111))
    marketing.give_offer(db, _user(db, 7111), 30, 3, "test")
    o = _order(client, 7111, plan_id=_plan(client)["id"], method="stars")
    db.query(Offer).update({"expires_at": int(time.time()) - 60})
    db.commit()
    answer = _pre(client, db, o["order_id"])
    assert answer["ok"] is False and "Скидка закончилась" in answer["error_message"]


# ---------------------------------------------------------------- old invoices
def test_old_invoice_is_refused_after_another_purchase(client, admin, db, server):
    from app.models import Transaction
    plan = _plan(client)
    old = _order(client, 7201, plan_id=plan["id"], method="stars")       # e.g. a reminder in the chat
    db.query(Transaction).filter(Transaction.id == old["order_id"]).update(
        {"created_at": int(time.time()) - 3600})                         # sent an hour ago
    db.commit()
    # Nothing paid since it was sent: it can be paid.
    assert _pre(client, db, old["order_id"])["ok"] is True
    new = _order(client, 7201, plan_id=plan["id"], method="stars")       # renewed in the app instead
    assert _pay(client, db, new["order_id"], 7201).status == "success"
    answer = _pre(client, db, old["order_id"])
    assert answer["ok"] is False and "устарел" in answer["error_message"]


def test_invoice_older_than_ten_days_is_refused(client, admin, db, server):
    from app.models import Transaction
    o = _order(client, 7211, plan_id=_plan(client)["id"], method="stars")
    assert _pre(client, db, o["order_id"])["ok"] is True
    db.query(Transaction).filter(Transaction.id == o["order_id"]).update(
        {"created_at": int(time.time()) - 11 * 86400})
    db.commit()
    assert _pre(client, db, o["order_id"])["ok"] is False


def test_plan_edited_after_the_order_gives_what_was_shown(client, admin, db, server):
    from app.models import Plan
    plan = _plan(client)                                                 # 30 days for 199
    o = _order(client, 7221, plan_id=plan["id"], method="stars")
    p = db.get(Plan, plan["id"])
    p.days, p.price = 365, 1990
    db.commit()
    assert _pay(client, db, o["order_id"], 7221).status == "success"
    assert 29.5 < _days_left(_user(db, 7221)) < 30.5


# ---------------------------------------------------------------- devices and traffic
def test_no_extra_devices_for_an_unlimited_plan(client, admin, db, server):
    o = _order(client, 7301, plan_id=_plan(client)["id"], method="stars")
    _pay(client, db, o["order_id"], 7301)
    extra = _order(client, 7301, kind="devices", qty=1, method="stars")  # bought while limited (3)
    u = _user(db, 7301)
    u.device_limit = 0                                                   # moved to an unlimited plan
    db.commit()
    r = client.post("/api/app/order", headers=tg(7301), json={"kind": "devices", "qty": 1, "method": "stars"})
    assert r.status_code == 400 and "без ограничения" in r.json()["detail"]
    # The old order paid now must not turn "unlimited" into "1 device".
    assert _pay(client, db, extra["order_id"], 7301).status == "success"
    assert _user(db, 7301).device_limit == 0


# ---------------------------------------------------------------- one invoice, two charges
@pytest.mark.parametrize("prefix", ["", "x" * 140])
def test_second_charge_for_the_same_invoice_is_given_back(client, admin, db, server, prefix):
    o = _order(client, 7401, plan_id=_plan(client)["id"], method="stars")
    assert _pay(client, db, o["order_id"], 7401, charge=prefix + "first").status == "success"
    assert client.get("/api/admin/orders", headers=admin).json()["items"][0]["external_id"] == prefix + "first"
    days = _days_left(_user(db, 7401))
    Fake.calls.clear()
    _pay(client, db, o["order_id"], 7401, charge=prefix + "second")               # opened on two phones
    refunds = Fake.sent("refundStarPayment")
    assert refunds and refunds[0]["telegram_payment_charge_id"] == prefix + "second"
    assert _days_left(_user(db, 7401)) == days                           # granted once
    Fake.calls.clear()
    _pay(client, db, o["order_id"], 7401, charge=prefix + "first")                # Telegram repeating itself
    assert not Fake.sent("refundStarPayment")


# ---------------------------------------------------------------- at the same moment
def _slow_panels(monkeypatch, seconds=1.0):
    from app import access
    orig = access._parallel

    def slow(fn, items, timeout=40.0, **kw):
        time.sleep(seconds)
        return orig(fn, items, timeout, **kw)
    monkeypatch.setattr(access, "_parallel", slow)


def _finish_in_thread(tx_id):
    from app import billing
    from app.db import SessionLocal
    from app.models import Transaction

    def run():
        s = SessionLocal()
        try:
            billing.finish(s, s.get(Transaction, tx_id))
        finally:
            s.close()
    return threading.Thread(target=run)


def test_two_payments_closing_at_once_both_count(client, admin, db, server, monkeypatch):
    plan = _plan(client)
    a = _order(client, 7501, plan_id=plan["id"], method="stars")
    b = _order(client, 7501, plan_id=plan["id"], method="stars")
    _slow_panels(monkeypatch)
    t1, t2 = _finish_in_thread(a["order_id"]), _finish_in_thread(b["order_id"])
    t1.start()
    time.sleep(0.2)
    t2.start()
    t1.join()
    t2.join()
    assert 59.5 < _days_left(_user(db, 7501)) < 60.5                   # not 30


def test_referral_days_and_own_purchase_at_once(client, admin, db, server, monkeypatch):
    from app import core
    core.put(db, "ref_days", "7")
    plan = _plan(client)
    client.get("/api/app/me", headers=tg(7601))
    ref = _user(db, 7601)
    client.get("/api/app/me", headers=tg(7602, start=f"r{ref.id}"))
    own = _order(client, 7601, plan_id=plan["id"], method="stars")       # the inviter buys
    friend = _order(client, 7602, plan_id=plan["id"], method="stars")    # the friend buys
    _slow_panels(monkeypatch)
    t1, t2 = _finish_in_thread(own["order_id"]), _finish_in_thread(friend["order_id"])
    t2.start()
    time.sleep(0.9)
    t1.start()
    t1.join()
    t2.join()
    assert 36.5 < _days_left(_user(db, 7601)) < 37.5                   # 30 bought + 7 reward


def test_order_paid_from_the_balance_brings_no_days(client, admin, db, server):
    from app import core
    core.put(db, "ref_days", "7")
    core.put(db, "ref_friend_days", "3")
    core.put(db, "ref_balance_pay", "1")
    client.get("/api/app/me", headers=tg(7701))
    ref = _user(db, 7701)
    client.get("/api/app/me", headers=tg(7702, start=f"r{ref.id}"))
    friend = _user(db, 7702)
    friend.ref_balance = 500                     # money left from the money mode
    db.commit()
    r = client.post("/api/app/order", headers=tg(7702), json={"plan_id": _plan(client)["id"], "method": "balance"})
    assert r.status_code == 200 and r.json()["pay"]["type"] == "done", r.text
    assert 29.5 < _days_left(_user(db, 7702)) < 30.5                   # no friend bonus on it
    assert int(_user(db, 7701).ref_days or 0) == 0                       # and no inviter days


# ---------------------------------------------------------------- the retry job
def test_stubborn_paid_order_is_retried_slower_and_reported(client, admin, db):
    from app import billing
    from app.models import Transaction
    client.get("/api/app/me", headers=tg(7801))
    tx = Transaction(user_id=_user(db, 7801).id, kind="purchase", plan_id=_plan(client)["id"],
                     amount=199, status="paid", method="card", gateway="yookassa")
    db.add(tx)
    db.commit()
    billing.retry_paid(db)                                               # no servers at all
    db.refresh(tx)
    assert tx.status == "paid" and tx.tries == 1 and tx.next_try_at > time.time()
    billing.retry_paid(db)                                               # not due yet: not tried
    db.refresh(tx)
    assert tx.tries == 1
    tx.tries, tx.next_try_at = 4, 0
    db.commit()
    Fake.calls.clear()
    billing.retry_paid(db)
    db.refresh(tx)
    assert tx.tries == 5
    assert any(f"#{tx.id}" in m.get("text", "") for m in Fake.sent("sendMessage"))


def test_second_charge_while_the_order_waits_for_servers_is_given_back(client, admin, db, server, monkeypatch):
    from app import access, billing
    o = _order(client, 7901, plan_id=_plan(client)["id"], method="stars")
    assert client.get("/api/app/me", headers=tg(7901)).json()["subscription_preparing"] is False
    orig = access._parallel
    monkeypatch.setattr(access, "_parallel", lambda fn, items, timeout=40.0, **kw:
                        [access.PanelError("panel down") for _ in items])
    assert _pay(client, db, o["order_id"], 7901, charge="first").status == "paid"     # parked
    me = client.get("/api/app/me", headers=tg(7901)).json()
    assert me["subscription_preparing"] is True and me["active"] is False
    assert client.get("/api/app/me", headers=tg(7902)).json()["subscription_preparing"] is False
    monkeypatch.setattr(access, "_parallel", orig)                                    # servers are back
    Fake.calls.clear()
    _pay(client, db, o["order_id"], 7901, charge="second")                            # the other phone
    assert [r["telegram_payment_charge_id"] for r in Fake.sent("refundStarPayment")] == ["second"]
    billing.retry_paid(db)
    assert 29.5 < _days_left(_user(db, 7901)) < 30.5                                 # granted once
    me = client.get("/api/app/me", headers=tg(7901)).json()
    assert me["subscription_preparing"] is False and me["active"] is True


def test_traffic_job_does_not_undo_a_pack_bought_meanwhile(client, admin, db, server, monkeypatch):
    """The traffic job blocks somebody over the limit; at that moment they
    buy more. The job must push what is true now, not its old copy."""
    from app import access, billing, core
    core.put(db, "traffic_topup", "1")            # extra traffic is a feature the owner turns on
    from app.config import settings as env
    from app.db import SessionLocal
    from app.models import GB, Plan, Transaction
    pushed = []

    class Panel:
        def __init__(self, snap, timeout=15.0):
            pass

        def ensure(self, spec):
            pushed.append((spec.enable, spec.total_bytes))
            return []

        def reset_traffic(self, spec):
            pass

        def traffic_by_email(self):
            return {f"{env.xui_email_prefix}7911": 11 * GB}
    monkeypatch.setattr(access, "panel_for", Panel)
    db.add(Plan(name="10 GB", days=30, price=100, devices=1, traffic_gb=10))
    db.commit()
    plan = db.query(Plan).filter(Plan.name == "10 GB").one()
    from app import core
    core.put(db, "traffic_packs", "[[10, 50]]")
    assert _pay(client, db, _order(client, 7911, plan_id=plan.id, method="stars")["order_id"], 7911).status == "success"
    pack = _order(client, 7911, kind="traffic", gb=10, method="stars")
    orig_push, first = access.push, [True]

    def push(db_, user, **kw):
        if first[0] and not kw.get("required"):
            first[0] = False
            with SessionLocal() as s:                     # the pack is paid right now
                billing.finish(s, s.get(Transaction, pack["order_id"]))
        return orig_push(db_, user, **kw)
    monkeypatch.setattr(access, "push", push)
    pushed.clear()
    access.collect_traffic(db)
    assert pushed[-1] == (True, 20 * GB)                  # unblocked with the new limit


def test_stars_invoice_matches_payer_currency_amount_and_gateway(client, db, server):
    from app.models import Log, Transaction
    from app.payments import stars

    owner = 7381
    order = _order(client, owner, plan_id=_plan(client)["id"], method="stars")
    tx = db.get(Transaction, order["order_id"])
    valid = {"invoice_payload": f"tx:{tx.id}", "currency": "XTR", "total_amount": tx.stars,
             "telegram_payment_charge_id": "matched-charge"}
    for payer, changes in [(owner + 1, {}), (owner, {"currency": "RUB"}),
                           (owner, {"total_amount": tx.stars + 1}), (owner, {"total_amount": str(tx.stars)})]:
        payment = {**valid, **changes}
        ok, message = stars.pre_checkout(db, {**payment, "from": {"id": payer, "language_code": "en"}})
        assert not ok and message
        if payer != owner:
            assert "another account" in message
        assert stars.paid(db, payment, payer) is False

    tx.gateway = "test"
    db.commit()
    assert not stars.pre_checkout(db, {**valid, "from": {"id": owner}})[0]
    assert not stars.paid(db, valid, owner)
    tx.gateway = "stars"
    db.commit()
    assert not stars.paid(db, {**valid, "telegram_payment_charge_id": ""}, owner)
    db.refresh(tx)
    assert tx.status == "pending" and not tx.external_id and not tx.money_at
    assert db.query(Log).filter_by(action="Stars payment does not match an order").count() == 6
    assert stars.pre_checkout(db, {**valid, "from": {"id": owner}})[0]
    assert _pay(client, db, tx.id, owner, valid["telegram_payment_charge_id"]).status == "success"


def test_invalid_stars_payloads_have_no_order(db):
    from app.payments import stars
    for payload in [None, {}, "", "tx:", "tx:+1", "tx:²", "tx:０", "tx:0", f"tx:{2**63}", "tx:" + "1" * 1000]:
        assert stars.order_from_payload(db, payload) is None


def test_stale_checkout_hidden_but_late_payment_still_honoured(client, db, server):
    from app.models import Transaction
    owner = 83017
    order = _order(client, owner, plan_id=_plan(client)["id"], method="stars")
    tx = db.get(Transaction, order["order_id"])
    tx.created_at -= 60 * 86400
    db.commit()
    assert client.get("/api/app/me", headers=tg(owner)).json()["pending_checkout"] is None
    status = client.get(f"/api/app/order/{tx.id}", headers=tg(owner)).json()
    assert status["status"] == "pending" and status["checkout_message"] and "pay" not in status
    paid = _pay(client, db, tx.id, owner, "late-charge")
    assert paid.money_at > 0 and paid.external_id == "late-charge" and paid.status == "success"


@pytest.mark.parametrize("with_trial", [True, False])
def test_restart_recovers_trial_and_promo_together(client, db, server, monkeypatch, with_trial):
    from app import access, billing
    from app.db import SessionLocal
    from app.models import Plan, Promo, PromoUse, Transaction, User

    client.get("/api/app/me", headers=tg(7950))
    user = db.query(User).filter_by(tg_id=7950).one()
    plan = db.query(Plan).filter_by(is_trial=with_trial).order_by(Plan.sort).first()
    db.add(Promo(code="EXTRADAYS", kind="days", value=3, limit=1))
    db.commit()
    tx = billing.new_order(db, user, "purchase", "stars", plan=plan, promo_code="EXTRADAYS")
    tx_id, user_id, days = tx.id, user.id, plan.days
    assert tx.bonus_days == 3

    class ProcessStopped(BaseException):
        pass

    def stop_before_panel_commit(*args, **kwargs):
        raise ProcessStopped()

    with monkeypatch.context() as m, SessionLocal() as interrupted:
        m.setattr(access, "_parallel", stop_before_panel_commit)
        with pytest.raises(ProcessStopped):
            billing.finish(interrupted, interrupted.get(Transaction, tx_id))

    db.expire_all()
    assert db.get(Transaction, tx_id).status == "processing"
    assert not db.get(User, user_id).trial_used and db.query(PromoUse).count() == 0
    assert db.query(Promo).filter_by(code="EXTRADAYS").one().used == 0
    assert billing.recover_interrupted(db) == 1
    assert billing.retry_paid(db) == 1
    db.expire_all()
    user = db.get(User, user_id)
    assert user.trial_used == with_trial
    assert abs(user.expires_at - billing.now() - (days + 3) * 86400) < 10
    assert db.query(PromoUse).count() == db.query(Promo).filter_by(code="EXTRADAYS").one().used == 1
    assert billing.retry_paid(db) == 0


@pytest.mark.parametrize("status", ["pending", "failed", "cancelled", "processing"])
def test_delivery_retry_requires_a_confirmed_order(client, db, admin, server, status):
    from app.models import Transaction
    tx_id = _order(client, 7960, plan_id=_plan(client)["id"], method="stars")["order_id"]
    tx = db.get(Transaction, tx_id)
    tx.status = status
    db.commit()
    assert client.post(f"/api/admin/orders/{tx_id}/retry", headers=admin).status_code == 409
    db.refresh(tx)
    assert tx.status == status and not tx.money_at and not _user(db, 7960).expires_at


def test_gift_stays_with_its_recipient_during_an_outage(client, db, admin, server, monkeypatch):
    from app import access, billing
    from app.models import Gift, Plan, Transaction

    buyer, recipient, other = 7970, 7971, 7972
    client.get("/api/app/me", headers=tg(buyer))
    plan = db.query(Plan).filter_by(is_trial=False).order_by(Plan.sort).first()
    gift = Gift(code="TEST-2345", plan_id=plan.id, buyer_id=_user(db, buyer).id)
    db.add(gift)
    db.commit()

    def redeem(uid, endpoint="/api/app/code"):
        return client.post(endpoint, headers=tg(uid), json={"code": gift.code})

    with monkeypatch.context() as m:
        m.setattr(access, "_parallel", lambda fn, items, **kw: [access.PanelError("offline")] * len(items))
        first = redeem(recipient).json()
        assert first["kind"] == "gift" and first["status"] == "paid"
        again = redeem(recipient, "/api/app/gift/redeem").json()
        assert again["order_id"] == first["order_id"] and again["status"] == "paid"
        assert redeem(other, "/api/app/gift/redeem").status_code == 400
        db.refresh(gift)
        assert gift.used_by_id == _user(db, recipient).id and gift.redeem_tx_id == first["order_id"]
        me = client.get("/api/app/me", headers=tg(recipient)).json()
        assert me["gift_preparing"] and me["subscription_preparing"] and not me["active"]
        assert client.get("/api/app/gifts", headers=tg(buyer)).json()[0]["preparing"]
        assert db.query(Transaction).filter_by(method="gift", external_id=gift.code).count() == 1

    tx = db.get(Transaction, first["order_id"])
    tx.next_try_at = 0
    db.commit()
    assert billing.retry_paid(db) == 1
    expires = _user(db, recipient).expires_at
    assert abs(expires - billing.now() - plan.days * 86400) < 10
    assert redeem(recipient).json()["status"] == "success"
    assert _user(db, recipient).expires_at == expires
    assert not client.get("/api/app/me", headers=tg(recipient)).json()["gift_preparing"]
    assert not client.get("/api/app/gifts", headers=tg(buyer)).json()[0]["preparing"]
    assert not _user(db, other).expires_at
    messages = [m for m in Fake.sent("sendMessage") if m.get("chat_id") == recipient and "Подарок активирован" in m["text"]]
    assert len(messages) == 1


def test_gift_reservation_and_delivery_order_survive_restart(client, db, server, monkeypatch):
    from app import billing
    from app.db import SessionLocal
    from app.models import Gift, Plan, Transaction, User

    client.get("/api/app/me", headers=tg(7980))
    plan = db.query(Plan).filter_by(is_trial=False).first()
    gift = Gift(code="STOP-2345", plan_id=plan.id)
    db.add(gift)
    db.commit()

    class ProcessStopped(BaseException):
        pass

    def stop_after_reservation(*args, **kwargs):
        raise ProcessStopped()

    with monkeypatch.context() as m, SessionLocal() as interrupted:
        m.setattr(billing, "finish", stop_after_reservation)
        with pytest.raises(ProcessStopped):
            billing.redeem(interrupted, interrupted.query(User).filter_by(tg_id=7980).one(), gift.code)
    db.refresh(gift)
    assert gift.used_by_id and db.get(Transaction, gift.redeem_tx_id).status == "paid"
    assert billing.retry_paid(db) == 1
    assert _user(db, 7980).is_active


def test_gift_with_a_removed_plan_is_not_consumed(client, db):
    from app.models import Gift
    gift = Gift(code="GONE-2345")
    db.add(gift)
    db.commit()
    response = client.post("/api/app/gift/redeem", headers=tg(7981), json={"code": gift.code})
    assert response.status_code == 400
    db.refresh(gift)
    assert not gift.used_by_id and not gift.used_at and not gift.redeem_tx_id


def test_scheduler_and_owner_retry_deliver_once(client, db, server, admin, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from app import access, billing
    from app.models import Transaction

    uid = 7982
    tx_id = _order(client, uid, plan_id=_plan(client)["id"], method="stars")["order_id"]
    tx = db.get(Transaction, tx_id)
    tx.status = "paid"
    db.commit()
    started, release = threading.Event(), threading.Event()
    real = access._parallel

    def wait_on_panel(fn, items, **kwargs):
        started.set()
        assert release.wait(5)
        return real(fn, items, **kwargs)

    monkeypatch.setattr(access, "_parallel", wait_on_panel)
    with ThreadPoolExecutor(1) as pool:
        owner = pool.submit(client.post, f"/api/admin/orders/{tx_id}/retry", headers=admin)
        try:
            assert started.wait(5)
            assert billing.retry_paid(db) == 0
            assert client.post(f"/api/admin/orders/{tx_id}/retry", headers=admin).status_code == 409
        finally:
            release.set()
        assert owner.result().status_code == 200
    assert 29.5 < _days_left(_user(db, uid)) < 30.5
    db.refresh(tx)
    assert tx.status == "success" and not tx.error and not tx.next_try_at


def test_two_people_opening_one_gift_receive_one_subscription(client, db, server):
    from concurrent.futures import ThreadPoolExecutor
    from app.models import Gift, Plan, Transaction, User

    plan = db.query(Plan).filter_by(is_trial=False).order_by(Plan.sort).first()
    gift = Gift(code="RACE-2345", plan_id=plan.id)
    db.add(gift)
    db.commit()
    barrier = threading.Barrier(2)

    def redeem(uid):
        client.get("/api/app/me", headers=tg(uid))
        barrier.wait(timeout=5)
        return client.post("/api/app/gift/redeem", headers=tg(uid), json={"code": "RACE-2345"}).status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(redeem, (7983, 7984)))
    assert sorted(results) == [200, 400]
    db.refresh(gift)
    winner = db.get(User, gift.used_by_id)
    assert winner.is_active and db.get(Transaction, gift.redeem_tx_id).user_id == winner.id
    assert db.query(Transaction).filter_by(method="gift", status="success").count() == 1


def test_gift_delivers_the_terms_the_buyer_paid_for(client, db, server):
    from app.models import GB, Gift, Plan
    p = db.get(Plan, _plan(client)["id"])
    p.days, p.devices, p.traffic_gb, p.bypass_gb = 30, 2, 50, 3
    db.commit()
    order = _order(client, 7985, kind="gift", plan_id=p.id, method="stars", devices=4)
    assert _pay(client, db, order["order_id"], 7985).status == "success"
    code = db.query(Gift).filter_by(tx_id=order["order_id"]).one().code
    p.days, p.devices, p.traffic_gb, p.bypass_gb = 7, 1, 10, 0
    db.commit()
    response = client.post("/api/app/gift/redeem", headers=tg(7986), json={"code": code})
    assert response.status_code == 200 and response.json()["status"] == "success"
    bought = client.get("/api/app/gifts", headers=tg(7985)).json()[0]["plan"]
    for shown in (bought, response.json()["plan"]):
        assert (shown["days"], shown["devices"], shown["traffic_gb"], shown["bypass_gb"]) == (30, 4, 50, 3)
    recipient = _user(db, 7986)
    assert 29.5 < _days_left(recipient) < 30.5
    assert (recipient.device_limit, recipient.traffic_limit, recipient.bypass_limit) == (4, 50 * GB, 3 * GB)
