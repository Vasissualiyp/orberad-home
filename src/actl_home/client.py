"""The service `home.client`: the catalogue, live states and presses by catalogue id."""

from __future__ import annotations

import copy
import logging
import threading
from collections.abc import Mapping, Sequence
from typing import Any

from agentctl_core.kernel.clock import Clock, SystemClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.types import Actor, Event

from actl_home.catalogue import Catalogue
from actl_home.errors import HomeError
from actl_home.ha import (
    NOT_CONFIGURED,
    STATE_TTL,
    HomeAssistant,
    Settings,
    read_token,
    setup_of,
    token_shared,
)
from actl_home.importers import DISCOVER_DOMAINS, from_states
from actl_home.rules import payload, public_row, slim_state

RETRY_AFTER = 5.0
EVENT_ENTITIES = 50


def _rows_by_entity(rows: object, wanted: set[str]) -> dict[str, dict]:
    if not isinstance(rows, list):
        return {}
    return {
        row["entity_id"]: slim_state(row)
        for row in rows
        if isinstance(row, dict)
        and isinstance(row.get("entity_id"), str)
        and row["entity_id"] in wanted
    }


class HomeClient:
    """The service `home.client`, version 1.0 (README "For other plugins")."""

    version = "1.0"

    def __init__(
        self,
        *,
        settings: Mapping[str, Any],
        store: JsonStore,
        bus: Any,
        log: logging.Logger,
        clock: Clock | None = None,
    ) -> None:
        self._settings = Settings.from_view(settings)
        self._clock = clock or SystemClock()
        self._bus = bus
        self._log = log
        self._ha = HomeAssistant(self._settings)
        self.catalogue = Catalogue(store)
        self._lock = threading.Lock()  # guards the cache and is held while states are fetched
        self._states: dict[str, dict] = {}
        self._asked: set[str] = set()  # the entities the last good fetch looked for
        self._fetched_at: float | None = None
        self._failed_at: float | None = None
        self._error: str | None = None
        self._rev = 0

    def setup(self) -> dict | None:
        return setup_of(self._settings)

    def _require(self) -> None:
        setup = self.setup()
        if setup:
            raise HomeError("not_configured", NOT_CONFIGURED, missing=setup["missing"])

    def _entities(self, *, include_hidden: bool = True) -> set[str]:
        entries = self.catalogue.entries(include_hidden=include_hidden)
        return {e["entity"] for e in entries if e["entity"]}

    def _publish(self, changed: Sequence[str]) -> None:
        data = {"rev": self._rev, "entities": list(changed[:EVENT_ENTITIES])}
        try:
            self._bus.publish(Event("home.changed", data, origin="plugin:home"))
        except Exception as error:  # publishing must never break a press
            self._log.warning("home: event not published: %s", type(error).__name__)

    def _store_states(self, new: dict[str, dict], gone: set[str]) -> list[str]:
        """Update the cache (the lock is held); returns the entities that differ."""
        changed = [e for e, state in new.items() if self._states.get(e) != state]
        changed += [e for e in gone if e in self._states]
        for entity in gone:
            self._states.pop(entity, None)
        self._states.update(new)
        if changed:
            self._rev += 1
        return sorted(changed)

    def _fetch(self, wanted: set[str], force: bool) -> list[str]:
        """Ask for the states when the cache is old (the lock is held)."""
        for entity in set(self._states) - wanted:
            del self._states[entity]
        if not wanted:
            self._error = None
            return []
        now = self._clock.monotonic()
        if self._failed_at is not None and now - self._failed_at < RETRY_AFTER:
            return []
        fresh = self._fetched_at is not None and now - self._fetched_at < STATE_TTL
        if fresh and not force and wanted <= self._asked and self._error is None:
            return []
        try:
            rows = self._ha.get("/api/states")
            if not isinstance(rows, list):
                raise HomeError("ha_bad_answer", "home assistant sent no list of states")
        except HomeError as error:
            self._failed_at = self._clock.monotonic()
            self._error = error.message
            self._log.info("home: %s", error.code)
            return []
        new = _rows_by_entity(rows, wanted)
        self._failed_at, self._error = None, None
        self._fetched_at, self._asked = self._clock.monotonic(), wanted
        return self._store_states(new, wanted - set(new))

    def _current(self, force: bool, wanted: set[str]) -> tuple[dict, list[str]]:
        with self._lock:
            worked = self._error is None
            changed = self._fetch(wanted, force)
            # open pages must also learn that the states have stopped or started being live
            turned = worked != (self._error is None)
            if turned and not changed:
                self._rev += 1
            answer = {
                "ok": self._error is None,
                "error": self._error,
                "rev": self._rev,
                "states": copy.deepcopy(self._states),
            }
        if changed or turned:
            self._publish(changed)
        return answer, changed

    def listing(self, *, force: bool = False, include_hidden: bool = False) -> dict:
        setup = self.setup()
        data = self.catalogue.read()
        entries = [e for e in data["entries"] if include_hidden or not e["hidden"]]
        if setup:
            current = {"ok": False, "error": None, "rev": self._rev, "states": {}}
        else:
            wanted = {e["entity"] for e in data["entries"] if e["entity"]}
            current, _changed = self._current(force, wanted)
        used = {e["group"] for e in entries}
        return {
            "configured": setup is None,
            "setup": setup,
            "ok": current["ok"],
            "error": current["error"],
            "rev": current["rev"],
            "groups": [g for g in data["groups"] if g in used],
            "entries": [public_row(e, current["states"].get(e["entity"])) for e in entries],
        }

    def entry(self, entry_id: str) -> dict:
        return public_row(self.catalogue.get(entry_id), None)

    def states(self, *, force: bool = False) -> dict:
        self._require()
        answer, _changed = self._current(force, self._entities())
        # the cache also follows hidden entries; callers see only the listed ones
        shown = self._entities(include_hidden=False)
        answer["states"] = {e: s for e, s in answer["states"].items() if e in shown}
        return answer

    def do(
        self,
        entry_id: str,
        *,
        actor: Actor,
        brightness: int | None = None,
        color_temp_kelvin: int | None = None,
        hs_color: list[float] | None = None,
    ) -> dict:
        """Press the entry `entry_id` on behalf of a person."""
        if actor.agent is not None:
            raise Refused(
                "inside_agent", "home controls are pressed by a person, not from inside an agent"
            )
        if actor.human is not True:
            raise Refused("human_only", "home controls need a person's click")
        self._require()
        entry = self.catalogue.get(entry_id)
        service, data = payload(
            entry, brightness=brightness, color_temp_kelvin=color_temp_kelvin, hs_color=hs_color
        )
        domain, name = service.split(".", 1)
        try:
            rows = self._ha.post(f"/api/services/{domain}/{name}", data)
        except HomeError as error:
            self._log.info("home: %s", error.code)
            raise
        entity = entry["entity"]
        answered = _rows_by_entity(rows, self._entities())
        with self._lock:
            changed = self._store_states(answered, set())
            if self._error is not None and not changed:
                self._rev += 1
            self._fetched_at = self._failed_at = None  # the next read asks again
            self._error = None
            rev = self._rev
        self._publish(changed)
        return {
            "ok": True,
            "id": entry["id"],
            "entity": entity,
            "service": service,
            "state": copy.deepcopy(answered.get(entity)),
            "rev": rev,
        }

    def check(
        self,
        entry_id: str,
        *,
        brightness: int | None = None,
        color_temp_kelvin: int | None = None,
        hs_color: list[float] | None = None,
    ) -> dict:
        """What `do` would call, without calling it."""
        entry = self.catalogue.get(entry_id)
        service, _data = payload(
            entry, brightness=brightness, color_temp_kelvin=color_temp_kelvin, hs_color=hs_color
        )
        return {
            "id": entry["id"],
            "label": entry["label"],
            "service": service,
            "entity": entry["entity"],
        }

    def refresh(self) -> list[str]:
        """One pass of the poll worker: the entities whose state changed. Never raises."""
        try:
            if self.setup():
                return []
            _answer, changed = self._current(True, self._entities())
            return changed
        except Exception as error:
            self._log.warning("home: refresh failed: %s", type(error).__name__)
            return []

    def discover(self, domains: Sequence[str]) -> dict:
        self._require()
        if set(domains) - set(DISCOVER_DOMAINS):
            return from_states([], domains)  # raises, before anything is asked
        return from_states(self._ha.get("/api/states"), domains)

    def status(self) -> dict:
        setup = self.setup()
        token, reason = read_token(self._settings.token_file)
        reachable, error = None, None
        if setup is None:
            try:
                self._ha.ping()
                reachable = True
            except HomeError as problem:
                reachable, error = False, problem.message
                self._log.info("home: %s", problem.code)
        entries = self.catalogue.entries(include_hidden=True)
        return {
            "configured": setup is None,
            "setup": setup,
            "url": self._settings.url_problem or "ok",
            "token": "ok" if token is not None else reason,
            "token_file": self._settings.token_file,
            "token_shared": token_shared(self._settings.token_file),
            "reachable": reachable,
            "error": error,
            "entries": len(entries),
            "hidden": sum(e["hidden"] for e in entries),
        }
