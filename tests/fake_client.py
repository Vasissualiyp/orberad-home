"""A stand-in for the `home.client` service with canned synthetic data.

`calls` records every method call as `(name, args)`; `fail[name]` makes a method raise.
"""

from __future__ import annotations

from typing import Any

from orberad_home.errors import HomeError


def _state(value: str, **attrs: Any) -> dict:
    return {"state": value, "attrs": attrs, "changed": None}


def _row(
    entry_id: str, group: str, label: str, kind: str, service: str | None, **more: Any
) -> dict:
    row = {
        "id": entry_id,
        "group": group,
        "label": label,
        "icon": None,
        "kind": kind,
        "service": service,
        "entity": None,
        "data": {},
        "adjust": None,
        "readonly": service is None,
        "hidden": False,
        "state": None,
    }
    row.update(more)
    return row


def _rows() -> list[dict]:
    return [
        _row(
            "living-room.lamp",
            "Living room",
            "Example lamp",
            "light",
            "light.toggle",
            entity="light.example_lamp",
            adjust={"brightness": [1, 255], "color_temp_kelvin": [2000, 6500], "hs_color": True},
        ),
        _row("kitchen.plug", "Kitchen", "Plug", "switch", "switch.toggle", entity="switch.plug"),
        _row(
            "kitchen.temperature",
            "Kitchen",
            "Temperature",
            "sensor",
            None,
            entity="sensor.temperature",
        ),
        _row("kitchen.bell", "Kitchen", "Bell", "command", "rest_command.bell"),
        _row(
            "attic.old",
            "Attic",
            "Old lamp",
            "light",
            "light.toggle",
            entity="light.old",
            hidden=True,
        ),
    ]


STATES = {
    "light.example_lamp": _state("on", brightness=128, color_temp_kelvin=4000),
    "switch.plug": _state("off"),
    "sensor.temperature": _state("21.5", unit_of_measurement="°C"),
}

SETUP = {"missing": ["url", "token_file"], "text": "Set url and token_file in [plugins.home]."}


class FakeCatalogue:
    def __init__(self, client: FakeClient) -> None:
        self.client = client
        self.planned = {
            "rev": 7,
            "replace": False,
            "add": ["kitchen.kettle"],
            "change": ["living-room.lamp"],
            "remove": [],
            "same": 3,
            "skipped": [{"where": "entry kitchen.bad", "why": "unknown field foo"}],
            "result": {"groups": [], "entries": []},
        }

    def plan(self, incoming: dict, *, replace: bool = False) -> dict:
        self.client.record("plan", incoming=incoming, replace=replace)
        return {**self.planned, "replace": replace}

    def apply(self, plan: dict) -> dict:
        self.client.record("apply", plan=plan)
        return {**plan, "rev": plan["rev"] + 1}

    def remove(self, ids: list[str]) -> list[str]:
        self.client.record("remove", ids=list(ids))
        return list(ids)

    def hide(self, ids: list[str], hidden: bool = True) -> list[str]:
        self.client.record("hide", ids=list(ids), hidden=hidden)
        return list(ids)

    def edit(self, entry_id: str, **changes: Any) -> dict:
        self.client.record("edit", entry_id=entry_id, **changes)
        entry = self.client.find(entry_id)
        entry.update({k: v for k, v in changes.items() if v is not None})
        return {k: v for k, v in entry.items() if k not in ("state", "readonly")}

    def export(self) -> dict:
        self.client.record("export")
        return {"format": "orberad-home", "version": 1, "groups": ["Küche"], "entries": []}


class FakeClient:
    version = "1.0"

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail: dict[str, Exception] = {}
        self.rows = _rows()
        self.missing: dict | None = None
        self.ok = True
        self.status_answer: dict = {
            "configured": True,
            "setup": None,
            "url": "ok",
            "token": "ok",
            "token_file": "~/token",
            "token_shared": False,
            "reachable": True,
            "error": None,
            "entries": 4,
            "hidden": 1,
        }
        self.catalogue = FakeCatalogue(self)

    def record(self, name: str, **args: Any) -> None:
        self.calls.append((name, args))
        if name in self.fail:
            raise self.fail[name]

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def find(self, entry_id: str) -> dict:
        for row in self.rows:
            if row["id"] == entry_id and not row["hidden"]:
                return dict(row)
        raise HomeError("not_found", "no such entry")

    def setup(self) -> dict | None:
        self.record("setup")
        return self.missing

    def listing(self, *, force: bool = False, include_hidden: bool = False) -> dict:
        self.record("listing", force=force, include_hidden=include_hidden)
        configured = self.missing is None
        rows = [dict(row) for row in self.rows if include_hidden or not row["hidden"]]
        if configured and self.ok:
            for row in rows:
                row["state"] = STATES.get(row["entity"])
        return {
            "configured": configured,
            "setup": self.missing,
            "ok": configured and self.ok,
            "error": "home assistant unreachable" if configured and not self.ok else None,
            "rev": 2,
            "groups": ["Living room", "Kitchen"],
            "entries": rows,
        }

    def entry(self, entry_id: str) -> dict:
        self.record("entry", entry_id=entry_id)
        return self.find(entry_id)

    def states(self, *, force: bool = False) -> dict:
        self.record("states", force=force)
        return {
            "ok": self.ok,
            "error": None if self.ok else "home assistant unreachable",
            "rev": 2,
            "states": dict(STATES),
        }

    def check(self, entry_id: str, **values: Any) -> dict:
        self.record("check", entry_id=entry_id, **values)
        row = self.find(entry_id)
        if row["service"] is None:
            raise HomeError("read_only", "this entry only shows a state")
        brightness = values.get("brightness")
        if brightness is not None and not 1 <= brightness <= 255:
            raise HomeError("bad_request", "brightness is out of range")
        service = row["service"]
        if service == "light.toggle" and any(v is not None for v in values.values()):
            service = "light.turn_on"
        return {"id": entry_id, "label": row["label"], "service": service, "entity": row["entity"]}

    def do(self, entry_id: str, *, actor: Any, **values: Any) -> dict:
        self.record("do", entry_id=entry_id, actor=actor, **values)
        row = self.find(entry_id)
        return {
            "ok": True,
            "id": entry_id,
            "entity": row["entity"],
            "service": row["service"],
            "state": STATES.get(row["entity"]),
            "rev": 3,
        }

    def refresh(self) -> list[str]:
        self.record("refresh")
        return []

    def discover(self, domains: list[str]) -> dict:
        self.record("discover", domains=list(domains))
        return {"groups": ["Lights"], "entries": [], "skipped": [], "patches": None}

    def status(self) -> dict:
        self.record("status")
        return dict(self.status_answer)
