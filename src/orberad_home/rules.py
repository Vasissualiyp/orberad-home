"""What a catalogue entry may be and what a press sends. Pure functions, no I/O."""

from __future__ import annotations

import math
import re
from typing import Any

from orberad_home.errors import HomeError

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}\.[a-z0-9][a-z0-9-]{0,40}\Z")
ENTITY_RE = re.compile(r"^[a-z_]{1,32}\.[a-z0-9_]{1,80}\Z")
SERVICE_NAME_RE = re.compile(r"^[a-z0-9_]{1,64}\Z")

KINDS: tuple[str, ...] = (
    "light",
    "switch",
    "input_boolean",
    "scene",
    "script",
    "automation",
    "command",
    "sensor",
)
_ON_OFF = frozenset({"turn_on", "turn_off", "toggle"})
# service domain -> allowed service names; None allows any name
SERVICES: dict[str, frozenset[str] | None] = {
    "light": _ON_OFF,
    "switch": _ON_OFF,
    "input_boolean": _ON_OFF,
    "scene": frozenset({"turn_on"}),
    "script": _ON_OFF,
    "automation": _ON_OFF | {"trigger"},
    "rest_command": None,
}
FIXED: dict[str, tuple[int, int]] = {
    "rgb_color": (0, 255),
    "color_temp_kelvin": (1500, 9000),
    "brightness_pct": (0, 100),
    "brightness": (0, 255),
}
ADJUST: dict[str, tuple[int, int]] = {"brightness": (1, 255), "color_temp_kelvin": (1500, 9000)}
HS_RANGE = ((0.0, 360.0), (0.0, 100.0))
STATE_ATTRS: tuple[str, ...] = (
    "brightness",
    "color_temp_kelvin",
    "rgb_color",
    "hs_color",
    "color_mode",
    "supported_color_modes",
    "min_color_temp_kelvin",
    "max_color_temp_kelvin",
    "unit_of_measurement",
)
ENTRY_FIELDS = (
    "id",
    "group",
    "label",
    "icon",
    "kind",
    "service",
    "target",
    "entity",
    "data",
    "adjust",
    "hidden",
)
DROPPED_FIELDS = ("anchor", "x", "source")
MAX_ENTRIES = 500
MAX_GROUPS = 50

TEXT_LIMIT = 40
STATE_LIMIT = 64
ATTR_LIMIT = 32
ATTR_ITEMS = 8
DEFAULT_GROUP = "Other"
_TOGGLE = "light.toggle"
_TURN_ON = "light.turn_on"
_SLUG_LIMIT = 40


class _Invalid(Exception):
    """Why an entry is refused: a short phrase that names the field."""


def clean_text(value: object, limit: int) -> str | None:
    """One line of at most `limit` printable characters, or None when nothing is left."""
    if not isinstance(value, str):
        return None
    kept = "".join(
        c for c in value if c in "\t\n\v\f\r" or not (ord(c) < 32 or 127 <= ord(c) < 160)
    )
    kept = "".join(c for c in kept if not 0xD800 <= ord(c) < 0xE000)
    return " ".join(kept.split())[:limit].rstrip() or None


def _shown(value: object) -> str:
    """An untrusted value as it may appear inside a reason."""
    return clean_text(str(value), 80) or "?"


def _is_int(value: object, lo: int, hi: int) -> bool:
    return type(value) is int and lo <= value <= hi


def _optional_text(raw: dict, field: str) -> str | None:
    value = raw.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise _Invalid(f"{field} must be text")
    return clean_text(value, TEXT_LIMIT)


def _entity(raw: dict, field: str) -> str | None:
    value = raw.get(field)
    if value is None:
        return None
    if not isinstance(value, str) or not ENTITY_RE.match(value):
        raise _Invalid(f"{field} is not an entity id")
    return value


def _service(value: object) -> tuple[str, str] | None:
    """(domain, name) of an allowed service, None when there is no service."""
    if value is None:
        return None
    domain, _, name = value.partition(".") if isinstance(value, str) else ("", "", "")
    allowed = SERVICES.get(domain, frozenset())
    if not SERVICE_NAME_RE.match(name) or (allowed is not None and name not in allowed):
        raise _Invalid(f"service {_shown(value)} is not allowed")
    return domain, name


def _kind(value: object, service: tuple[str, str] | None) -> str:
    if value not in KINDS:
        raise _Invalid("kind is not known")
    if service is None:
        if value != "sensor":
            raise _Invalid("service is required")
        return "sensor"
    wanted = "command" if service[0] == "rest_command" else service[0]
    if value != wanted:
        raise _Invalid(f"kind must be {wanted} for this service")
    return wanted


def _target(raw: dict, kind: str, service: tuple[str, str] | None) -> str | None:
    target = _entity(raw, "target")
    if kind in ("command", "sensor"):
        if target is not None:
            raise _Invalid(f"target must be empty for a {kind}")
        return None
    if target is None:
        raise _Invalid("target is required")
    assert service is not None
    if target.split(".")[0] != service[0]:
        raise _Invalid(f"target must be a {service[0]} entity")
    return target


def _data(value: object) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise _Invalid("data must be an object")
    result = {}
    for key, item in value.items():
        if key not in FIXED:
            raise _Invalid(f"data key {_shown(key)} is not supported")
        lo, hi = FIXED[key]
        if key == "rgb_color":
            good = isinstance(item, list) and len(item) == 3
            good = good and all(_is_int(part, lo, hi) for part in item)
        else:
            good = _is_int(item, lo, hi)
        if not good:
            raise _Invalid(f"data {key} is out of range")
        result[key] = list(item) if key == "rgb_color" else item
    return result


def _adjust(value: object, service: str | None) -> dict | None:
    if value is None or value == {}:
        return None
    if not isinstance(value, dict):
        raise _Invalid("adjust must be an object")
    if service not in (_TURN_ON, _TOGGLE):
        raise _Invalid("adjust needs light.turn_on or light.toggle")
    result: dict[str, Any] = {}
    for key, item in value.items():
        if key == "hs_color":
            if item is not True:
                raise _Invalid("adjust hs_color must be true")
            result[key] = True
            continue
        if key not in ADJUST:
            raise _Invalid(f"adjust key {_shown(key)} is not supported")
        lo, hi = ADJUST[key]
        pair = isinstance(item, list) and len(item) == 2
        if not (pair and all(_is_int(part, lo, hi) for part in item) and item[0] <= item[1]):
            raise _Invalid(f"adjust {key} must be a range within {lo}-{hi}")
        result[key] = list(item)
    return result


def _build(raw: dict) -> dict:
    entry_id = raw.get("id")
    if not isinstance(entry_id, str) or not ID_RE.match(entry_id):
        raise _Invalid("id is not valid")
    unknown = sorted(str(k) for k in raw if k not in ENTRY_FIELDS and k not in DROPPED_FIELDS)
    if unknown:
        raise _Invalid(f"unknown field {_shown(unknown[0])}")
    group = _optional_text(raw, "group") or DEFAULT_GROUP
    label = _optional_text(raw, "label") or entry_id[:TEXT_LIMIT]
    icon = _optional_text(raw, "icon")
    service = _service(raw.get("service"))
    kind = _kind(raw.get("kind"), service)
    target = _target(raw, kind, service)
    entity = _entity(raw, "entity") or target
    if kind == "sensor" and entity is None:
        raise _Invalid("entity is required for a sensor")
    full_service = ".".join(service) if service else None
    hidden = raw.get("hidden")
    if hidden is not None and not isinstance(hidden, bool):
        raise _Invalid("hidden must be true or false")
    return {
        "id": entry_id,
        "group": group,
        "label": label,
        "icon": icon,
        "kind": kind,
        "service": full_service,
        "target": target,
        "entity": entity,
        "data": _data(raw.get("data")),
        "adjust": _adjust(raw.get("adjust"), full_service),
        "hidden": bool(hidden),
    }


def check_entry(raw: dict) -> tuple[dict | None, str]:
    """(Entry, "") for a valid entry, else (None, reason)."""
    if not isinstance(raw, dict):
        return None, "not an object"
    try:
        return _build(raw), ""
    except _Invalid as problem:
        return None, str(problem)


def upgrade_colour_button(raw: dict) -> dict:
    """A light button with a fixed colour and adjustments also allows choosing the colour."""
    data, adjust = raw.get("data"), raw.get("adjust")
    colour = isinstance(data, dict) and "rgb_color" in data
    if raw.get("service") == _TURN_ON and colour and isinstance(adjust, dict) and adjust:
        return {**raw, "adjust": {"hs_color": True, **adjust}}
    return raw


def public_row(entry: dict, state: dict | None) -> dict:
    """What callers see of an entry: everything but the target, plus its state."""
    data, adjust = entry["data"], entry["adjust"]
    return {
        "id": entry["id"],
        "group": entry["group"],
        "label": entry["label"],
        "icon": entry["icon"],
        "kind": entry["kind"],
        "service": entry["service"],
        "entity": entry["entity"],
        "data": {k: list(v) if isinstance(v, list) else v for k, v in data.items()},
        "adjust": None
        if adjust is None
        else {k: list(v) if isinstance(v, list) else v for k, v in adjust.items()},
        "readonly": entry["service"] is None,
        "hidden": entry["hidden"],
        "state": state,
    }


def _simple(value: object) -> object:
    """A number or a short string; None for everything else."""
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    if isinstance(value, str) and len(value) <= ATTR_LIMIT:
        return clean_text(value, ATTR_LIMIT)
    return None


def slim_state(row: dict) -> dict:
    """The few safe parts of a Home Assistant state row."""
    row = row if isinstance(row, dict) else {}
    attributes = row.get("attributes")
    attributes = attributes if isinstance(attributes, dict) else {}
    attrs: dict[str, object] = {}
    for key in STATE_ATTRS:
        value = attributes.get(key)
        if isinstance(value, list):
            items = [_simple(item) for item in value[: ATTR_ITEMS + 1]]
            if len(items) <= ATTR_ITEMS and None not in items:
                attrs[key] = items
        elif _simple(value) is not None:
            attrs[key] = _simple(value)
    return {
        "state": clean_text(row.get("state"), STATE_LIMIT) or "",
        "attrs": attrs,
        "changed": clean_text(row.get("last_changed"), STATE_LIMIT),
    }


def slug(text: str) -> str:
    """One side of an entry id made from free text."""
    result = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return result[:_SLUG_LIMIT].strip("-") or "x"


def _refuse(message: str) -> HomeError:
    return HomeError("bad_request", message)


def _ranged(allowed: dict, key: str, value: object) -> int:
    if key not in allowed:
        raise _refuse(f"{key} is not adjustable for this entry")
    lo, hi = allowed[key]
    if not _is_int(value, lo, hi):
        raise _refuse(f"{key} must be a whole number from {lo} to {hi}")
    assert isinstance(value, int)
    return value


def _hs(allowed: dict, value: object) -> list[float]:
    if not allowed.get("hs_color"):
        raise _refuse("hs_color is not adjustable for this entry")
    good = isinstance(value, list) and len(value) == 2
    good = good and all(
        type(part) in (int, float) and lo <= part <= hi
        for part, (lo, hi) in zip(value, HS_RANGE, strict=True)
    )
    if not good:
        raise _refuse("hs_color must be a hue from 0 to 360 and a saturation from 0 to 100")
    assert isinstance(value, list)
    return [round(float(part), 1) for part in value]


def payload(
    entry: dict,
    *,
    brightness: int | None = None,
    color_temp_kelvin: int | None = None,
    hs_color: list[float] | None = None,
) -> tuple[str, dict]:
    """(service to call, service data) for a press of `entry` with these adjustments."""
    service = entry["service"]
    if service is None:
        raise HomeError("read_only", "this entry only shows a state")
    allowed = entry["adjust"] or {}
    data = {k: list(v) if isinstance(v, list) else v for k, v in entry["data"].items()}
    if hs_color is not None and color_temp_kelvin is not None:
        raise _refuse("give a colour or a colour temperature, not both")
    if brightness is not None:
        value = _ranged(allowed, "brightness", brightness)
        data.pop("brightness_pct", None)
        data["brightness"] = value
    if color_temp_kelvin is not None:
        value = _ranged(allowed, "color_temp_kelvin", color_temp_kelvin)
        data.pop("rgb_color", None)
        data["color_temp_kelvin"] = value
    if hs_color is not None:
        value = _hs(allowed, hs_color)
        data.pop("rgb_color", None)
        data.pop("color_temp_kelvin", None)  # Home Assistant takes one colour at a time
        data["hs_color"] = value
    adjusted = any(v is not None for v in (brightness, color_temp_kelvin, hs_color))
    if adjusted and service == _TOGGLE:
        service = _TURN_ON  # setting a value must never switch a light off
    if entry["target"]:
        data["entity_id"] = entry["target"]
    return service, data
