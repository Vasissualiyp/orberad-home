"""Turn a file or the states of a Home Assistant into entries to plan an import from."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from typing import Any

from orberad_home.errors import HomeError
from orberad_home.rules import (
    DROPPED_FIELDS,
    ENTITY_RE,
    FIXED,
    TEXT_LIMIT,
    check_entry,
    clean_text,
    slug,
    upgrade_colour_button,
)

MAX_FILE = 2 * 1024 * 1024
DISCOVER_DOMAINS = (
    "light",
    "switch",
    "input_boolean",
    "scene",
    "script",
    "automation",
    "sensor",
    "binary_sensor",
)
DEFAULT_DOMAINS = ("light", "switch", "scene", "script")
_DOMAIN_GROUPS = {
    "light": "Lights",
    "switch": "Switches",
    "input_boolean": "Toggles",
    "scene": "Scenes",
    "script": "Scripts",
    "automation": "Automations",
    "sensor": "Sensors",
    "binary_sensor": "Sensors",
}
_COLOUR_MODES = frozenset({"hs", "xy", "rgb", "rgbw", "rgbww"})
_TEMPLATE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.DOTALL)
_ID_SIDE = 40


def _incoming(groups: list, entries: list, skipped: list, patches: dict | None = None) -> dict:
    return {"groups": groups, "entries": entries, "skipped": skipped, "patches": patches}


def _unique_id(taken: set[str], left: str, right: str) -> str:
    base = slug(right)
    candidate, number = f"{left}.{base}", 1
    while candidate in taken:
        number += 1
        suffix = f"-{number}"
        candidate = f"{left}.{base[: _ID_SIDE - len(suffix)].rstrip('-')}{suffix}"
    return candidate


def _from_name(entity: str) -> str:
    name = entity.split(".", 1)[-1].replace("_", " ")
    return name[:1].upper() + name[1:]


def read_file(path: str, *, skip_pages: Sequence[str] = ()) -> dict:
    """The Incoming of a JSON catalogue file or a Stream Deck YAML file."""
    name = clean_text(os.path.basename(path), 100) or "file"
    suffix = os.path.splitext(path)[1].lower()
    if suffix not in (".json", ".yaml", ".yml"):
        raise HomeError("bad_file", f"{name}: use a .json, .yaml or .yml file")
    try:
        text = _read_text(path)
        if suffix == ".json":
            return from_json(_parse_json(text))
        return from_streamdeck(_parse_yaml(text), skip_pages=skip_pages)
    except HomeError as error:
        if error.code != "bad_file":
            raise
        raise HomeError("bad_file", f"{name}: {error.message}") from None


def _read_text(path: str) -> str:
    try:
        if not os.path.isfile(path):
            raise HomeError("bad_file", "no such file")
        with open(path, "rb") as handle:
            raw = handle.read(MAX_FILE + 1)
    except (OSError, ValueError):
        raise HomeError("bad_file", "cannot be read") from None
    if len(raw) > MAX_FILE:
        raise HomeError("bad_file", "larger than 2 MiB")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HomeError("bad_file", "not UTF-8 text") from None


def _parse_json(text: str) -> object:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        raise HomeError("bad_file", "not valid JSON") from None


def _parse_yaml(text: str) -> object:
    try:
        import yaml
    except ImportError:
        raise HomeError(
            "yaml_missing",
            "reading a Stream Deck file needs PyYAML: pip install pyyaml, "
            "or convert the file to JSON first",
        ) from None
    try:
        return yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, TypeError, RecursionError):
        raise HomeError("bad_file", "not valid YAML") from None


def from_json(doc: object) -> dict:
    """A full catalogue ({"entries": [...]}) or an override ({"entries": {id: patch}})."""
    entries = doc.get("entries") if isinstance(doc, dict) else None
    if not isinstance(doc, dict) or not isinstance(entries, list | dict):
        raise HomeError("bad_file", "no entries")
    names = doc.get("groups")
    names = names if isinstance(names, list) else []
    groups = [g for g in (clean_text(n, TEXT_LIMIT) for n in names) if g]
    if isinstance(entries, dict):
        return _incoming(groups, [], [], dict(entries))
    result, skipped = [], []
    for number, raw in enumerate(entries, 1):
        if not isinstance(raw, dict):
            skipped.append({"where": f"entry number {number}", "why": "not an object"})
            continue
        kept = {k: v for k, v in raw.items() if k not in DROPPED_FIELDS}
        result.append(upgrade_colour_button(kept))
    return _incoming(groups, result, skipped)


def from_streamdeck(doc: object, *, skip_pages: Sequence[str] = ()) -> dict:
    """The buttons of a home-assistant-streamdeck-yaml configuration, one group per page."""
    pages = doc.get("pages") if isinstance(doc, dict) else None
    if not isinstance(pages, list):
        raise HomeError("bad_file", "no pages")
    groups: list[str] = []
    entries: list[dict] = []
    skipped: list[dict] = []
    taken: set[str] = set()
    for page_number, page in enumerate(pages, 1):
        name = page.get("name") if isinstance(page, dict) else None
        group = clean_text(name, TEXT_LIMIT)
        if group is None:
            skipped.append({"where": f"page number {page_number}", "why": "the page has no name"})
            continue
        if name in skip_pages:
            continue
        groups.append(group)
        buttons = page.get("buttons")
        for number, button in enumerate(buttons if isinstance(buttons, list) else [], 1):
            raw, why = _button(button, group)
            if raw is not None:
                raw["id"] = _unique_id(taken, slug(group), raw["label"] or raw["entity"] or "")
                valid, why = check_entry(raw)
                if valid is not None:
                    taken.add(raw["id"])
                    entries.append(raw)
            if why:
                skipped.append({"where": f"page {group}, button {number}", "why": why})
    return _incoming(groups, entries, skipped)


def _button(button: object, group: str) -> tuple[dict | None, str]:
    """(raw entry without id, "") for a button; (None, "") to drop it; (None, why) to report."""
    if not isinstance(button, dict) or "special_type" in button:
        return None, ""
    service = button.get("service") or None
    entity_id = button.get("entity_id") or None
    if service is not None and not isinstance(service, str):
        return None, "service is not text"
    domain = service.split(".")[0] if service else ""
    if domain == "input_number" or (service is None and entity_id is None):
        return None, ""
    target, data = None, {}
    if service is not None:
        service_data = button.get("service_data")
        if service_data is None:
            target = entity_id
        elif not isinstance(service_data, dict):
            return None, "service_data is not a mapping"
        else:
            target = service_data.get("entity_id")
            data = {k: v for k, v in service_data.items() if k != "entity_id"}
        for key in data:
            if key not in FIXED:
                return None, f"service_data key {clean_text(str(key), 40)} is not supported"
    kind = "sensor" if service is None else "command" if domain == "rest_command" else domain
    entity = entity_id or target
    raw = {
        "group": group,
        "label": _label(button.get("text"), entity, service),
        "kind": kind,
        "service": service,
        "target": None if kind == "command" else target,
        "entity": entity,
        "data": data,
        "adjust": _adjust(service, data),
    }
    icon = button.get("icon_mdi")
    if isinstance(icon, str) and "{" not in icon:
        raw["icon"] = icon
    return raw, ""


def _label(text: object, entity: object, service: str | None) -> str | None:
    if type(text) in (int, float):
        text = str(text)
    stripped = _TEMPLATE.sub(" ", text) if isinstance(text, str) else ""
    label = clean_text(stripped, TEXT_LIMIT)
    if label:
        return label
    source = entity if isinstance(entity, str) else service
    return clean_text(_from_name(source or ""), TEXT_LIMIT)


def _adjust(service: str | None, data: dict) -> dict | None:
    if service != "light.turn_on":
        return None
    adjust: dict[str, Any] = {"brightness": [1, 255]}
    if "color_temp_kelvin" in data:
        adjust["color_temp_kelvin"] = [2000, 6500]
    if "rgb_color" in data:
        adjust["hs_color"] = True
    return adjust


def from_states(rows: object, domains: Sequence[str]) -> dict:
    """Entries for the entities of the chosen domains among the rows of /api/states."""
    unknown = sorted(set(domains) - set(DISCOVER_DOMAINS))
    if unknown:
        raise HomeError("bad_request", f"unknown domain {clean_text(unknown[0], 40)}")
    if not isinstance(rows, list):
        raise HomeError("ha_bad_answer", "home assistant sent no list of states")
    found = sorted(
        (
            (row["entity_id"], row)
            for row in rows
            if isinstance(row, dict) and isinstance(row.get("entity_id"), str)
        ),
        key=lambda pair: pair[0],
    )
    groups: dict[str, None] = {}
    entries: list[dict] = []
    skipped: list[dict] = []
    taken: set[str] = set()
    for entity, row in found:
        domain = entity.split(".", maxsplit=1)[0]
        if domain not in domains:
            continue
        if not ENTITY_RE.match(entity):
            where = f"entity {clean_text(entity, 100)}"
            skipped.append({"where": where, "why": "the entity id is not supported"})
            continue
        attributes = row.get("attributes")
        entry = _discovered(entity, attributes if isinstance(attributes, dict) else {})
        entry["id"] = _unique_id(taken, slug(domain), entity.split(".", 1)[1])
        taken.add(entry["id"])
        groups[entry["group"]] = None
        entries.append(entry)
    return _incoming(list(groups), entries, skipped)


def _discovered(entity: str, attributes: dict) -> dict:
    domain = entity.split(".", maxsplit=1)[0]
    label = clean_text(attributes.get("friendly_name"), TEXT_LIMIT)
    sensor = domain in ("sensor", "binary_sensor")
    action = "turn_on" if domain == "scene" else "toggle"
    return {
        "group": _DOMAIN_GROUPS[domain],
        "label": label or clean_text(_from_name(entity), TEXT_LIMIT),
        "kind": "sensor" if sensor else domain,
        "service": None if sensor else f"{domain}.{action}",
        "target": None if sensor else entity,
        "entity": entity,
        "adjust": _light_adjust(attributes) if domain == "light" else None,
    }


def _light_adjust(attributes: dict) -> dict | None:
    modes = attributes.get("supported_color_modes")
    modes = {m for m in modes if isinstance(m, str)} if isinstance(modes, list) else set()
    adjust: dict[str, Any] = {}
    if modes - {"onoff"}:
        adjust["brightness"] = [1, 255]
    if "color_temp" in modes:
        lo = max(1500, _kelvin(attributes.get("min_color_temp_kelvin"), 2000))
        hi = min(9000, _kelvin(attributes.get("max_color_temp_kelvin"), 6500))
        if lo <= hi:
            adjust["color_temp_kelvin"] = [lo, hi]
    if modes & _COLOUR_MODES:
        adjust["hs_color"] = True
    return adjust or None


def _kelvin(value: object, default: int) -> int:
    return value if type(value) is int and value > 0 else default
