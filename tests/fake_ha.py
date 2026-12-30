"""A stand-in for Home Assistant's REST API with made-up entities."""

from __future__ import annotations

import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

CHANGED_AT = "2030-01-01T10:00:00+00:00"

_STATES: dict[str, tuple[str, dict]] = {
    "light.example_lamp": (
        "on",
        {
            "friendly_name": "Example lamp",
            "brightness": 128,
            "color_temp_kelvin": 4000,
            "color_mode": "color_temp",
            "supported_color_modes": ["color_temp", "hs"],
            "min_color_temp_kelvin": 2000,
            "max_color_temp_kelvin": 6500,
            "private_note": "never shown",
        },
    ),
    "light.reading_light": ("off", {"supported_color_modes": ["onoff"]}),
    "switch.example_plug": ("off", {"friendly_name": "Example plug"}),
    "input_boolean.guest_mode": ("off", {}),
    "scene.evening": ("2030-01-01T09:00:00+00:00", {"friendly_name": "Evening"}),
    "script.good_night": ("off", {}),
    "automation.porch_light": ("on", {}),
    "sensor.living_room_temperature": ("21.5", {"unit_of_measurement": "°C"}),
    "binary_sensor.front_door": ("off", {}),
    "sensor.not_in_catalogue": ("42", {}),
}


def _entry(entry_id: str, group: str, label: str, service: str | None, **more: Any) -> dict:
    domain = service.split(".")[0] if service else "sensor"
    kind = "command" if domain == "rest_command" else domain
    return {
        "id": entry_id,
        "group": group,
        "label": label,
        "kind": kind,
        "service": service,
        **more,
    }


_LAMP = "light.example_lamp"
_BRIGHT = [1, 255]
_WARMTH = [2000, 6500]

EXAMPLE: dict = {
    "format": "orberad-home",
    "version": 1,
    "groups": ["Living room", "Kitchen", "Scenes", "Sensors"],
    "entries": [
        _entry(
            "living-room.lamp",
            "Living room",
            "Lamp",
            "light.toggle",
            target=_LAMP,
            adjust={"brightness": _BRIGHT, "color_temp_kelvin": _WARMTH, "hs_color": True},
        ),
        _entry(
            "living-room.warm",
            "Living room",
            "Warm",
            "light.turn_on",
            target=_LAMP,
            data={"color_temp_kelvin": 2700},
            adjust={"brightness": _BRIGHT, "color_temp_kelvin": _WARMTH},
        ),
        _entry(
            "living-room.teal",
            "Living room",
            "Teal",
            "light.turn_on",
            target=_LAMP,
            data={"rgb_color": [40, 170, 160]},
            adjust={"brightness": _BRIGHT, "hs_color": True},
        ),
        _entry("living-room.lamp-off", "Living room", "Lamp off", "light.turn_off", target=_LAMP),
        _entry(
            "living-room.reading",
            "Living room",
            "Reading",
            "light.toggle",
            target="light.reading_light",
        ),
        _entry("kitchen.plug", "Kitchen", "Plug", "switch.toggle", target="switch.example_plug"),
        _entry(
            "kitchen.guests",
            "Kitchen",
            "Guests",
            "input_boolean.toggle",
            target="input_boolean.guest_mode",
        ),
        _entry("scenes.evening", "Scenes", "Evening", "scene.turn_on", target="scene.evening"),
        _entry(
            "scenes.good-night",
            "Scenes",
            "Good night",
            "script.turn_on",
            target="script.good_night",
            entity="binary_sensor.front_door",
        ),
        _entry(
            "scenes.porch",
            "Scenes",
            "Porch",
            "automation.trigger",
            target="automation.porch_light",
        ),
        _entry("scenes.doorbell-test", "Scenes", "Doorbell test", "rest_command.doorbell_test"),
        _entry(
            "sensors.temperature",
            "Sensors",
            "Temperature",
            None,
            entity="sensor.living_room_temperature",
        ),
        _entry(
            "sensors.front-door", "Sensors", "Front door", None, entity="binary_sensor.front_door"
        ),
    ],
}


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A client that hangs up early is part of the tests."""


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _send(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value: object, status: int = 200) -> None:
        self._send(status, json.dumps(value).encode(), {"Content-Type": "application/json"})

    def _refused(self, fake: FakeHA) -> bool:
        authorization = self.headers.get("Authorization", "")
        fake.seen_auth.append(authorization)
        if self.path == "/elsewhere":
            self._json({})
        elif fake.fail == "down":
            self._json({"message": "upstream detail"}, 500)
        elif fake.fail == "auth" or authorization != f"Bearer {fake.token}":
            self._json({"message": "unauthorized"}, 401)
        elif fake.fail == "redirect":
            self._send(302, b"", {"Location": f"{fake.url}/elsewhere"})
        elif fake.fail == "huge":
            self._send(200, b" " * (9 * 1024 * 1024))
        elif fake.fail == "notjson":
            self._send(200, b"<html>not json</html>")
        else:
            if fake.fail == "slow":
                time.sleep(3)
            return False
        return True

    def do_GET(self) -> None:
        fake: FakeHA = self.server.fake  # type: ignore[attr-defined]
        if self.path == "/api/states":
            fake.gets += 1
        if self._refused(fake):
            return
        if self.path == "/api/":
            self._json({"message": "API running."})
        elif self.path == "/api/states":
            self._json([fake.row(entity) for entity in fake.states])
        else:
            self._json({}, 404)

    def do_POST(self) -> None:
        fake: FakeHA = self.server.fake  # type: ignore[attr-defined]
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self._refused(fake):
            return
        _, _, _, domain, service = self.path.split("/")
        data = json.loads(raw)
        fake.calls.append({"domain": domain, "service": service, "data": data})
        self._json(fake.apply(service, data))


class FakeHA:
    """Home Assistant's REST API on 127.0.0.1, any free port, in a thread."""

    def __init__(self) -> None:
        self.token = "fake-ha-" + secrets.token_hex(8)
        self.calls: list[dict] = []
        self.gets = 0
        self.seen_auth: list[str] = []
        self.fail: str | None = None
        self.states: dict[str, dict] = {
            entity: {"state": state, "attributes": json.loads(json.dumps(attributes))}
            for entity, (state, attributes) in _STATES.items()
        }
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.fake = self  # type: ignore[attr-defined]
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, args=(0.05,), daemon=True
        )
        self._thread.start()

    def write_token(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.token + "\n", encoding="utf-8")
        path.chmod(0o600)
        return path

    def set_state(self, entity: str, state: str, **attributes: Any) -> None:
        current = self.states.setdefault(entity, {"state": state, "attributes": {}})
        current["state"] = state
        current["attributes"].update(attributes)

    def row(self, entity: str) -> dict:
        return {"entity_id": entity, **self.states[entity], "last_changed": CHANGED_AT}

    def apply(self, service: str, data: dict) -> list[dict]:
        entity = data.get("entity_id")
        if service not in ("turn_on", "turn_off", "toggle") or entity not in self.states:
            return []
        current = self.states[entity]
        if entity.startswith("scene."):
            current["state"] = CHANGED_AT
        elif service == "toggle":
            current["state"] = "off" if current["state"] == "on" else "on"
        else:
            current["state"] = "on" if service == "turn_on" else "off"
        for key in ("brightness", "color_temp_kelvin", "hs_color"):
            if key in data:
                current["attributes"][key] = data[key]
        for key, mode in (("color_temp_kelvin", "color_temp"), ("hs_color", "hs")):
            if key in data:
                current["attributes"]["color_mode"] = mode
        return [self.row(entity)]

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
