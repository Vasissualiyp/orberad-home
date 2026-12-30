"""The text the `orberad home` command prints. Pure: data in, lines out.

Labels, states and file contents come from files and from Home Assistant, so every line is
cleaned of control characters before it reaches a terminal.
"""

from __future__ import annotations

from orberad.cli.output import clean, fit, pad

MAX_IDS = 20
LABEL_WIDTH = 24
SERVICE_WIDTH = 28
STATE_WIDTH = 40


def state_text(state: dict | None) -> str:
    if not state:
        return "-"
    value = str(state.get("state", ""))
    attrs = state.get("attrs") or {}
    unit = attrs.get("unit_of_measurement")
    if unit:
        value = f"{value} {unit}"
    details = []
    if state.get("state") == "on":
        brightness = attrs.get("brightness")
        if isinstance(brightness, (int, float)):
            details.append(f"bri {max(0, min(100, round(brightness * 100 / 255)))}%")
        kelvin = attrs.get("color_temp_kelvin")
        if isinstance(kelvin, (int, float)):
            details.append(f"{round(kelvin)} K")
    if details:
        value = f"{value} ({', '.join(details)})"
    return clean(value) or "-"


def _column(text: str, columns: int) -> str:
    return pad(fit(clean(text), columns), columns)


def entry_line(row: dict, id_width: int = 0, *, state: bool = True) -> str:
    service = row.get("service") or "read-only"
    parts = [
        pad(clean(row["id"]), id_width),
        _column(row["label"], LABEL_WIDTH),
        _column(service, SERVICE_WIDTH),
    ]
    if state:
        parts.append(fit(state_text(row.get("state")), STATE_WIDTH))
    if row.get("hidden"):
        parts.append("(hidden)")
    return "  ".join(parts).rstrip()


def listing_lines(listing: dict) -> list[str]:
    lines = []
    if not listing["configured"]:
        if listing["setup"]:
            lines.append(clean(listing["setup"]["text"]))
    elif not listing["ok"]:
        lines.append(f"(no live states: {clean(str(listing['error']))})")
    rows = listing["entries"]
    if not rows:
        lines.append("no home controls yet: see `orberad home discover` and `orberad home import`")
        return lines
    width = max(len(row["id"]) for row in rows)
    # Hidden entries may belong to a group that the listing does not name.
    groups = dict.fromkeys([*listing["groups"], *(row["group"] for row in rows)])
    for group in groups:
        members = [row for row in rows if row["group"] == group]
        if members:
            lines.append(clean(group))
            lines.extend(f"  {entry_line(row, width)}" for row in members)
    return lines


def _adjust_text(adjust: dict | None) -> str:
    if not adjust:
        return "-"
    parts = []
    for key, value in adjust.items():
        parts.append(f"{key} {value[0]}-{value[1]}" if isinstance(value, list) else key)
    return ", ".join(parts)


def row_lines(row: dict) -> list[str]:
    fields = (
        ("id", row["id"]),
        ("label", row["label"]),
        ("group", row["group"]),
        ("kind", row["kind"]),
        ("service", row.get("service") or "read-only"),
        ("entity", row.get("entity") or "-"),
        ("adjust", _adjust_text(row.get("adjust"))),
    )
    return [f"{name}: {clean(value)}" for name, value in fields]


def state_line(entry_id: str, entity: str, state: dict | None, id_width: int = 0) -> str:
    return f"{pad(clean(entry_id), id_width)}  {clean(entity)}  {state_text(state)}"


def plan_lines(plan: dict) -> list[str]:
    lists = [(name, plan[name]) for name in ("add", "change", "remove")]
    lines = [
        f"{len(plan['add'])} to add, {len(plan['change'])} to change, "
        f"{len(plan['remove'])} to remove, {plan['same']} unchanged, "
        f"{len(plan['skipped'])} skipped"
    ]
    for name, ids in lists:
        if ids:
            lines.append(f"{name}:")
            lines.extend(f"  {clean(entry_id)}" for entry_id in ids[:MAX_IDS])
            if len(ids) > MAX_IDS:
                lines.append(f"  ... and {len(ids) - MAX_IDS} more")
    if plan["skipped"]:
        lines.append("skipped:")
        lines.extend(f"  {clean(s['where'])}: {clean(s['why'])}" for s in plan["skipped"])
    return lines


def status_lines(status: dict) -> list[str]:
    setup = status.get("setup")
    lines = [f"url: {status['url']}", f"token file: {clean(status['token'])}"]
    if status["token_shared"]:
        path = clean(status["token_file"])
        lines.append(f"warning: token file is readable by others: chmod 600 {path}")
    if status["reachable"] is None:
        reachable = "not checked"
    elif status["reachable"]:
        reachable = "reachable"
    else:
        reachable = clean(str(status["error"]))
    lines.append(f"Home Assistant: {reachable}")
    lines.append(f"catalogue: {status['entries']} entries ({status['hidden']} hidden)")
    if setup:
        lines.append(clean(setup["text"]))
    return lines
