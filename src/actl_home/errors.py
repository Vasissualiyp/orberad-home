"""The plugin's own errors: a stable code, a fixed text, an HTTP status and a CLI exit code."""

from __future__ import annotations

from agentctl_core.kernel.errors import ActlError

CODES: dict[str, tuple[int, int]] = {  # code -> (HTTP status, CLI exit)
    "not_configured": (503, 2),
    "not_found": (404, 4),
    "read_only": (400, 2),
    "bad_request": (400, 2),
    "bad_file": (400, 2),
    "yaml_missing": (400, 2),
    "ha_unreachable": (502, 1),
    "ha_refused": (502, 1),
    "ha_error": (502, 1),
    "ha_bad_answer": (502, 1),
    "ha_redirect": (502, 1),
}


class HomeError(ActlError):
    """A refusal or a Home Assistant problem with a fixed text.

    It never carries the token, the URL or text that came from upstream.
    """

    def __init__(self, code: str, message: str, **extra: object) -> None:
        super().__init__(message)
        self.code, self.message, self.extra = code, message, dict(extra)
        self.status, self.exit = CODES[code]
