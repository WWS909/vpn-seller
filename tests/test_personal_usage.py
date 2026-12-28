"""Daily readings are private to the signed-in customer and independent from billing."""
import datetime as dt
import os
import re

import pytest

from conftest import tg
from test_delivery_browser import mobile  # noqa: F401
from test_mobile_account_browser import shot
from test_usage_details_browser import GB, open_usage

URL = "/api/app/usage"
browser = pytest.mark.skipif(not os.getenv("CHROME_PATH"), reason="set CHROME_PATH for usage chart tests")


def sample(db, user):
    from app import monitor
    from app.models import DailyUsage, Server, User, now

    nodes = [Server(name=name, country=code, enabled=code != "XX", url="https://internal.invalid",
                    api_token="fixture-private", bypass=code == "NL")
             for name, code in [("Хельсинки", "fi"), ("Амстердам", "NL"), ("Служебный", "XX")]]
    other = User(tg_id=7302)
    db.add_all([*nodes, other])
    db.flush()
    day = monitor.day(now())

    def add(who, node, age, value):
        db.add(DailyUsage(day=day-age, server_id=nodes[node].id, user_id=who.id, volume=value))

    for age, value in [(0, 2), (1, 3), (2, 6), (4, 1), (5, 4), (6, 2), (7, 7), (29, 3), (30, 9), (-1, 5)]:
        add(user, 0, age, value*GB)
    add(user, 1, 0, GB//2)
    add(user, 2, 0, GB//2)
    add(other, 0, 0, 90*GB)
    db.commit()


def test_no_registration_or_cross_account_results(client, db):
    from app.models import User

    assert client.get(URL).status_code == 401
    empty = client.get(URL, headers=tg(7301)).json()
    assert len(empty["series"]) == 30 and all(r["bytes"] is None for r in empty["series"])
    assert not db.query(User).filter_by(tg_id=7301).first()
    me = User(tg_id=7301, traffic_limit=50*GB, traffic_used=5*GB)
    db.add(me)
    sample(db, me)
    result = client.get(URL + "?tg_id=7302&user_id=2", headers=tg(7301))
    data = result.json()
    assert data["tg_id"] == 7301 and re.fullmatch(r"UTC[+-]\d\d:\d\d", data["timezone"])
    series = data["series"]
    assert len(series) == 30 and series[0]["bytes"] == 3*GB
    assert series[-4]["bytes"] is None
    assert dt.date.fromisoformat(series[-1]["day"])-dt.date.fromisoformat(series[0]["day"]) == dt.timedelta(days=29)
    assert sum(row["bytes"] or 0 for row in series) == 29*GB
    assert series[-1]["locations"] == [{"name": "Хельсинки", "country": "FI", "bytes": 2*GB},
                                       {"name": "", "country": "", "bytes": GB//2},
                                       {"name": "Амстердам", "country": "NL", "bytes": GB//2}]
    assert all(x not in result.text for x in ("Служебный", "fixture-private", "internal.invalid", "server_id"))
    assert client.get(URL, headers=tg(7302)).json()["series"][-1]["bytes"] == 90*GB
    db.refresh(me)
    assert me.traffic_used == 5*GB


def test_uses_recorded_deltas_across_resets(client, db):
    from app import monitor
    from app.models import Server, User

    user, node = User(tg_id=7301), Server(name="Berlin", url="https://example.invalid")
    db.add_all([user, node])
    db.commit()
    noon = int(dt.datetime.now().replace(hour=12, minute=0).timestamp())
    for i, value in enumerate((900, 900, 940, 15, 20)):
        monitor.record(db, node.id, noon+i, {user.id: value})
        db.commit()
        row = client.get(URL, headers=tg(7301)).json()["series"][-1]
        assert row["bytes"] == (None, None, 40, 55, 60)[i]


@browser
@pytest.mark.parametrize("lang", ["ru", "en"])
def test_period_peak_dates_and_return_to_planner(client, admin, db, mobile, lang):
    from playwright.sync_api import expect

    p, ru = mobile, lang == "ru"
    user = open_usage(p, client, admin, db, lang)
    sample(db, user)
    requests = []
    p.on("request", lambda r: requests.append(r.url) if URL in r.url else None)
    p.locator("#flowUsage").click()
    p.locator("#dailyPlan summary").click()
    p.locator("#dailyRate").press("ArrowLeft")
    value = p.locator("#dailyRate").input_value()
    assert not requests
    p.locator("#usageHistory").click()
    expect(p.locator("#useTotal")).to_have_text("19 ГБ" if ru else "19 GB")
    expect(p.locator(".use-place")).to_have_count(3)
    expect(p.locator("#useLocations")).to_contain_text("Другие локации" if ru else "Other locations")
    p.locator("#usePeak").click()
    expect(p.locator("#useAmount")).to_have_text("6 ГБ" if ru else "6 GB")
    p.keyboard.press("ArrowLeft")
    expect(p.locator("#useAmount")).to_have_text("Нет замера" if ru else "No reading")
    p.keyboard.press("End")
    expect(p.locator("#useNext")).to_be_disabled()
    p.locator("#usePeriod30").click()
    expect(p.locator("#useTotal")).to_have_text("29 ГБ" if ru else "29 GB")
    expect(p.locator("#useBars>div")).to_have_count(30)
    p.locator("#useBars").click(position={"x": 2, "y": 15})
    expect(p.locator("#usePrev")).to_be_disabled()
    assert len(requests) == 1
    for width in (320, 360, 430):
        p.set_viewport_size({"width":width,"height":760})
        assert p.locator("#usageTimeline").evaluate("el=>el.scrollWidth<=el.clientWidth")
    p.locator("#usePeriod7").click()
    shot(p, "daily-usage-" + lang)
    p.locator("#historyBalance").click()
    expect(p.locator("#usageHistory")).to_be_focused()
    assert p.locator("#dailyPlan").evaluate("e=>e.open") and p.locator("#dailyRate").input_value() == value


@browser
def test_retry_empty_and_late_response_do_not_replace_another_sheet(client, db, admin, mobile):
    from playwright.sync_api import expect

    p = mobile
    user = open_usage(p, client, admin, db)
    p.route("**/api/app/usage", lambda route: route.fulfill(status=503, json={}), times=1)
    p.locator("#flowUsage").click()
    p.locator("#usageHistory").click()
    expect(p.locator("#usageTimeline")).to_contain_text("Не удалось загрузить")
    p.locator("#useReload").click()
    expect(p.locator("#useTotal")).to_have_text("Нет замеров")
    expect(p.locator("#useBars")).to_have_count(0)
    sample(db,user)
    p.locator("#useReload").click()
    expect(p.locator("#useTotal")).to_have_text("19 ГБ")
    p.route("**/api/app/usage", lambda route: route.fulfill(status=200, json={"series": []}), times=1)
    p.locator("#useReload").click()
    expect(p.locator("#usageTimeline")).to_contain_text("предыдущие замеры")
    expect(p.locator("#useTotal")).to_have_text("19 ГБ")
    p.evaluate("""() => {
      const call=API.call;
      API.call=async (...args)=>{
        const result=await call(...args);
        if(args[0]==="/api/app/usage")await new Promise(res=>window.resumeRead=res);
        return result;
      };
    }""")
    p.locator("#useReload").click()
    p.wait_for_function("typeof resumeRead==='function'")
    p.locator("#historyBalance").click()
    p.evaluate("resumeRead()")
    expect(p.locator("#usageHistory")).to_be_visible()
    expect(p.locator("#useBars")).to_have_count(0)
