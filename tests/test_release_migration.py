"""Regression for the complete legacy 1.4 shop schema during 1.5 migration.

The new review photos and support request IDs must leave pre-existing
records untouched. All records here are synthetic and local.
"""
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session


def test_140_to_150_preserves_existing_shop(tmp_path):
    from app import billing, core, migrate
    from app.db import Base
    from app.main import seed
    from app.models import Device, Plan, Review, Setting, SupportMessage, Transaction, User, now

    engine=create_engine(f'sqlite:///{tmp_path}/old-shop.db')
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as old:
            plan=Plan(name='Legacy custom tariff',price=199,days=30,devices=3);old.add(plan);old.flush()
            user=User(tg_id=918001,plan_id=plan.id,expires_at=now()+86400*20,ref_balance=42,trial_used=True)
            old.add(user);old.flush()
            old.add_all([Review(user_id=user.id,stars=4,text='Legacy review',status='published'),
                         SupportMessage(user_id=user.id,text='Legacy support conversation'),
                         Device(user_id=user.id,hwid='fixture-device',nickname='Saved device'),
                         Setting(key='brand_name',value='FURAI fixture'),Setting(key='theme_accent',value='#20B5B9'),
                         Setting(key='layout',value='flow'),Setting(key='review_reward_days',value='5')])
            for state in ['success','pending','paid']:
                old.add(Transaction(user_id=user.id,plan_id=plan.id,status=state,amount=199,method='card',gateway='platega',
                        external_id='fixture-'+state,money_at=now()-60 if state!='pending' else 0,
                        paid_at=now()-60 if state=='success' else 0,tries=2 if state=='paid' else 0))
            old.commit()
            expected_customer=(user.expires_at,user.ref_balance,user.plan_id,user.sub_token,user.trial_used)
            expected_tx={t.external_id:(t.status,t.amount,t.paid_at,t.money_at,t.tries) for t in old.query(Transaction)}
        # Reproduce the previous schema with the 1.4 data already in place.
        with engine.begin() as conn:
            conn.execute(text('ALTER TABLE reviews DROP COLUMN photo'))
            conn.execute(text('ALTER TABLE reviews DROP COLUMN photo_published'))
            conn.execute(text('DROP INDEX uq_support_user_request'))
            conn.execute(text('ALTER TABLE support_messages DROP COLUMN request_id'))
        assert set(migrate.run(engine))=={'reviews.photo','reviews.photo_published','support_messages.request_id'}
        assert migrate.run(engine)==[]
        with Session(engine) as upgraded:
            seed(upgraded)
            assert billing.recover_interrupted(upgraded)==0
            user=upgraded.query(User).filter_by(tg_id=918001).one()
            assert (user.expires_at,user.ref_balance,user.plan_id,user.sub_token,user.trial_used)==expected_customer
            assert upgraded.query(Plan).one().name=='Legacy custom tariff'
            assert upgraded.query(Plan).one().price==199
            assert core.get(upgraded,'theme_accent')=='#20B5B9' and core.get(upgraded,'layout')=='flow'
            assert core.get(upgraded,'review_reward_days')=='5'
            assert {t.external_id:(t.status,t.amount,t.paid_at,t.money_at,t.tries) for t in upgraded.query(Transaction)}==expected_tx
            r=upgraded.query(Review).one()
            assert r.text=='Legacy review' and r.status=='published' and not r.photo and not r.photo_published
            message=upgraded.query(SupportMessage).one()
            assert message.text=='Legacy support conversation' and message.request_id is None
            assert upgraded.query(Device).one().nickname=='Saved device'
    finally:
        engine.dispose()
