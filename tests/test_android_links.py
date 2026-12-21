"""FURAI App Links never carry subscriptions, session credentials or arbitrary intents."""
import pytest

from conftest import tg


@pytest.fixture()
def furai(env, monkeypatch):
    from app import notify
    monkeypatch.setattr(env, "public_url", "https://furai.cfd")
    monkeypatch.setattr(env, "mobile_auth_enabled", True)
    monkeypatch.setattr(notify, "cached_username", lambda: "Furai_app")
    return env


def test_ordinary_shop_has_no_app_link_delegation(client):
    assert client.get("/api/app/config").json()["furai_android"] is False
    assert client.get("https://furai.cfd/.well-known/assetlinks.json").status_code == 404
    assert client.get("https://furai.cfd/android/open/home").status_code == 404


def test_app_link_is_bound_to_domain_and_release_cert(client, furai, monkeypatch):
    from app import notify
    assert client.get("/.well-known/assetlinks.json").status_code == 404
    response = client.get("https://furai.cfd/.well-known/assetlinks.json")
    assert response.status_code == 200 and response.headers["content-type"] == "application/json"
    grant, = response.json()
    assert grant["relation"] == ["delegate_permission/common.handle_all_urls"]
    assert grant["target"]["namespace"] == "android_app"
    assert grant["target"]["package_name"] == "cfd.furai.vpn"
    cert, = grant["target"]["sha256_cert_fingerprints"]
    assert cert.replace(":", "").lower() == "e8696111c2c7554d667578bde47b9b3fbb736e20d8d2ba08f06c4405def5624a"
    assert client.get("/api/app/config").json()["furai_android"] is True
    monkeypatch.setattr(furai, "mobile_auth_enabled", False)
    assert client.get("/api/app/config").json()["furai_android"] is False
    monkeypatch.setattr(furai, "mobile_auth_enabled", True)
    monkeypatch.setattr(notify, "cached_username", lambda: "unrelated_bot")
    assert client.get("/api/app/config").json()["furai_android"] is False


@pytest.mark.parametrize("path", ["home", "servers", "servers?country=JP", "traffic", "diagnostics"])
def test_browser_fallback_is_package_bound(client, furai, path):
    r = client.get("https://furai.cfd/android/open/" + path, headers={"Accept-language": "ru"})
    assert r.status_code == 200 and "Открыть FURAI" in r.text
    assert f'href="intent://open/{path}#Intent;scheme=furai;package=cfd.furai.vpn;end"' in r.text
    assert "<script" not in r.text and "/sub/" not in r.text
    assert "0.8.0" in r.text and r.text.count("href=") == 1 and "furai://login" not in r.text
    # The action must keep its arrow in Android WebViews without a symbol font.
    action = r.text.split("<a href=", 1)[1].split("</a>", 1)[0]
    assert '<svg aria-hidden="true"' in action and "↗" not in action
    english = client.get("https://furai.cfd/android/open/" + path, headers={"Accept-Language": "en-US"}).text
    instructions = {
        "home": ("Сверьте код в @Furai_app", "Match the code in @Furai_app"),
        "servers": ("Выберите нужную страну", "Choose the country"),
        "traffic": ("данные этого телефона", "usage on this phone"),
        "diagnostics": ("кнопка «Задержка»", "Latency only measures"),
    }
    russian, translated = instructions[path.partition("?")[0]]
    assert russian in r.text and translated in english
    assert "0.8.0" in english and english.count("href=") == 1
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    if path == "diagnostics":
        assert "Проверка связи" in r.text and "только по нажатию" in r.text
        assert "Connection check" in client.get("https://furai.cfd/android/open/diagnostics").text


@pytest.mark.parametrize("path", ["logout", "login", "connect", "home?country=US", "servers?country=AA&country=NL",
                                  "diagnostics?country=JP", "diagnostics?token=TEST", "diagnostics?run=true",
                                  "servers?country=US%22", "servers?country=ab", "servers?country=ABCD", "home?secret=TEST"])
def test_browser_fallback_rejects_unknown_commands_and_query_data(client, furai, path):
    r = client.get("https://furai.cfd/android/open/" + path)
    assert r.status_code == 404 and "TEST" not in r.text and "intent://" not in r.text


def test_private_shop_responses_are_never_cached(client):
    for r in [client.get("/api/app/me", headers=tg(7301)), client.get("/api/app/me")]:
        assert r.headers.get("cache-control") == "no-store"


@pytest.mark.parametrize("order", ["DE-JP", "XK-FI-JP", "US-NL-FR-GB"])
def test_country_comparison_only_forwards_ordered_public_codes(client, furai, order):
    path = "compare?countries=" + order
    for lang, label in (("ru", "Сравнить страны"), ("en", "Compare countries")):
        response = client.get("https://furai.cfd/android/open/" + path, headers={"Accept-Language": lang})
        assert response.is_success
        assert label in response.text and "0.8.0" in response.text
        assert "<ul>" + "".join(f"<li>{c}</li>" for c in order.split("-")) + "</ul>" in response.text
        assert f'href="intent://open/{path}#Intent;scheme=furai;package=cfd.furai.vpn;end"' in response.text
        assert response.text.count("href=") == 1 and "/sub/" not in response.text
        assert "<script" not in response.text and response.headers["referrer-policy"] == "no-referrer"
    assert client.get("/android/open/" + path).status_code == 404


def test_country_comparison_rejects_other_actions_or_extra_data(client, furai):
    base = "https://furai.cfd/android/open/"
    for value in ("", "JP", "FR-FR", "DE-XX", "ZZ-US", "UK-CA", "de-JP", "GB-NL-FI-US-DE", "DE%2DJP",
                  "DE--JP", "DE,JP", "JP-CA&run=1", "DE-JP&countries=JP-DE", "JP-CA&token=TEST", "DE-JP/"):
        response = client.get(base + "compare?countries=" + value)
        assert response.status_code == 404
        assert "TEST" not in response.text and "intent://" not in response.text
    for path in ("compare", "compare?country=JP", "servers?countries=DE-JP", "home?countries=JP-DE"):
        assert client.get(base + path).status_code == 404
