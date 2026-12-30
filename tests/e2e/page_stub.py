"""A stand-in for the plugin's routes, with canned data, for the browser tests of the page only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentctl_core.kernel.bus import Event
from agentctl_core.kernel.contrib import AssetBundle, Policy, Route, SseEvent
from agentctl_core.web.http import HttpError, Request

STATIC = Path(__file__).resolve().parents[2] / "src" / "actl_home" / "static"
GROUPS = ["Living room", "Kitchen", "Scenes", "Sensors"]
ALL = {"brightness": [1, 255], "color_temp_kelvin": [2000, 6500], "hs_color": True}

# id, group, label, kind, service, entity, data, adjust
ENTRIES = (
    ("living-room.lamp", 0, "Lamp", "light", "light.toggle", "light.example_lamp", {}, ALL),
    ("living-room.warm", 0, "Warm", "light", "light.turn_on", "light.example_lamp",
     {"color_temp_kelvin": 2700}, {"brightness": [1, 255], "color_temp_kelvin": [2000, 6500]}),
    ("living-room.teal", 0, "Teal", "light", "light.turn_on", "light.example_lamp",
     {"rgb_color": [40, 170, 160]}, {"brightness": [1, 255], "hs_color": True}),
    ("living-room.lamp-off", 0, "Lamp off", "light", "light.turn_off", "light.example_lamp",
     {}, None),
    ("living-room.reading", 0, "Reading light", "light", "light.toggle", "light.reading_light",
     {}, None),
    ("kitchen.plug", 1, "Plug", "switch", "switch.toggle", "switch.example_plug", {}, None),
    ("kitchen.guests", 1, "Guest mode", "input_boolean", "input_boolean.toggle",
     "input_boolean.guest_mode", {}, None),
    ("scenes.evening", 2, "Evening", "scene", "scene.turn_on", "scene.evening", {}, None),
    ("scenes.good-night", 2, "Good night", "script", "script.turn_on",
     "binary_sensor.front_door", {}, None),
    ("scenes.porch", 2, "Porch light", "automation", "automation.trigger",
     "automation.porch_light", {}, None),
    ("scenes.doorbell-test", 2, "Doorbell test", "command", "rest_command.doorbell_test", None,
     {}, None),
    ("sensors.temperature", 3, "Temperature", "sensor", None, "sensor.living_room_temperature",
     {}, None),
    ("sensors.front-door", 3, "Front door", "sensor", None, "binary_sensor.front_door", {}, None),
)  # fmt: skip


def state(value: str, **attrs: Any) -> dict[str, Any]:
    return {"state": value, "attrs": attrs, "changed": None}


class Stub:
    def __init__(self) -> None:
        self.mode = "entries"
        self.fail_do = False
        self.rev = 0
        self.calls: list[dict[str, Any]] = []
        self.states = {
            "light.example_lamp": state("on", brightness=128, color_temp_kelvin=4000),
            "light.reading_light": state("off"),
            "switch.example_plug": state("off"),
            "input_boolean.guest_mode": state("off"),
            "scene.evening": state("2026-01-01T18:00:00+00:00"),
            "automation.porch_light": state("on"),
            "sensor.living_room_temperature": state("21.5", unit_of_measurement="°C"),
            "binary_sensor.front_door": state("off"),
        }

    def rows(self, live: bool) -> list[dict[str, Any]]:
        return [
            {
                "id": entry_id,
                "group": GROUPS[group],
                "label": label,
                "icon": None,
                "kind": kind,
                "service": service,
                "entity": entity,
                "data": data,
                "adjust": adjust,
                "readonly": service is None,
                "hidden": False,
                "state": self.states.get(entity) if live else None,
            }
            for entry_id, group, label, kind, service, entity, data, adjust in ENTRIES
        ]

    def listing(self, req: Request) -> dict[str, Any]:
        if self.mode == "down":
            raise HttpError(503, "stub_down", "the stub is down")
        configured = self.mode != "setup"
        live = self.mode == "entries"
        empty = self.mode == "empty"
        setup = {"missing": ["url", "token_file"], "text": "Set url and token_file."}
        return {
            "configured": configured,
            "setup": None if configured else setup,
            "ok": live or empty,
            "error": "home assistant unreachable" if self.mode == "error" else None,
            "rev": self.rev,
            "groups": [] if empty else GROUPS,
            "entries": [] if empty else self.rows(live),
        }

    def read_states(self, req: Request) -> dict[str, Any]:
        ok = self.mode != "error"
        return {
            "ok": ok,
            "error": None if ok else "home assistant unreachable",
            "rev": self.rev,
            "states": self.states if self.mode == "entries" else {},
        }

    def press(self, req: Request) -> dict[str, Any]:
        body = dict(req.json)
        self.calls.append(body)
        if self.fail_do:
            raise HttpError(502, "ha_unreachable", "home assistant unreachable")
        found = next((row for row in self.rows(True) if row["id"] == body.get("id")), None)
        if found is None:
            raise HttpError(404, "not_found", "no such entry")
        entity, service = found["entity"], found["service"]
        action = service.partition(".")[2]
        if "brightness" in body:
            action = "turn_on"
        changed = None
        if entity and service.partition(".")[0] in {"light", "switch", "input_boolean"}:
            was_on = self.states[entity]["state"] == "on"
            on = action == "turn_on" or (action == "toggle" and not was_on)
            attrs = dict(self.states[entity]["attrs"])
            if "brightness" in body:
                attrs["brightness"] = body["brightness"]
            changed = self.states[entity] = state("on" if on else "off", **attrs)
            self.rev += 1
            data = {"rev": self.rev, "entities": [entity]}
            req.app.bus.publish(Event("home.changed", data, origin="plugin:home"))
        return {
            "ok": True,
            "id": found["id"],
            "entity": entity,
            "service": f"{service.partition('.')[0]}.{action}",
            "state": changed,
            "rev": self.rev,
        }

    def control(self, req: Request) -> dict[str, Any]:
        self.mode = req.json.get("mode", self.mode)
        self.fail_do = req.json.get("fail_do", self.fail_do)
        return self.recorded(req)

    def recorded(self, req: Request) -> dict[str, Any]:
        return {"mode": self.mode, "calls": self.calls}


class Contributor:
    id = "home-stub"
    owner = "home"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        stub = Stub()
        owner = Policy(role="owner")
        human = Policy(role="owner", human=True, max_body=4096)
        for method, path, handler, policy in (
            ("GET", "/api/x/home/", stub.listing, owner),
            ("GET", "/api/x/home/states", stub.read_states, owner),
            ("POST", "/api/x/home/do", stub.press, human),
            ("GET", "/api/x/home/stub", stub.recorded, owner),
            ("POST", "/api/x/home/stub", stub.control, owner),
        ):
            api.points.contribute("core.routes", Route(method, path, handler, policy))
        bundle = AssetBundle(
            "home", str(STATIC), entries=("entry.js",), surface="app", css=("home.css",)
        )
        api.points.contribute("core.assets", bundle)
        event = SseEvent("home.changed", project=lambda e: {"rev": e.data["rev"]}, role="owner")
        api.points.contribute("core.sse_events", event)


CONTRIBUTOR = Contributor()
