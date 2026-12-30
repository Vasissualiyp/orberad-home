from __future__ import annotations

import json

import pytest
from orberad.agents import rails
from orberad.cli import main
from orberad.kernel import config
from orberad.kernel.boot import boot
from orberad.kernel.contrib import CliCommand
from orberad.kernel.corepoints import CorePoints
from orberad.kernel.paths import Paths

from fake_client import SETUP, FakeClient
from orberad_home import importers as importers_module
from orberad_home.errors import CODES, HomeError

AGENT = "claude-0a1b2c3d4e5f"


class _Home:
    id = "home"
    owner = "home"

    def __init__(self, client: FakeClient) -> None:
        self.client = client

    def register(self, api) -> None:
        api.services.provide("home.client", self.client, version="1.0")
        command = CliCommand(
            "home", "home controls", "orberad_home.cli:Command", inside_agent="allow"
        )
        api.points.contribute("core.cli", command)


@pytest.fixture
def client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def settings() -> dict:
    return {}


@pytest.fixture
def orberad(client, settings, isolated, monkeypatch, capsys):
    """Run `orberad home ...` as a person; returns (exit status, stdout, stderr)."""
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    paths = Paths.from_env()
    paths.ensure()
    booted = boot(
        [CorePoints(), _Home(client)], paths=paths, config=config.Config(settings), surface="cli"
    )

    def run(*argv: str):
        status = main.run(["home", *argv], booted)
        found = capsys.readouterr()
        return status, found.out, found.err

    yield run
    booted.bus.close()


@pytest.fixture
def importers(monkeypatch) -> list:
    """Replace the file reader, and record what it was asked for."""
    asked: list = []

    def read_file(path, *, skip_pages=()):
        asked.append((path, list(skip_pages)))
        return {"groups": [], "entries": [], "skipped": [], "patches": None}

    monkeypatch.setattr(importers_module, "read_file", read_file)
    return asked


def error(err: str) -> dict:
    return json.loads(err)


@pytest.mark.parametrize("argv", [(), ("ls",)])
def test_ls_lists_entries_by_group(orberad, client, argv):
    status, out, _ = orberad(*argv)
    assert status == 0
    lines = out.splitlines()
    assert lines[0] == "Living room"
    assert lines[1].split()[:3] == ["living-room.lamp", "Example", "lamp"]
    assert "on (bri 50%, 4000 K)" in lines[1]
    assert lines[2] == "Kitchen"
    assert "read-only" in out
    assert "21.5 °C" in out
    assert "attic.old" not in out


@pytest.mark.parametrize("argv", [("ls", "--all"), ("--all",), ("--all", "ls")])
def test_ls_all_shows_hidden_entries(orberad, argv):
    status, out, _ = orberad(*argv)
    assert status == 0
    assert "Attic" in out
    assert "(hidden)" in out


def test_ls_says_why_there_are_no_states(orberad, client):
    client.ok = False
    _, out, _ = orberad("ls")
    assert out.splitlines()[0] == "(no live states: home assistant unreachable)"


def test_ls_puts_the_setup_text_first_when_not_configured(orberad, client):
    client.missing = SETUP
    status, out, _ = orberad("ls")
    assert status == 0
    assert out.splitlines()[0] == SETUP["text"]
    assert "living-room.lamp" in out


def test_ls_json_is_the_listing(orberad):
    status, out, _ = orberad("ls", "--json")
    assert status == 0
    listing = json.loads(out)
    assert listing["configured"] is True
    assert listing["entries"][0]["id"] == "living-room.lamp"


def test_printed_text_holds_no_control_characters(orberad, client):
    client.rows[0]["label"] = "Lamp\x1b[31m\x07"
    _, out, _ = orberad("ls")
    assert "\x1b" not in out
    assert "\x07" not in out


def test_show(orberad):
    status, out, _ = orberad("show", "living-room.lamp")
    assert status == 0
    assert out.splitlines() == [
        "id: living-room.lamp",
        "label: Example lamp",
        "group: Living room",
        "kind: light",
        "service: light.toggle",
        "entity: light.example_lamp",
        "adjust: brightness 1-255, color_temp_kelvin 2000-6500, hs_color",
    ]
    _, out, _ = orberad("show", "living-room.lamp", "--json")
    assert json.loads(out)["entity"] == "light.example_lamp"


def test_state_of_all_and_of_one(orberad, client):
    status, out, _ = orberad("state")
    assert status == 0
    assert "light.example_lamp  on (bri 50%, 4000 K)" in out
    assert "kitchen.bell" not in out
    assert ("states", {"force": True}) in client.calls
    _, out, _ = orberad("state", "kitchen.plug")
    assert out == "kitchen.plug  switch.plug  off\n"
    _, out, _ = orberad("state", "kitchen.bell")
    assert out == "kitchen.bell  -  -\n"
    _, out, _ = orberad("state", "kitchen.plug", "--json")
    assert json.loads(out) == {
        "id": "kitchen.plug",
        "entity": "switch.plug",
        "state": {"state": "off", "attrs": {}, "changed": None},
        "ok": True,
        "error": None,
    }
    _, out, _ = orberad("state", "--json")
    assert set(json.loads(out)) == {"ok", "error", "rev", "states"}


def test_do_without_yes_presses_nothing(orberad, client):
    status, out, err = orberad("do", "kitchen.plug", "--json")
    assert (status, out) == (3, "")
    assert error(err)["code"] == "confirm_required"
    assert error(err)["error"] == "would press Plug (switch.toggle on switch.plug): add --yes"
    assert "do" not in client.names()


def test_do_refuses_a_bad_value_before_asking_for_yes(orberad, client):
    status, _, err = orberad("do", "living-room.lamp", "--brightness", "300", "--json")
    assert status == CODES["bad_request"][1]
    assert error(err)["code"] == "bad_request"
    assert "do" not in client.names()


def test_do_wants_hue_and_saturation_together(orberad, client):
    status, _, err = orberad("do", "living-room.lamp", "--hue", "10", "--yes")
    assert status == 2
    assert err == "orberad: give --hue and --saturation together\n"
    assert client.calls == []


def test_do_presses_with_the_values(orberad, client):
    status, out, _ = orberad(
        "do",
        "living-room.lamp",
        "--brightness",
        "200",
        "--hue",
        "10",
        "--saturation",
        "50",
        "--yes",
    )
    assert status == 0
    assert out == "ok: Example lamp (light.toggle)  on (bri 50%, 4000 K)\n"
    name, args = client.calls[-1]
    assert name == "do"
    assert args["actor"].human is True
    assert args["actor"].agent is None
    assert args["brightness"] == 200
    assert args["hs_color"] == [10.0, 50.0]
    assert args["color_temp_kelvin"] is None
    _, out, _ = orberad("do", "kitchen.plug", "--yes", "--json")
    assert json.loads(out)["id"] == "kitchen.plug"


def test_do_when_not_configured(orberad, client):
    client.missing = SETUP
    status, _, err = orberad("do", "kitchen.plug", "--yes", "--json")
    assert status == 2
    assert error(err)["code"] == "not_configured"
    assert error(err)["missing"] == ["url", "token_file"]
    assert "do" not in client.names()


@pytest.mark.parametrize("values", [(), ("--brightness", "300")])
def test_do_when_not_configured_says_so_before_anything_else(orberad, client, values):
    client.missing = SETUP
    status, _, err = orberad("do", "kitchen.plug", *values, "--json")
    assert (status, error(err)["code"]) == (2, "not_configured")
    assert "check" not in client.names()


@pytest.mark.parametrize(
    "argv",
    [
        ("do", "kitchen.plug", "--yes"),
        ("import", "catalogue.json", "--yes"),
        ("discover", "--yes"),
        ("remove", "kitchen.plug"),
        ("hide", "kitchen.plug"),
        ("edit", "kitchen.plug", "--label", "x"),
    ],
)
def test_an_agent_cannot_press_or_change(orberad, client, importers, monkeypatch, argv):
    monkeypatch.setenv("ORBERAD_AGENT", AGENT)
    status, out, err = orberad(*argv, "--json")
    assert (status, out) == (3, "")
    assert error(err)["code"] == "inside_agent"
    assert client.calls == []
    assert importers == []


@pytest.mark.parametrize(
    "argv",
    [("ls",), ("show", "kitchen.plug"), ("state",), ("status",), ("export",)],
)
def test_an_agent_can_read(orberad, monkeypatch, argv):
    monkeypatch.setenv("ORBERAD_AGENT", AGENT)
    status, out, _ = orberad(*argv)
    assert status == 0
    assert out


def test_status_text_and_exit_codes(orberad, client):
    status, out, _ = orberad("status")
    assert status == 0
    assert out.splitlines() == [
        "url: ok",
        "token file: ok",
        "Home Assistant: reachable",
        "catalogue: 4 entries (1 hidden)",
    ]
    client.status_answer.update(reachable=False, error="home assistant refused the token")
    status, out, _ = orberad("status")
    assert status == 1
    assert "Home Assistant: home assistant refused the token" in out
    client.status_answer.update(
        configured=False, setup=SETUP, url="missing", token="missing", reachable=None, error=None
    )
    status, out, _ = orberad("status")
    assert status == 2
    assert "url: missing" in out
    assert "token file: missing" in out
    assert "Home Assistant: not checked" in out
    assert SETUP["text"] in out
    status, out, _ = orberad("status", "--json")
    assert status == 2
    assert json.loads(out)["token"] == "missing"


def test_status_tells_an_unusable_url_apart(orberad, client):
    text = "url must be http:// or https:// with a host, without user, query or fragment"
    setup = {"missing": ["url"], "text": text}
    client.status_answer.update(configured=False, setup=setup, url="invalid", reachable=None)
    _, out, _ = orberad("status")
    assert "url: invalid" in out


def test_status_warns_about_a_shared_token_file(orberad, client):
    client.status_answer["token_shared"] = True
    status, out, _ = orberad("status")
    assert status == 0
    assert "warning: token file is readable by others: chmod 600 ~/token" in out


@pytest.mark.parametrize(("yes", "written"), [((), False), (("--yes",), True)])
def test_import_previews_then_writes(orberad, client, importers, yes, written):
    argv = ("import", "deck.yaml", "--skip-page", "Deck", "--skip-page", "Other", "--replace")
    status, out, _ = orberad(*argv, *yes)
    assert status == 0
    assert importers == [("deck.yaml", ["Deck", "Other"])]
    assert client.calls[0][1]["replace"] is True
    assert ("apply" in client.names()) is written
    lines = out.splitlines()
    assert lines[0] == "1 to add, 1 to change, 0 to remove, 3 unchanged, 1 skipped"
    assert "  kitchen.kettle" in lines
    assert "  entry kitchen.bad: unknown field foo" in lines
    assert lines[-1] == ("written (catalogue rev 8)" if written else "nothing written: add --yes")
    _, out, _ = orberad(*argv, *yes, "--json")
    data = json.loads(out)
    assert data["written"] is written
    assert "result" not in data


def test_long_id_lists_are_cut(orberad, client, importers):
    client.catalogue.planned["add"] = [f"kitchen.p{n}" for n in range(23)]
    _, out, _ = orberad("import", "a.json")
    assert "  kitchen.p19" in out
    assert "kitchen.p20" not in out
    assert "  ... and 3 more" in out


def test_discover(orberad, client):
    status, out, _ = orberad("discover")
    assert status == 0
    assert client.calls[0] == ("discover", {"domains": ["light", "switch", "scene", "script"]})
    assert "apply" not in client.names()
    assert out.endswith("nothing written: add --yes\n")
    _, out, _ = orberad("discover", "--domains", "light, sensor", "--yes", "--json")
    assert ("discover", {"domains": ["light", "sensor"]}) in client.calls
    assert json.loads(out)["written"] is True


def test_export(orberad, client, tmp_path):
    _, out, _ = orberad("export")
    assert json.loads(out)["format"] == "orberad-home"
    assert "Küche" in out
    _, out, _ = orberad("export", "--json")
    assert out.count("\n") == 1
    target = tmp_path / "home.json"
    status, out, _ = orberad("export", "-o", str(target), "--json")
    assert (status, json.loads(out)) == (0, {"written": str(target)})
    target.write_text("keep", encoding="utf-8")
    status, _, err = orberad("export", "-o", str(target))
    assert status == 2
    assert err == f"orberad: {target} exists: add --force\n"
    assert target.read_text(encoding="utf-8") == "keep"
    status, out, _ = orberad("export", "-o", str(target), "--force")
    assert (status, out) == (0, f"written: {target}\n")
    assert json.loads(target.read_text(encoding="utf-8"))["version"] == 1
    status, _, err = orberad("export", "-o", str(tmp_path / "no" / "x.json"), "--json")
    assert (status, error(err)["code"]) == (2, "bad_file")


def test_remove_hide_and_edit(orberad, client):
    _, out, _ = orberad("remove", "kitchen.plug", "kitchen.bell")
    assert out == "removed: kitchen.plug kitchen.bell\n"
    _, out, _ = orberad("hide", "kitchen.plug")
    assert out == "hidden: kitchen.plug\n"
    _, out, _ = orberad("hide", "kitchen.plug", "--off", "--json")
    assert json.loads(out) == {"shown": ["kitchen.plug"]}
    assert client.calls[-1] == ("hide", {"ids": ["kitchen.plug"], "hidden": False})
    _, out, _ = orberad("edit", "kitchen.plug", "--label", "Kettle", "--icon", "")
    assert out.split() == ["kitchen.plug", "Kettle", "switch.toggle"]
    assert client.calls[-1][1] == {
        "entry_id": "kitchen.plug",
        "label": "Kettle",
        "icon": "",
        "group": None,
    }
    _, out, _ = orberad("edit", "kitchen.plug", "--group", "Attic", "--json")
    assert json.loads(out)["entry"]["group"] == "Attic"


@pytest.mark.parametrize("code", sorted(CODES))
def test_errors_exit_with_their_own_status(orberad, client, code):
    client.fail["discover"] = HomeError(code, "fixed text")
    status, _, err = orberad("discover", "--json")
    assert status == CODES[code][1]
    assert error(err) == {"error": "fixed text", "code": code}
