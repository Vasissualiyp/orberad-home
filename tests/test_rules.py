import pytest

from orberad_home.errors import HomeError
from orberad_home.rules import check_entry, clean_text, payload, public_row, slim_state, slug


def entry(service="light.turn_on", **more):
    domain = service.split(".")[0] if service else "sensor"
    base = {
        "id": "room.button",
        "kind": "command" if domain == "rest_command" else domain,
        "service": service,
    }
    if service and domain != "rest_command":
        base["target"] = f"{domain}.example"
    return {**base, **more}


def valid(raw):
    result, why = check_entry(raw)
    assert result is not None, why
    return result


ACCEPTED = [
    f"{domain}.{name}"
    for domain in ("light", "switch", "input_boolean", "script")
    for name in ("turn_on", "turn_off", "toggle")
] + [
    "scene.turn_on",
    "automation.trigger",
    "automation.turn_on",
    "automation.turn_off",
    "automation.toggle",
    "rest_command.anything_at_all",
]


@pytest.mark.parametrize("service", ACCEPTED)
def test_allowed_services(service):
    assert valid(entry(service))["service"] == service


@pytest.mark.parametrize(
    "service",
    [
        "scene.toggle",
        "light.trigger",
        "shell_command.run",
        "homeassistant.restart",
        "lock.unlock",
        "rest_command.../x",
        "rest_command.",
        "light",
        5,
    ],
)
def test_refused_services(service):
    result, why = check_entry(
        {"id": "a.b", "kind": "light", "service": service, "target": "light.example"}
    )
    assert result is None
    assert why.endswith("is not allowed")


@pytest.mark.parametrize(
    "raw",
    [
        entry("light.toggle", kind="switch"),
        entry("rest_command.x", kind="script"),
        entry("light.toggle", kind="sensor"),
        entry("light.toggle", target="switch.example"),
        entry("light.toggle", target=None),
        entry("light.toggle", target="light.Has Space"),
        entry("light.toggle", target="light.a;b"),
        entry("light.toggle", target="light.Upper"),
        entry("light.toggle", entity="light.a\n"),
        entry("rest_command.x", target="light.example"),
        entry(None),
        entry(None, entity="sensor.a", target="sensor.a"),
        entry(data={"transition": 3}),
        entry(data={"brightness": 256}),
        entry(data={"brightness_pct": 101}),
        entry(data={"brightness": True}),
        entry(data={"color_temp_kelvin": 1499}),
        entry(data={"rgb_color": [0, 0, 256]}),
        entry(data={"rgb_color": [0, 0]}),
        entry("switch.toggle", adjust={"brightness": [1, 255]}),
        entry("light.turn_off", adjust={"brightness": [1, 255]}),
        entry(adjust={"brightness": [200, 100]}),
        entry(adjust={"brightness": [0, 100]}),
        entry(adjust={"color_temp_kelvin": [1500, 9001]}),
        entry(adjust={"hs_color": False}),
        entry(adjust={"speed": [1, 2]}),
        entry(foo=1),
        entry(hidden="yes"),
        entry(label=7),
        entry(id="Room.button"),
        entry(id="room.button\n"),
        entry(id="../x"),
    ],
)
def test_refused_entries(raw):
    result, why = check_entry(raw)
    assert result is None
    assert why


def test_reasons_name_the_field():
    assert check_entry(entry(foo=1))[1] == "unknown field foo"
    assert check_entry(entry("switch.toggle", adjust={"brightness": [1, 2]}))[1] == (
        "adjust needs light.turn_on or light.toggle"
    )


def test_defaults_and_dropped_fields():
    result = valid(entry(anchor={"a": 1}, x=2, source="s", icon="", group="  "))
    assert result["group"] == "Other"
    assert result["label"] == "room.button"
    assert result["icon"] is None
    assert result["entity"] == "light.example"
    assert result["data"] == {}
    assert result["adjust"] is None
    assert result["hidden"] is False
    assert "anchor" not in result and "source" not in result


def test_text_is_cleaned():
    assert clean_text("  a\x00\x1b\x7f\x9f  b\n c ", 40) == "a b c"
    assert clean_text("x" * 50, 40) == "x" * 40
    assert clean_text("\x01 ", 40) is None
    assert clean_text(4, 40) is None


def test_public_row_has_no_target():
    row = public_row(valid(entry()), None)
    assert "target" not in row
    assert row["readonly"] is False
    assert public_row(valid(entry(None, entity="sensor.a")), None)["readonly"] is True


def test_slim_state_keeps_only_simple_known_attributes():
    state = slim_state(
        {
            "state": "s" * 100,
            "attributes": {
                "brightness": 3,
                "rgb_color": [1, 2, 3],
                "hs_color": list(range(9)),
                "color_mode": "m" * 33,
                "unit_of_measurement": {"nested": 1},
                "secret": "x",
            },
        }
    )
    assert state == {"state": "s" * 64, "attrs": {"brightness": 3, "rgb_color": [1, 2, 3]},
                     "changed": None}  # fmt: skip


def test_slug():
    assert slug("Living room!") == "living-room"
    assert slug("***") == "x"
    assert len(slug("a" * 80)) == 40


FULL = {"brightness": [1, 255], "color_temp_kelvin": [2000, 6500], "hs_color": True}


def lamp(service="light.turn_on", data=None, adjust=FULL):
    return valid(entry(service, data=data or {}, adjust=adjust))


def test_payload_plain_toggle():
    assert payload(lamp("light.toggle")) == ("light.toggle", {"entity_id": "light.example"})


@pytest.mark.parametrize(
    "adjustment", [{"brightness": 10}, {"color_temp_kelvin": 3000}, {"hs_color": [1, 2]}]
)
def test_toggle_with_an_adjustment_turns_on(adjustment):
    assert payload(lamp("light.toggle"), **adjustment)[0] == "light.turn_on"


def test_payload_brightness_replaces_percent():
    _, data = payload(lamp(data={"brightness_pct": 40}), brightness=200)
    assert data == {"brightness": 200, "entity_id": "light.example"}


def test_payload_colour_temperature_replaces_colour():
    _, data = payload(lamp(data={"rgb_color": [1, 2, 3]}), color_temp_kelvin=3000)
    assert data == {"color_temp_kelvin": 3000, "entity_id": "light.example"}


def test_payload_hs():
    _, data = payload(lamp(data={"rgb_color": [1, 2, 3]}), hs_color=[12.34, 56])
    assert data == {"hs_color": [12.3, 56.0], "entity_id": "light.example"}
    _, data = payload(lamp(data={"color_temp_kelvin": 2700}), hs_color=[0, 0])
    assert "color_temp_kelvin" not in data
    with pytest.raises(HomeError):
        payload(lamp(), hs_color=[1, 2], color_temp_kelvin=3000)


@pytest.mark.parametrize("value", [0, 256, -1, "200", 12.5, True])
def test_payload_refuses_bad_brightness(value):
    with pytest.raises(HomeError) as caught:
        payload(lamp(), brightness=value)
    assert caught.value.code == "bad_request"


@pytest.mark.parametrize(
    "adjustment",
    [
        {"color_temp_kelvin": 1999},
        {"color_temp_kelvin": 6501},
        {"hs_color": [361, 0]},
        {"hs_color": [0, 101]},
        {"hs_color": [True, 1]},
        {"hs_color": [1]},
        {"hs_color": "red"},
        {"hs_color": [float("nan"), 1]},
    ],
)
def test_payload_refuses_bad_values(adjustment):
    with pytest.raises(HomeError):
        payload(lamp(), **adjustment)


def test_payload_refuses_what_is_not_adjustable():
    with pytest.raises(HomeError) as caught:
        payload(lamp(adjust=None), brightness=10)
    assert caught.value.message == "brightness is not adjustable for this entry"
    with pytest.raises(HomeError) as caught:
        payload(valid(entry(None, entity="sensor.a")))
    assert caught.value.code == "read_only"


def test_payload_command_has_no_entity():
    assert payload(valid(entry("rest_command.x"))) == ("rest_command.x", {})
