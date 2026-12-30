"""The HTTP handlers of the plugin, on top of the `home.client` service."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.errors import REFUSED_CODES, Refused
from agentctl_core.web.http import HttpError, Request

from actl_home.errors import HomeError
from actl_home.rules import ID_RE

DO_FIELDS = frozenset({"id", "brightness", "color_temp_kelvin", "hs_color", "via"})


def _client(req: Request) -> Any:
    return req.app.services.require("home.client", ">=1,<2")


def _http(err: HomeError) -> HttpError:
    return HttpError(err.status, err.code, err.message, **err.extra)


def _flag(req: Request, name: str) -> bool:
    values = req.query.get(name)
    if not values:
        return False
    if tuple(values) != ("1",):
        raise HttpError(400, "bad_request", f"{name} must be 1 or absent")
    return True


def listing(req: Request) -> dict:
    include_hidden = _flag(req, "all")
    try:
        return _client(req).listing(include_hidden=include_hidden)
    except HomeError as err:
        raise _http(err) from None


def states(req: Request) -> dict:
    force = _flag(req, "force")
    try:
        return _client(req).states(force=force)
    except HomeError as err:
        raise _http(err) from None


def press(req: Request) -> dict:
    """Run one catalogue entry. Every outcome leaves exactly one audit line."""
    body = req.json
    given = body.get("id") if isinstance(body, dict) else None
    entry_id = given if isinstance(given, str) and ID_RE.fullmatch(given) else None
    entity = None
    result, code = "error", "internal"
    try:
        client = _client(req)
        if entry_id is not None:
            entity = _entity_of(client, entry_id)
        answer = _press(client, req, body)
        result, code = "ok", None
        return answer
    except HomeError as err:
        result, code = _outcome(err.status), err.code
        raise _http(err) from None
    except HttpError as err:
        result, code = _outcome(err.status), err.code
        raise
    except Refused as err:
        result, code = _outcome(REFUSED_CODES.get(err.code, (403, 3))[0]), err.code
        raise
    finally:
        req.app.audit.write(
            "home.do",
            result=result,
            actor=req.actor,
            device_name=req.device.name if req.device else None,
            address=req.client,
            target=entry_id,
            args={"entity": entity},
            code=code,
        )


def _outcome(status: int) -> str:
    return "denied" if status == 403 else "error"


def _entity_of(client: Any, entry_id: str) -> str | None:
    """The entity of an entry, for the audit line only; a failure here must not stop a press."""
    try:
        return client.entry(entry_id)["entity"]
    except Exception:
        return None


def _press(client: Any, req: Request, body: Any) -> dict:
    if not isinstance(body, dict):
        raise HttpError(400, "bad_request", "the body must be an object")
    unknown = sorted(set(body) - DO_FIELDS)
    if unknown:
        raise HttpError(400, "bad_request", f"unknown field {unknown[0]}")
    if not isinstance(body.get("id"), str):
        raise HttpError(404, "not_found", "no such entry")
    return client.do(
        body["id"],
        actor=req.actor,
        brightness=body.get("brightness"),
        color_temp_kelvin=body.get("color_temp_kelvin"),
        hs_color=body.get("hs_color"),
    )
