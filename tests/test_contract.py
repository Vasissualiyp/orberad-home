"""Core boots the plugin and finds exactly what it declares, and nothing of it without it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentctl_core.kernel.boot import Booted
from agentctl_core.kernel.contrib import Policy
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import plugins

TREE = Path(__file__).resolve().parent.parent


def booted(settings: str = "", *, tree: bool = True) -> Booted:
    """Core with the plugin named in `[plugins] paths`, and `settings` as config.toml."""
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(settings, encoding="utf-8")
    return plugins.boot_with([TREE] if tree else [], home=paths.config_dir.parent)


def statuses(found: Booted) -> dict[str, str]:
    return {entry.id: entry.status for entry in found.report}


def of_home(found: Booted, point: str, key: str = "id") -> list[str]:
    keys = [getattr(item, key) for item in found.points.items(point)]
    return [k for k in keys if found.points.owner_of(point, k) == "home"]


def routes(found: Booted) -> dict[tuple[str, str], Policy]:
    return {
        (r.method, r.path): r.policy
        for r in found.points.items("core.routes")
        if r.path.startswith(("/api/x/home/", "/x/home/"))
    }


def workers(found: Booted) -> list[Any]:
    return [w for w in found.points.items("core.workers") if w.id.startswith("home.")]


def test_core_finds_nothing_wrong_with_it() -> None:
    assert plugins.contract(TREE) == []


def test_the_plugin_boots_with_its_routes_and_service() -> None:
    found = booted()
    assert statuses(found)["home"] == "ok"
    read = Policy(role="owner", rate="home-read", own_rate=True)
    assert routes(found) == {
        ("GET", "/api/x/home/"): read,
        ("GET", "/api/x/home/states"): read,
        ("POST", "/api/x/home/do"): Policy(role="owner", human=True, rate="home", max_body=4096),
    }
    assert found.services.require("home.client", ">=1,<2").version == "1.0"
    assert found.services.version("home.client") == "1.0"


def test_the_command_page_settings_event_and_rates_are_declared() -> None:
    found = booted()
    points = found.points.items
    (command,) = [c for c in points("core.cli") if c.name == "home"]
    assert (command.target, command.inside_agent) == ("actl_home.cli:Command", "allow")
    (bundle,) = [a for a in points("core.assets") if a.owner == "home"]
    assert bundle.surface == "app"
    for name in (*bundle.entries, *bundle.css):
        assert (Path(bundle.directory) / name).is_file()
    (settings,) = [s for s in points("core.settings") if s.owner == "home"]
    assert settings.scope == "server"
    assert set(settings.schema["properties"]) == {"url", "token_file", "timeout_s", "poll_s"}
    (event,) = [e for e in points("core.sse_events") if e.name.startswith("home.")]
    assert (event.name, event.role) == ("home.changed", "owner")
    file_only = {n for n, rule in settings.schema["properties"].items() if rule.get("x-file-only")}
    assert file_only == {"url", "token_file"}
    rates = {r.name: r.per_minute for r in points("core.rate_limits")}
    assert (rates["home"], rates["home-read"]) == (30, 120)


def test_an_agent_gets_no_way_to_press() -> None:
    found = booted()
    assert of_home(found, "core.mcp_tools", "name") == []
    assert of_home(found, "core.agent_actions") == []


def test_the_poll_runs_only_while_watched_and_can_be_turned_off() -> None:
    (worker,) = workers(booted())
    assert (worker.every, worker.when) == (15.0, "watched")
    assert workers(booted("[plugins.home]\npoll_s = 0\n")) == []


def test_booting_writes_nothing_of_the_plugin() -> None:
    booted()
    assert not (Paths.from_env().state_dir / "plugins" / "home").exists()


def test_without_the_plugin_nothing_of_it_is_there() -> None:
    found = booted(tree=False)
    assert "home" not in statuses(found)
    assert routes(found) == {}
    assert found.services.get("home.client") is None
    assert workers(found) == []
    assert not [c for c in found.points.items("core.cli") if c.name == "home"]


def test_a_disabled_plugin_is_not_loaded() -> None:
    found = booted('[plugins]\ndisabled = ["home"]\n')
    assert "home" not in statuses(found)
    assert routes(found) == {}
    assert found.services.get("home.client") is None


def test_the_event_tells_a_browser_only_the_revision() -> None:
    from actl_home import project_changed

    event = type("E", (), {"data": {"rev": 3, "entities": ["light.example_lamp"]}})
    assert project_changed(event) == {"rev": 3}
    assert project_changed(type("E", (), {"data": {}})) is None
