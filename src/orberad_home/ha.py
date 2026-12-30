"""Settings, the token file and a small client of Home Assistant's REST API.

The token goes only to the configured address: no proxy is used and no redirect is
followed. Errors are fixed texts that hold neither the token nor the address.
"""

from __future__ import annotations

import http.client
import json
import math
import os
import stat
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from orberad_home.errors import HomeError

STATE_TTL = 10.0
MAX_ANSWER = 8 * 1024 * 1024
MAX_TOKEN = 4096
NOT_CONFIGURED = (
    "Home Assistant is not set up: set url and token_file in [plugins.home] of config.toml"
)
BAD_URL = "url must be http:// or https:// with a host, without user, query or fragment"
_TOKEN_REASONS = {
    "missing": "it does not exist",
    "unreadable": "it cannot be read",
    "empty": "it is empty",
    "too large": "it is too large",
    "not one line": "it holds more than one line",
    "bad characters": "the token holds spaces or unprintable characters",
}


def _visible(text: str) -> bool:
    """Printable ASCII without spaces."""
    return all(33 <= ord(c) <= 126 for c in text)


def _url(value: object) -> tuple[str, str]:
    """(normalised url, "") or ("", "missing" | "invalid")."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return "", "missing"
    if not isinstance(value, str):
        return "", "invalid"
    url = value.strip()
    if not _visible(url) or any(c in url for c in "?#\\"):
        return "", "invalid"
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises for a port that is no number
        good = parts.scheme in ("http", "https") and parts.hostname and "@" not in parts.netloc
    except ValueError:
        return "", "invalid"
    return (url.rstrip("/"), "") if good else ("", "invalid")


def _number(value: object, default: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        return default
    return float(value)


@dataclass(frozen=True)
class Settings:
    url: str  # without a trailing "/", or "" when missing or invalid
    url_problem: str  # "" | "missing" | "invalid"
    token_file: str
    timeout_s: float
    poll_s: float

    @classmethod
    def from_view(cls, view: Mapping[str, Any]) -> Settings:
        url, problem = _url(view.get("url"))
        token_file = view.get("token_file")
        poll = _number(view.get("poll_s"), 15.0)
        return cls(
            url=url,
            url_problem=problem,
            token_file=token_file if isinstance(token_file, str) else "",
            timeout_s=min(30.0, max(1.0, _number(view.get("timeout_s"), 6.0))),
            poll_s=0.0 if poll <= 0 else min(3600.0, max(5.0, poll)),
        )


def read_token(path: str) -> tuple[str | None, str]:
    """(token, "") or (None, reason). The content of a refused file is never reported."""
    if not path:
        return None, "missing"
    try:
        # non-blocking, so that a pipe named here cannot hang the caller
        fd = os.open(os.path.expanduser(path), os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None, "unreadable"
            raw = handle.read(MAX_TOKEN + 1)
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError):
        return None, "unreadable"
    if len(raw) > MAX_TOKEN:
        return None, "too large"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, "bad characters"
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if not lines:
        return None, "empty"
    if len(lines) > 1:
        return None, "not one line"
    if not _visible(lines[0]):
        return None, "bad characters"
    return lines[0], ""


def token_shared(path: str) -> bool:
    """Whether people other than the owner of the token file may read it."""
    if not path:
        return False
    try:
        mode = os.stat(os.path.expanduser(path)).st_mode
    except (OSError, ValueError):
        return False
    return bool(mode & (stat.S_IRGRP | stat.S_IROTH))


def setup_of(settings: Settings) -> dict | None:
    """What still has to be set, or None when the address and the token are usable."""
    missing, sentences = [], []
    if settings.url_problem:
        missing.append("url")
        sentences.append(
            f"{BAD_URL}."
            if settings.url_problem == "invalid"
            else "Set url in [plugins.home] of config.toml to the address of your Home Assistant."
        )
    token, reason = read_token(settings.token_file)
    if token is None:
        missing.append("token_file")
        sentences.append(
            f"The token file cannot be used: {_TOKEN_REASONS[reason]}."
            if settings.token_file
            else "Set token_file in [plugins.home] to a file that holds a long-lived access token."
        )
    return {"missing": missing, "text": " ".join(sentences)} if missing else None


def _unreachable() -> HomeError:
    return HomeError("ha_unreachable", "home assistant unreachable")


def _redirected() -> HomeError:
    return HomeError(
        "ha_redirect", "home assistant redirected; set url to the address it redirects to"
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        fp.close()
        raise _redirected()

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _status_error(code: int) -> HomeError:
    if code in (401, 403):
        return HomeError("ha_refused", "home assistant refused the token")
    if 300 <= code < 400:
        return _redirected()
    return HomeError("ha_error", f"home assistant answered {code}")


class HomeAssistant:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def get(self, path: str) -> Any:
        return self._request(path, None)

    def post(self, path: str, body: dict) -> Any:
        return self._request(path, body)

    def ping(self) -> None:
        self._request("/api/", None)

    def _request(self, path: str, body: dict | None) -> Any:
        if not path.startswith("/api/"):
            raise ValueError("not an API path")
        token, _reason = read_token(self._settings.token_file)
        if token is None or not self._settings.url:
            setup = setup_of(self._settings) or {"missing": ["token_file"]}
            raise HomeError("not_configured", NOT_CONFIGURED, missing=setup["missing"])
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        try:
            raw = self._fetch(self._settings.url + path, data, headers)
        except urllib.error.HTTPError as error:
            error.close()
            raise _status_error(error.code) from None
        except (OSError, ValueError, http.client.HTTPException):
            raise _unreachable() from None
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            raise HomeError("ha_bad_answer", "home assistant sent no JSON") from None

    def _fetch(self, url: str, data: bytes | None, headers: dict[str, str]) -> bytes:
        timeout = self._settings.timeout_s
        # the scheme was checked by Settings: http or https only
        request = urllib.request.Request(url, data=data, headers=headers)  # noqa: S310
        deadline = time.monotonic() + timeout
        raw = bytearray()
        with self._opener.open(request, timeout=timeout) as response:
            while chunk := response.read1(65536):
                raw += chunk
                if len(raw) > MAX_ANSWER:
                    raise HomeError("ha_bad_answer", "home assistant answered too much")
                if time.monotonic() > deadline:
                    raise _unreachable()
        return bytes(raw)
