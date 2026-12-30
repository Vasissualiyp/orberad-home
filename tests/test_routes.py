from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor
from agentctl_core.testing.web import fake_context
from agentctl_core.web.http import HttpError, Request

from actl_home import routes
from actl_home.errors import CODES, HomeError
from fake_client import FakeClient

PERSON = Actor("web", human=True, via="click")


@pytest.fixture
def client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def app(client, isolated):
    def require(name, spec=""):
        assert (name, spec) == ("home.client", ">=1,<2")
        return client

    return fake_context(services=SimpleNamespace(require=require))


def request(app, *, body=None, query=None, actor=PERSON) -> Request:
    return Request(
        method="GET" if body is None else "POST",
        path="/api/x/home/",
        params={},
        query=query or {},
        headers={},
        body=b"",
        json=body,
        actor=actor,
        device=SimpleNamespace(name="phone"),
        listener="127.0.0.1:8790",
        client="192.0.2.10",
        origin="http://127.0.0.1:8790",
        app=app,
    )


def audit_lines(isolated) -> list[dict]:
    path = isolated / "state" / "auth" / "audit.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_listing_and_states_pass_the_flags(app, client):
    routes.listing(request(app))
    routes.listing(request(app, query={"all": ("1",)}))
    routes.states(request(app))
    routes.states(request(app, query={"force": ("1",)}))
    assert client.calls == [
        ("listing", {"force": False, "include_hidden": False}),
        ("listing", {"force": False, "include_hidden": True}),
        ("states", {"force": False}),
        ("states", {"force": True}),
    ]


@pytest.mark.parametrize("values", [("0",), ("yes",), ("",), ("1", "0")])
def test_other_flag_values_are_refused(app, client, values):
    for handler, name in ((routes.listing, "all"), (routes.states, "force")):
        with pytest.raises(HttpError) as caught:
            handler(request(app, query={name: values}))
        assert (caught.value.status, caught.value.code) == (400, "bad_request")
    assert client.calls == []


def test_a_home_error_keeps_status_code_and_extra(app, client):
    client.fail["states"] = HomeError("not_configured", "not set up", missing=["url"])
    with pytest.raises(HttpError) as caught:
        routes.states(request(app))
    error = caught.value
    assert (error.status, error.code, error.message) == (503, "not_configured", "not set up")
    assert error.extra == {"missing": ["url"]}


def test_press_runs_the_entry_and_writes_one_audit_line(app, client, isolated):
    body = {"id": "living-room.lamp", "brightness": 200, "via": "click"}
    answer = routes.press(request(app, body=body))
    assert answer["ok"] is True
    assert client.calls[-1] == (
        "do",
        {
            "entry_id": "living-room.lamp",
            "actor": PERSON,
            "brightness": 200,
            "color_temp_kelvin": None,
            "hs_color": None,
        },
    )
    (line,) = audit_lines(isolated)
    assert line["action"] == "home.do"
    assert line["result"] == "ok"
    assert line["code"] is None
    assert line["surface"] == "web"
    assert line["device_name"] == "phone"
    assert line["address"] == "192.0.2.10"
    assert line["target"] == "living-room.lamp"
    assert line["args"] == {"entity": "light.example_lamp"}
    assert "200" not in json.dumps(line["args"])


@pytest.mark.parametrize(
    ("body", "status", "code", "message"),
    [
        ({"id": "kitchen.plug", "zeta": 1, "data": 2}, 400, "bad_request", "unknown field data"),
        ({"id": 7}, 404, "not_found", "no such entry"),
        ({}, 404, "not_found", "no such entry"),
        (["kitchen.plug"], 400, "bad_request", "the body must be an object"),
    ],
)
def test_a_bad_body_presses_nothing(app, client, isolated, body, status, code, message):
    with pytest.raises(HttpError) as caught:
        routes.press(request(app, body=body))
    error = caught.value
    assert (error.status, error.code, error.message) == (status, code, message)
    assert "do" not in client.names()
    (line,) = audit_lines(isolated)
    assert (line["result"], line["code"]) == ("error", code)


def test_an_id_that_is_no_id_is_not_written_to_the_audit(app, client, isolated):
    with pytest.raises(HttpError) as caught:
        routes.press(request(app, body={"id": "../x"}))
    assert caught.value.status == CODES["not_found"][0]
    (line,) = audit_lines(isolated)
    assert line["target"] is None
    assert line["args"] == {"entity": None}
    assert line["code"] == "not_found"
    assert "entry" not in client.names()


def test_a_refusal_is_passed_on_and_audited_as_denied(app, client, isolated):
    client.fail["do"] = Refused("human_only", "home controls need a person's click")
    actor = Actor("web")
    with pytest.raises(Refused):
        routes.press(request(app, body={"id": "kitchen.plug"}, actor=actor))
    (line,) = audit_lines(isolated)
    assert (line["result"], line["code"]) == ("denied", "human_only")
    assert line["args"] == {"entity": "switch.plug"}


def test_an_unexpected_failure_is_still_audited(app, client, isolated):
    client.fail["do"] = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        routes.press(request(app, body={"id": "kitchen.plug"}))
    (line,) = audit_lines(isolated)
    assert (line["result"], line["code"]) == ("error", "internal")
    assert "boom" not in json.dumps(line)
