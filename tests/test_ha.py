import os
import time

import pytest

from fake_ha import FakeHA
from orberad_home.errors import HomeError
from orberad_home.ha import (
    HomeAssistant,
    Settings,
    read_token,
    setup_of,
    token_shared,
)


@pytest.fixture
def fake():
    server = FakeHA()
    yield server
    server.close()


@pytest.fixture
def token_file(fake, tmp_path):
    return str(fake.write_token(tmp_path / "token"))


def client(url, token_file, **more):
    return HomeAssistant(Settings.from_view({"url": url, "token_file": token_file, **more}))


def test_settings_defaults_and_clamps():
    settings = Settings.from_view({})
    assert (settings.url, settings.url_problem, settings.timeout_s, settings.poll_s) == (
        "",
        "missing",
        6,
        15,
    )
    settings = Settings.from_view(
        {"url": "http://homeassistant.local:8123/", "timeout_s": 99, "poll_s": 1}
    )
    assert (settings.url, settings.url_problem) == ("http://homeassistant.local:8123", "")
    assert (settings.timeout_s, settings.poll_s) == (30, 5)
    assert Settings.from_view({"poll_s": 0}).poll_s == 0
    assert Settings.from_view({"timeout_s": 0}).timeout_s == 1


@pytest.mark.parametrize(
    "url",
    [
        "ftp://192.0.2.10",
        "homeassistant.local:8123",
        "http://",
        "http://user:pw@192.0.2.10",
        "http://192.0.2.10/?a=1",
        "http://192.0.2.10/#x",
        "http://192.0.2.10:port",
        "http://[::1",
        "http://192.0.2.10/a b",
        7,
    ],
)
def test_invalid_urls(url):
    settings = Settings.from_view({"url": url})
    assert (settings.url, settings.url_problem) == ("", "invalid")
    setup = setup_of(settings)
    assert setup["missing"] == ["url", "token_file"]
    assert "without user, query or fragment" in setup["text"]


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"", "empty"),
        (b"\n  \n", "empty"),
        (b"a" * 4097, "too large"),
        (b"one\ntwo\n", "not one line"),
        (b"has space\n", "bad characters"),
        (b"bell\x07\n", "bad characters"),
        (b"\xff\n", "bad characters"),
    ],
)
def test_token_reasons(tmp_path, content, reason):
    path = tmp_path / "token"
    path.write_bytes(content)
    assert read_token(str(path)) == (None, reason)
    setup = setup_of(Settings.from_view({"url": "http://192.0.2.10", "token_file": str(path)}))
    assert setup["missing"] == ["token_file"]
    assert "has space" not in setup["text"]


def test_token_files(tmp_path, monkeypatch):
    assert read_token("") == (None, "missing")
    assert read_token(str(tmp_path / "none")) == (None, "missing")
    assert read_token(str(tmp_path)) == (None, "unreadable")
    os.mkfifo(tmp_path / "pipe")
    assert read_token(str(tmp_path / "pipe")) == (None, "unreadable")
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "token").write_text("  abc \r\n\n", encoding="utf-8")
    assert read_token("~/token") == ("abc", "")
    (tmp_path / "token").chmod(0o600)
    assert not token_shared("~/token")
    (tmp_path / "token").chmod(0o640)
    assert token_shared("~/token")
    assert not token_shared(str(tmp_path / "none"))


def test_get_and_post(fake, token_file):
    ha = client(fake.url, token_file)
    ha.ping()
    assert any(row["entity_id"] == "light.example_lamp" for row in ha.get("/api/states"))
    ha.post("/api/services/switch/toggle", {"entity_id": "switch.example_plug"})
    assert fake.states["switch.example_plug"]["state"] == "on"
    with pytest.raises(ValueError):
        ha.get("/elsewhere")


def test_no_proxy(fake, token_file, monkeypatch):
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    client(fake.url, token_file).ping()
    assert fake.seen_auth == [f"Bearer {fake.token}"]


@pytest.mark.parametrize(
    ("fail", "code", "message"),
    [
        (
            "redirect",
            "ha_redirect",
            "home assistant redirected; set url to the address it redirects to",
        ),
        ("huge", "ha_bad_answer", "home assistant answered too much"),
        ("notjson", "ha_bad_answer", "home assistant sent no JSON"),
        ("auth", "ha_refused", "home assistant refused the token"),
        ("down", "ha_error", "home assistant answered 500"),
    ],
)
def test_failures(fake, token_file, fail, code, message):
    fake.fail = fail
    for call in (
        lambda ha: ha.get("/api/states"),
        lambda ha: ha.post("/api/services/switch/toggle", {}),
    ):
        with pytest.raises(HomeError) as caught:
            call(client(fake.url, token_file))
        assert (caught.value.code, caught.value.message) == (code, message)
    # nothing ever followed the redirect
    assert len(fake.seen_auth) == 2


def test_refused_connection(token_file):
    server = FakeHA()
    server.close()
    with pytest.raises(HomeError) as caught:
        client(server.url, token_file).ping()
    assert (caught.value.code, caught.value.message) == (
        "ha_unreachable",
        "home assistant unreachable",
    )


def test_slow(fake, token_file):
    fake.fail = "slow"
    started = time.monotonic()
    with pytest.raises(HomeError) as caught:
        client(fake.url, token_file, timeout_s=1).ping()
    assert caught.value.code == "ha_unreachable"
    assert time.monotonic() - started < 3


def test_not_configured(tmp_path):
    with pytest.raises(HomeError) as caught:
        client("http://192.0.2.10", str(tmp_path / "none")).ping()
    assert caught.value.code == "not_configured"
    assert caught.value.extra == {"missing": ["token_file"]}
