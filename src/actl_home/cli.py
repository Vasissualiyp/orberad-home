"""`actl home`: list, press and manage the home controls.

Anything that presses a control or changes the catalogue is refused inside an agent; pressing
and importing also need `--yes`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TextIO

from agentctl_core.agents import rails
from agentctl_core.cli import output
from agentctl_core.kernel.errors import Refused

from actl_home import clitext, importers
from actl_home.errors import HomeError
from actl_home.ha import NOT_CONFIGURED

CHANGES = frozenset({"do", "import", "discover", "remove", "hide", "edit"})


class Command:
    """The target of the `home` command."""

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--all", action="store_true", help="include hidden entries")
        sub = parser.add_subparsers(dest="action", metavar="ACTION")
        ls = sub.add_parser("ls", help="list the controls")
        ls.add_argument("--all", action="store_true", default=argparse.SUPPRESS)
        sub.add_parser("show", help="one entry in detail").add_argument("id")
        sub.add_parser("state", help="live states").add_argument("id", nargs="?")
        _configure_do(sub.add_parser("do", help="press a control"))
        sub.add_parser("status", help="settings and connection")
        imp = sub.add_parser("import", help="read a JSON catalogue or a Stream Deck YAML file")
        imp.add_argument("file", metavar="FILE")
        imp.add_argument("--skip-page", action="append", default=[], metavar="NAME")
        _configure_write(imp)
        discover = sub.add_parser("discover", help="take entries from your Home Assistant")
        discover.add_argument(
            "--domains", default=",".join(importers.DEFAULT_DOMAINS), metavar="a,b"
        )
        _configure_write(discover)
        export = sub.add_parser("export", help="write the catalogue as JSON")
        export.add_argument("-o", dest="output", metavar="FILE")
        export.add_argument("--force", action="store_true")
        sub.add_parser("remove", help="delete entries").add_argument("ids", nargs="+", metavar="ID")
        hide = sub.add_parser("hide", help="hide entries without deleting them")
        hide.add_argument("ids", nargs="+", metavar="ID")
        hide.add_argument("--off", action="store_true", help="show them again")
        edit = sub.add_parser("edit", help="change label, icon or group")
        edit.add_argument("id")
        edit.add_argument("--label")
        edit.add_argument("--icon", help='"" clears it')
        edit.add_argument("--group")

    def run(self, args: argparse.Namespace, out: TextIO) -> int:
        action = args.action or "ls"
        if action in CHANGES:
            _refuse_agents(action)
        client = args.booted.services.require("home.client", ">=1,<2")
        try:
            return _ACTIONS[action](client, args, out)
        except HomeError as err:
            output.error_line(sys.stderr, err.message, err.code, as_json=args.json, **err.extra)
            return err.exit


def _configure_do(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("id")
    parser.add_argument("--brightness", type=int, metavar="N")
    parser.add_argument("--color-temp", type=int, metavar="K")
    parser.add_argument("--hue", type=float, metavar="H")
    parser.add_argument("--saturation", type=float, metavar="S")
    parser.add_argument("--yes", action="store_true")


def _configure_write(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--replace", action="store_true", help="remove what is not in the input")
    parser.add_argument("--yes", action="store_true", help="write the changes")


def _refuse_agents(action: str) -> None:
    if rails.cli_actor().agent is None:
        return
    if action == "do":
        text = "home controls are pressed by a person, not from inside an agent"
    else:
        text = f"an agent cannot run `actl home {action}`; ask the person"
    raise Refused("inside_agent", text)


def _emit(args: argparse.Namespace, out: TextIO, data: Any, lines: list[str]) -> None:
    if args.json:
        output.emit_json(out, data)
    else:
        for line in lines:
            print(line, file=out)


def _ls(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    listing = client.listing(include_hidden=args.all)
    _emit(args, out, listing, clitext.listing_lines(listing))
    return 0


def _show(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    row = client.entry(args.id)
    _emit(args, out, row, clitext.row_lines(row))
    return 0


def _state(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    entry = client.entry(args.id) if args.id else None
    answer = client.states(force=True)
    lines = [] if answer["ok"] else [f"(no live states: {output.clean(str(answer['error']))})"]
    if entry is None:
        rows = [row for row in client.listing()["entries"] if row["entity"]]
        width = max((len(row["id"]) for row in rows), default=0)
        for row in rows:
            state = answer["states"].get(row["entity"])
            lines.append(clitext.state_line(row["id"], row["entity"], state, width))
        _emit(args, out, answer, lines)
        return 0
    entity = entry["entity"]
    state = answer["states"].get(entity) if entity else None
    data = {
        "id": entry["id"],
        "entity": entity,
        "state": state,
        "ok": answer["ok"],
        "error": answer["error"],
    }
    lines.append(clitext.state_line(entry["id"], entity or "-", state))
    _emit(args, out, data, lines)
    return 0


def _do(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    if (args.hue is None) != (args.saturation is None):
        raise HomeError("bad_request", "give --hue and --saturation together")
    values = {
        "brightness": args.brightness,
        "color_temp_kelvin": args.color_temp,
        "hs_color": None if args.hue is None else [args.hue, args.saturation],
    }
    setup = client.setup()
    if setup:
        raise HomeError("not_configured", NOT_CONFIGURED, missing=setup["missing"])
    found = client.check(args.id, **values)
    if not args.yes:
        where = found["entity"] or found["label"]
        text = f"would press {found['label']} ({found['service']} on {where}): add --yes"
        raise Refused("confirm_required", text)
    answer = client.do(args.id, actor=rails.cli_actor(), **values)
    line = f"ok: {output.clean(found['label'])} ({answer['service']})"
    _emit(args, out, answer, [f"{line}  {clitext.state_text(answer['state'])}"])
    return 0


def _status(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    status = client.status()
    _emit(args, out, status, clitext.status_lines(status))
    if not status["configured"]:
        return 2
    return 1 if status["reachable"] is False else 0


def _write(client: Any, args: argparse.Namespace, out: TextIO, incoming: dict) -> int:
    """Show what `incoming` would change, and change it with --yes."""
    plan = client.catalogue.plan(incoming, replace=args.replace)
    if args.yes:
        plan = client.catalogue.apply(plan)
    data = {key: value for key, value in plan.items() if key != "result"}
    data["written"] = args.yes
    last = f"written (catalogue rev {plan['rev']})" if args.yes else "nothing written: add --yes"
    _emit(args, out, data, [*clitext.plan_lines(plan), last])
    return 0


def _import(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    return _write(client, args, out, importers.read_file(args.file, skip_pages=args.skip_page))


def _discover(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    domains = [name.strip() for name in args.domains.split(",") if name.strip()]
    if not domains:
        raise HomeError("bad_request", "--domains names no domain")
    return _write(client, args, out, client.discover(domains))


def _export(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    data = client.catalogue.export()
    text = json.dumps(data, indent=1, ensure_ascii=False)
    if args.output is None:
        _emit(args, out, data, [text])
        return 0
    name = output.clean(args.output)
    try:
        with Path(args.output).open("w" if args.force else "x", encoding="utf-8") as file:
            file.write(text + "\n")
    except FileExistsError:
        raise HomeError("bad_request", f"{name} exists: add --force") from None
    except OSError:
        raise HomeError("bad_file", f"{name}: cannot write") from None
    _emit(args, out, {"written": args.output}, [f"written: {name}"])
    return 0


def _ids(args: argparse.Namespace, out: TextIO, key: str, ids: list[str]) -> int:
    _emit(args, out, {key: ids}, [f"{key}: {output.clean(' '.join(ids))}"])
    return 0


def _remove(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    return _ids(args, out, "removed", client.catalogue.remove(args.ids))


def _hide(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    changed = client.catalogue.hide(args.ids, not args.off)
    return _ids(args, out, "shown" if args.off else "hidden", changed)


def _edit(client: Any, args: argparse.Namespace, out: TextIO) -> int:
    entry = client.catalogue.edit(args.id, label=args.label, icon=args.icon, group=args.group)
    _emit(args, out, {"entry": entry}, [clitext.entry_line(entry, state=False)])
    return 0


_ACTIONS = {
    "ls": _ls,
    "show": _show,
    "state": _state,
    "do": _do,
    "status": _status,
    "import": _import,
    "discover": _discover,
    "export": _export,
    "remove": _remove,
    "hide": _hide,
    "edit": _edit,
}
