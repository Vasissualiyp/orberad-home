"""The stored catalogue. Every write is validated as a whole before it reaches the disk."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any

from agentctl_core.kernel import log
from agentctl_core.kernel.errors import Conflict
from agentctl_core.kernel.store import JsonStore

from actl_home.errors import HomeError
from actl_home.rules import (
    DROPPED_FIELDS,
    MAX_ENTRIES,
    MAX_GROUPS,
    TEXT_LIMIT,
    check_entry,
    clean_text,
    upgrade_colour_button,
)

EXPORT_FORMAT = "actl-home"
CHANGED = "the catalogue changed meanwhile: run the command again"


def _log() -> logging.Logger:
    return log.get("home")


def _order(names: Sequence[object], entries: Sequence[dict]) -> list[str]:
    """Group names in the given order, then those only entries name; unused ones are dropped."""
    used = {entry["group"] for entry in entries}
    ordered = dict.fromkeys(
        [clean_text(name, TEXT_LIMIT) for name in names] + [e["group"] for e in entries]
    )
    return [name for name in ordered if name in used]


def _check_caps(entries: Sequence[dict], groups: Sequence[str]) -> None:
    if len(entries) > MAX_ENTRIES or len(groups) > MAX_GROUPS:
        raise HomeError(
            "bad_request",
            f"the catalogue holds at most {MAX_ENTRIES} entries and {MAX_GROUPS} groups",
        )


def _validated(result: dict) -> dict:
    """The object to store for a planned result, or a refusal."""
    entries: dict[str, dict] = {}
    for raw in result["entries"]:
        entry, why = check_entry(raw)
        if entry is None or entry["id"] in entries:
            raise HomeError("bad_request", f"invalid entry: {why or 'duplicate id'}")
        entries[entry["id"]] = entry
    listed = list(entries.values())
    groups = _order(result["groups"], listed)
    _check_caps(listed, groups)
    return {"groups": groups, "entries": listed}


def _not_found() -> HomeError:
    return HomeError("not_found", "no such entry")


def _strip(raw: dict) -> dict:
    return {k: v for k, v in raw.items() if k not in DROPPED_FIELDS}


def _skip(skipped: list, where: str, why: str) -> None:
    skipped.append({"where": where, "why": why})


def _apply_patches(stored: dict[str, dict], patches: dict, skipped: list) -> dict[str, dict]:
    result = dict(stored)
    for entry_id, patch in patches.items():
        where = f"entry {clean_text(str(entry_id), 90) or '?'}"
        if patch is None:
            result.pop(entry_id, None)
        elif not isinstance(patch, dict):
            _skip(skipped, where, "a patch is an object or null")
        elif patch.get("id", entry_id) != entry_id:
            _skip(skipped, where, "the id does not match its key")
        else:
            merged = {**result.get(entry_id, {}), **_strip(patch), "id": entry_id}
            entry, why = check_entry(upgrade_colour_button(merged))
            if entry is None:
                _skip(skipped, where, why)
            else:
                result[entry_id] = entry
    return result


def _apply_entries(
    stored: dict[str, dict], incoming: Sequence, skipped: list, *, replace: bool
) -> dict[str, dict]:
    latest: dict[str, dict] = {}  # in the order of the occurrence that wins
    for number, raw in enumerate(incoming, 1):
        entry_id = raw.get("id") if isinstance(raw, dict) else None
        if not isinstance(entry_id, str):
            _skip(skipped, f"entry number {number}", "no id")
            continue
        if latest.pop(entry_id, None) is not None:
            _skip(skipped, f"entry {clean_text(entry_id, 90) or '?'}", "duplicate id")
        latest[entry_id] = raw
    result = {} if replace else dict(stored)
    for entry_id, raw in latest.items():
        base = {} if replace else stored.get(entry_id, {})
        entry, why = check_entry(upgrade_colour_button({**base, **_strip(raw)}))
        if entry is None:
            _skip(skipped, f"entry {clean_text(entry_id, 90) or '?'}", why)
            if entry_id in stored:
                result[entry_id] = stored[entry_id]
        else:
            result[entry_id] = entry
    return result


class Catalogue:
    """The owner's buttons, kept in the plugin's store."""

    def __init__(self, store: JsonStore) -> None:
        self._store = store
        self._reported: set[str] = set()

    def _parse(self, stored: dict) -> dict:
        entries: dict[str, dict] = {}
        raw_entries = stored.get("entries")
        for raw in raw_entries if isinstance(raw_entries, list) else []:
            entry, why = check_entry(raw)
            if entry is not None and entry["id"] not in entries:
                entries[entry["id"]] = entry
                continue
            name = str(raw.get("id") if isinstance(raw, dict) else None)[:90]
            if name not in self._reported:
                self._reported.add(name)
                _log().warning("home: stored entry %r left out: %s", name, why or "duplicate id")
        listed = list(entries.values())
        names = stored.get("groups")
        groups = _order(names if isinstance(names, list) else [], listed)
        return {"rev": stored["rev"], "groups": groups, "entries": listed}

    def read(self) -> dict:
        return self._parse(self._store.read())

    def entries(self, *, include_hidden: bool = False) -> list[dict]:
        return [e for e in self.read()["entries"] if include_hidden or not e["hidden"]]

    def groups(self) -> list[str]:
        """The groups that have a listed entry, in order."""
        data = self.read()
        return _order(data["groups"], [e for e in data["entries"] if not e["hidden"]])

    def get(self, entry_id: str, *, include_hidden: bool = False) -> dict:
        for entry in self.entries(include_hidden=include_hidden):
            if entry["id"] == entry_id:
                return entry
        raise _not_found()

    def plan(self, incoming: dict, *, replace: bool = False) -> dict:
        """What importing `incoming` would do; writes nothing."""
        current = self.read()
        stored = {e["id"]: e for e in current["entries"]}
        skipped = list(incoming.get("skipped") or [])
        patches = incoming.get("patches")
        if patches is not None:
            if replace:
                raise HomeError(
                    "bad_request", "--replace needs a full catalogue, not an override file"
                )
            result = _apply_patches(stored, patches, skipped)
        else:
            result = _apply_entries(stored, incoming["entries"], skipped, replace=replace)
        entries = list(result.values())
        names = [] if replace else list(current["groups"])
        groups = _order(names + list(incoming.get("groups") or []), entries)
        _check_caps(entries, groups)
        change = [i for i, e in result.items() if i in stored and stored[i] != e]
        add = [i for i in result if i not in stored]
        return {
            "rev": current["rev"],
            "replace": replace,
            "add": add,
            "change": change,
            "remove": [i for i in stored if i not in result],
            "same": len(result) - len(add) - len(change),
            "skipped": skipped,
            "result": {"groups": groups, "entries": entries},
        }

    def apply(self, plan: dict) -> dict:
        """Write a plan, unless the catalogue changed since it was made."""
        data = _validated(plan["result"])
        try:
            saved = self._store.update(lambda _current: data, expect_rev=plan["rev"])
        except Conflict as conflict:
            raise Conflict(conflict.current, CHANGED) from None
        return {**plan, "rev": saved["rev"]}

    def _change(self, change: Callable[[dict[str, dict]], None]) -> None:
        def update(current: dict) -> dict:
            data = self._parse(current)
            entries = {e["id"]: e for e in data["entries"]}
            change(entries)
            return _validated({"groups": data["groups"], "entries": list(entries.values())})

        self._store.update(update)

    def remove(self, ids: Sequence[str]) -> list[str]:
        wanted = list(dict.fromkeys(ids))

        def change(entries: dict[str, dict]) -> None:
            if any(i not in entries for i in wanted):
                raise _not_found()
            for entry_id in wanted:
                del entries[entry_id]

        if wanted:
            self._change(change)
        return wanted

    def hide(self, ids: Sequence[str], hidden: bool = True) -> list[str]:
        wanted = list(dict.fromkeys(ids))

        def change(entries: dict[str, dict]) -> None:
            if any(i not in entries for i in wanted):
                raise _not_found()
            for entry_id in wanted:
                entries[entry_id] = {**entries[entry_id], "hidden": hidden}

        if wanted:
            self._change(change)
        return wanted

    def edit(
        self,
        entry_id: str,
        *,
        label: str | None = None,
        icon: str | None = None,
        group: str | None = None,
    ) -> dict:
        given = {"label": label, "icon": icon, "group": group}
        fields: dict[str, Any] = {k: v for k, v in given.items() if v is not None}
        if not fields:
            raise HomeError("bad_request", "nothing to change")
        edited: dict = {}

        def change(entries: dict[str, dict]) -> None:
            if entry_id not in entries:
                raise _not_found()
            entry, why = check_entry({**entries[entry_id], **fields})
            if entry is None:
                raise HomeError("bad_request", why)
            entries[entry_id] = entry
            edited.update(entry)

        self._change(change)
        return edited

    def export(self) -> dict:
        data = self.read()
        return {
            "format": EXPORT_FORMAT,
            "version": 1,
            "groups": data["groups"],
            "entries": data["entries"],
        }
