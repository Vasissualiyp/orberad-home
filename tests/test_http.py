"""The routes of a real server, with the made-up Home Assistant behind them."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from orberad.kernel.paths import Paths
from orberad.testing import plugins, web

from fake_ha import EXAMPLE, FakeHA

ROOT = Path(__file__).resolve().parent.parent


def environment(**more: str) -> dict[str, str]:
    return {**os.environ, "ORBERAD_LOG": "debug", **more}


def orberad(*argv: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """The command line as a person types it, even when the tests run inside an agent."""
    return subprocess.run(
        [sys.executable, "-P", "-c", web.PERSON, *argv],
        env=env or environment(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@dataclass
class Home:
    fake: FakeHA
    server: web.ServerProcess
    owner: web.HttpSession
    bodies: list[bytes]

    def get(self, path: str, who: web.HttpSession | None = None) -> web.Reply:
        reply = (who or self.owner).get(path)
        self.bodies.append(reply.body)
        return reply

    def press(self, who: web.HttpSession | None = None, **body: Any) -> web.Reply:
        reply = (who or self.owner).post("/api/x/home/do", body)
        self.bodies.append(reply.body)
        return reply

    def save(self, values: dict[str, Any]) -> web.Reply:
        body = {"owner": "home", "values": values, "via": "click"}
        reply = self.owner.post("/api/settings", body)
        self.bodies.append(reply.body)
        return reply


@contextmanager
def running(tmp_path: Path, fake: FakeHA, *, configured: bool = True) -> Iterator[Home]:
    paths = Paths.from_env()
    paths.ensure()
    plugins.home_with(ROOT, paths.config_dir.parent)
    if configured:
        token = fake.write_token(tmp_path / "secrets" / "token")
        settings = f'url = "{fake.url}"\ntoken_file = "{token}"\n'
        paths.config_file.write_text("[plugins.home]\n" + settings)
        catalogue = tmp_path / "example.json"
        catalogue.write_text(json.dumps(EXAMPLE))
        done = orberad("home", "import", str(catalogue), "--yes")
        assert done.returncode == 0, done.stdout + done.stderr
    with web.ServerProcess(env=environment()) as server:
        yield Home(fake, server, web.pair(server.url, server.pair_link), [])


@pytest.fixture
def fake() -> Iterator[FakeHA]:
    made = FakeHA()
    yield made
    made.close()


def state_of(listing: dict[str, Any], entry_id: str) -> str:
    (row,) = [row for row in listing["entries"] if row["id"] == entry_id]
    return row["state"]["state"]


def audit_lines() -> list[dict[str, Any]]:
    text = (Paths.from_env().auth_dir / "audit.jsonl").read_text()
    return [json.loads(line) for line in text.splitlines()]


def assert_secret_kept(home: Home) -> None:
    token = home.fake.token.encode()
    assert not any(token in body for body in home.bodies)
    assert home.fake.token not in (Paths.from_env().auth_dir / "audit.jsonl").read_text()
    assert home.fake.token not in home.server.logs


def test_a_press_reaches_home_assistant_and_the_listing(tmp_path: Path, fake: FakeHA) -> None:
    with running(tmp_path, fake) as home:
        listing = home.get("/api/x/home/").json()
        assert (listing["configured"], listing["ok"]) == (True, True)
        assert state_of(listing, "kitchen.plug") == "off"

        refused = home.press(id="kitchen.plug")
        assert (refused.status, refused.json()["code"]) == (403, "human_only")
        assert fake.calls == []

        reply = home.press(id="kitchen.plug", via="click")
        assert reply.status == 200, reply.body
        assert reply.json()["service"] == "switch.toggle"
        assert fake.calls == [
            {"domain": "switch", "service": "toggle", "data": {"entity_id": "switch.example_plug"}}
        ]
        assert state_of(home.get("/api/x/home/").json(), "kitchen.plug") == "on"
        assert home.get("/api/x/home/states").json()["states"]["switch.example_plug"]
        assert_secret_kept(home)


def test_the_audit_line_names_the_entry_and_no_value(tmp_path: Path, fake: FakeHA) -> None:
    with running(tmp_path, fake) as home:
        assert home.press(id="living-room.lamp", brightness=201, via="click").status == 200
        (line,) = [line for line in audit_lines() if line["action"] == "home.do"]
        assert (line["target"], line["result"]) == ("living-room.lamp", "ok")
        assert line["args"] == {"entity": "light.example_lamp"}
        assert "201" not in json.dumps({k: v for k, v in line.items() if k != "ts"})
        assert_secret_kept(home)


def test_a_viewer_device_is_refused_everywhere(tmp_path: Path, fake: FakeHA) -> None:
    with running(tmp_path, fake) as home:
        made = home.owner.post("/api/pair", {"via": "click", "viewer": True})
        viewer = web.pair(home.server.url, made.json()["link"])
        answers = [
            home.get("/api/x/home/", viewer),
            home.get("/api/x/home/states", viewer),
            home.press(viewer, id="kitchen.plug", via="click"),
        ]
        assert [(a.status, a.json()["code"]) for a in answers] == [(403, "viewer")] * 3
        assert fake.calls == []


def test_the_web_cannot_change_where_the_token_goes(tmp_path: Path, fake: FakeHA) -> None:
    with running(tmp_path, fake) as home:
        schemas = home.get("/api/settings/schema").json()["schemas"]
        (mine,) = [s for s in schemas if s["owner"] == "home"]
        marked = {n for n, rule in mine["schema"]["properties"].items() if rule.get("x-file-only")}
        assert marked == {"url", "token_file"}
        before = home.get("/api/settings").json()["values"]["home"]
        assert before["url"] == fake.url
        for name, value in (("url", "http://192.0.2.10"), ("token_file", "/etc/hostname")):
            reply = home.save({name: value})
            assert (reply.status, reply.json()["code"]) == (400, "bad_request")
            assert reply.json()["error"] == f"{name} can only be changed in the config file"
        assert home.get("/api/settings").json()["values"]["home"] == before
        assert home.save({"poll_s": 30}).status == 200
        assert home.get("/api/settings").json()["values"]["home"]["poll_s"] == 30
        assert_secret_kept(home)


def test_presses_are_limited_per_minute(tmp_path: Path, fake: FakeHA) -> None:
    with running(tmp_path, fake) as home:
        # 30 at once, then the allowance refills by one every 2 s while the presses run
        started = time.monotonic()
        statuses = [home.press(id="kitchen.plug", via="click").status for _ in range(45)]
        refilled = (time.monotonic() - started) / 2
        assert statuses[:30] == [200] * 30
        assert 429 in statuses[30:]
        assert statuses.count(200) <= 30 + int(refilled) + 1
        assert len(fake.calls) == statuses.count(200)


def test_without_setup_it_says_so(tmp_path: Path, fake: FakeHA) -> None:
    with running(tmp_path, fake, configured=False) as home:
        listing = home.get("/api/x/home/").json()
        assert listing["configured"] is False
        assert listing["setup"]["missing"] == ["url", "token_file"]
        for reply in (
            home.get("/api/x/home/states"),
            home.press(id="kitchen.plug", via="click"),
        ):
            assert (reply.status, reply.json()["code"]) == (503, "not_configured")
        assert fake.seen_auth == []


def test_the_browser_event_reaches_owners_with_only_a_revision(
    tmp_path: Path, fake: FakeHA
) -> None:
    with running(tmp_path, fake) as home:
        made = home.owner.post("/api/pair", {"via": "click", "viewer": True})
        viewer = web.pair(home.server.url, made.json()["link"])
        watching = viewer.stream("/api/events", timeout=40)
        stream = home.owner.stream("/api/events", timeout=40)
        try:
            assert home.press(id="kitchen.plug", via="click").status == 200
            assert set(_data_of(stream, b"event: x.home.changed")) == {"rev"}
            # the viewer's stream holds everything sent before its next keepalive
            seen = _until(watching, b": keepalive")
            assert b"event: hello" in seen
            assert not [line for line in seen if b"x.home." in line]
        finally:
            stream.connection.close()
            watching.connection.close()


def _until(stream: Any, last: bytes) -> list[bytes]:
    lines: list[bytes] = []
    for _ in range(2000):
        lines.append(stream.readline().rstrip())
        if lines[-1] == last:
            return lines
    raise AssertionError(f"no {last!r} in the stream")


def _data_of(stream: Any, event: bytes) -> dict[str, Any]:
    _until(stream, event)
    for line in _until(stream, b""):
        if line.startswith(b"data: "):
            return json.loads(line[6:])
    raise AssertionError(f"{event!r} carries no data")


def test_the_command_presses_for_a_person_only(tmp_path: Path, fake: FakeHA) -> None:
    with running(tmp_path, fake):
        inside = orberad(
            "home", "do", "kitchen.plug", "--yes", "--json",
            env=environment(ORBERAD_AGENT="claude-0a1b2c3d4e5f"),
        )  # fmt: skip
        assert inside.returncode == 3, inside.stdout + inside.stderr
        assert json.loads(inside.stderr.splitlines()[-1])["code"] == "inside_agent"
        assert fake.calls == []
        person = orberad("home", "do", "kitchen.plug", "--yes")
        assert person.returncode == 0, person.stdout + person.stderr
        assert [call["service"] for call in fake.calls] == ["toggle"]
        assert fake.token not in person.stdout + person.stderr
