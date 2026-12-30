"""The Home plugin of agentctl-core: the buttons of your Home Assistant.

`register` only declares things. It also runs in trial boots and in every command, so it writes
nothing, starts nothing and reaches nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentctl_core.kernel.contrib import (
    AssetBundle,
    CliCommand,
    Policy,
    RateCategory,
    Route,
    SettingsSchema,
    SseEvent,
    Worker,
)
from agentctl_core.kernel.lazy import lazy

__version__ = "0.1.0"

STATIC = Path(__file__).resolve().parent / "static"

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "url": {
            "type": "string",
            "default": "",
            "x-restart": True,
            "x-file-only": True,
            "description": "Address of your Home Assistant, e.g. http://homeassistant.local:8123",
        },
        "token_file": {
            "type": "string",
            "default": "",
            "x-restart": True,
            "x-file-only": True,
            "description": "File that holds a long-lived access token (one line, mode 600)",
        },
        "timeout_s": {
            "type": "number",
            "default": 6,
            "minimum": 1,
            "maximum": 30,
            "x-restart": True,
        },
        "poll_s": {
            "type": "number",
            "default": 15,
            "minimum": 0,
            "maximum": 3600,
            "x-restart": True,
        },
    },
}


def project_changed(event: Any) -> dict[str, int] | None:
    """What a browser learns of a change: a revision number and nothing about the home."""
    rev = event.data.get("rev")
    return {"rev": rev} if isinstance(rev, int) else None


def _routes() -> tuple[Route, ...]:
    read = Policy(role="owner", rate="home-read", own_rate=True)
    press = Policy(role="owner", human=True, rate="home", max_body=4096)
    handler = "actl_home.routes:"
    return (
        Route("GET", "/api/x/home/", lazy(handler + "listing"), read),
        Route("GET", "/api/x/home/states", lazy(handler + "states"), read),
        Route("POST", "/api/x/home/do", lazy(handler + "press"), press),
    )


class Contributor:
    id = "home"
    owner = "home"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        from actl_home.client import HomeClient
        from actl_home.ha import Settings

        client = HomeClient(
            settings=api.settings,
            store=api.store("catalogue"),
            bus=api.bus,
            log=api.log,
            clock=api.clock,
        )
        api.services.provide("home.client", client, version="1.0")
        add = api.points.contribute
        add("core.settings", SettingsSchema("home", "server", SCHEMA))
        for route in _routes():
            add("core.routes", route)
        add("core.rate_limits", RateCategory("home", 30))
        add("core.rate_limits", RateCategory("home-read", 120))
        command = CliCommand(
            "home",
            "home controls: lights, switches, scenes and scripts of your Home Assistant",
            "actl_home.cli:Command",
            inside_agent="allow",
        )
        add("core.cli", command)
        bundle = AssetBundle(
            "home", str(STATIC), entries=("entry.js",), surface="app", css=("home.css",)
        )
        add("core.assets", bundle)
        event = SseEvent("home.changed", scope="all", project=project_changed, role="owner")
        add("core.sse_events", event)
        poll_s = Settings.from_view(api.settings).poll_s
        if poll_s > 0:
            worker = Worker(
                "home.poll", run=lambda stop: client.refresh(), every=poll_s, when="watched"
            )
            add("core.workers", worker)


contributor = Contributor()
