import json
import sys

import pytest

from fake_ha import FakeHA
from orberad_home.errors import HomeError
from orberad_home.importers import DEFAULT_DOMAINS, MAX_FILE, from_json, from_states, read_file
from orberad_home.rules import check_entry

DECK = """
pages:
  - name: Living room
    buttons:
      - special_type: next-page
      - entity_id: input_number.deck_brightness
        service: input_number.set_value
      - entity_id: light.example_lamp
        service: light.turn_on
        text: "Desk\\n{{ states('sensor.x') }}"
        icon_mdi: lamp
        service_data:
          entity_id: light.example_lamp
          rgb_color: [10, 20, 30]
          color_temp_kelvin: 3000
      - entity_id: sensor.living_room_temperature
        service: light.toggle
        service_data:
          entity_id: light.example_lamp
        text: Desk
      - text: just a clock
      - entity_id: sensor.living_room_temperature
        icon_mdi: "{{ 'x' }}"
      - entity_id: light.example_lamp
        service: light.turn_on
        service_data:
          entity_id: light.example_lamp
          transition: 2
  - name: Kitchen
    buttons:
      - service: rest_command.kettle
      - entity_id: switch.example_plug
        service: switch.toggle
      - service: homeassistant.restart
        text: Restart
  - name: Deck
    buttons:
      - entity_id: switch.example_plug
        service: switch.toggle
"""


def test_streamdeck(tmp_path):
    pytest.importorskip("yaml")
    path = tmp_path / "deck.yaml"
    path.write_text(DECK, encoding="utf-8")
    incoming = read_file(str(path), skip_pages=["Deck"])
    assert incoming["patches"] is None
    assert incoming["groups"] == ["Living room", "Kitchen"]
    entries = {e["id"]: e for e in incoming["entries"]}
    assert list(entries) == [
        "living-room.desk",
        "living-room.desk-2",
        "living-room.living-room-temperature",
        "kitchen.kettle",
        "kitchen.example-plug",
    ]
    desk = entries["living-room.desk"]
    assert desk["label"] == "Desk"
    assert desk["icon"] == "lamp"
    assert desk["data"] == {"rgb_color": [10, 20, 30], "color_temp_kelvin": 3000}
    assert desk["adjust"] == {
        "brightness": [1, 255],
        "color_temp_kelvin": [2000, 6500],
        "hs_color": True,
    }
    second = entries["living-room.desk-2"]
    assert second["target"] == "light.example_lamp"
    assert second["entity"] == "sensor.living_room_temperature"
    assert second["adjust"] is None
    sensor = entries["living-room.living-room-temperature"]
    assert (sensor["kind"], sensor["service"]) == ("sensor", None)
    assert "icon" not in sensor
    kettle = entries["kitchen.kettle"]
    assert (kettle["kind"], kettle["target"], kettle["label"]) == ("command", None, "Kettle")
    assert all(check_entry(e)[0] for e in entries.values())
    assert incoming["skipped"] == [
        {
            "where": "page Living room, button 7",
            "why": "service_data key transition is not supported",
        },
        {
            "where": "page Kitchen, button 3",
            "why": "service homeassistant.restart is not allowed",
        },
    ]
    assert "Deck" in read_file(str(path))["groups"]


def test_yaml_missing(tmp_path, monkeypatch):
    path = tmp_path / "deck.yml"
    path.write_text(DECK, encoding="utf-8")
    monkeypatch.setitem(sys.modules, "yaml", None)
    with pytest.raises(HomeError) as caught:
        read_file(str(path))
    assert caught.value.code == "yaml_missing"
    assert "pip install pyyaml" in caught.value.message


def test_json_forms(tmp_path):
    path = tmp_path / "c.json"
    colour = {
        "id": "a.b",
        "kind": "light",
        "service": "light.turn_on",
        "target": "light.example_lamp",
        "data": {"rgb_color": [1, 2, 3]},
        "adjust": {"brightness": [1, 255]},
        "anchor": [1],
        "x": 1,
        "source": "elsewhere",
    }
    path.write_text(json.dumps({"other": True, "entries": [colour, 5]}), encoding="utf-8")
    incoming = read_file(str(path))
    (entry,) = incoming["entries"]
    assert entry["adjust"] == {"brightness": [1, 255], "hs_color": True}
    assert not {"anchor", "x", "source"} & set(entry)
    assert incoming["skipped"] == [{"where": "entry number 2", "why": "not an object"}]
    override = from_json({"entries": {"a.b": None}})
    assert override["patches"] == {"a.b": None} and override["entries"] == []


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("big.json", b" " * (MAX_FILE + 1)),
        ("latin.json", b'{"entries": ["\xff"]}'),
        ("broken.json", b"{"),
        ("shape.json", b"[1]"),
        ("broken.yaml", b"a: [1"),
        ("shape.yaml", b"just text"),
        ("catalogue.txt", b"{}"),
    ],
)
def test_bad_files(tmp_path, name, content):
    if name.endswith(".yaml"):
        pytest.importorskip("yaml")
    path = tmp_path / name
    path.write_bytes(content)
    with pytest.raises(HomeError) as caught:
        read_file(str(path))
    assert caught.value.code == "bad_file"
    assert caught.value.message.startswith(f"{name}: ")
    assert str(tmp_path) not in caught.value.message


def test_missing_file(tmp_path):
    with pytest.raises(HomeError) as caught:
        read_file(str(tmp_path / "none.json"))
    assert caught.value.code == "bad_file"


@pytest.fixture
def rows():
    fake = FakeHA()
    try:
        yield [fake.row(entity) for entity in fake.states]
    finally:
        fake.close()


def test_discovery_defaults(rows):
    incoming = from_states(rows, DEFAULT_DOMAINS)
    entries = {e["id"]: e for e in incoming["entries"]}
    assert list(entries) == [
        "light.example-lamp",
        "light.reading-light",
        "scene.evening",
        "script.good-night",
        "switch.example-plug",
    ]
    assert incoming["groups"] == ["Lights", "Scenes", "Scripts", "Switches"]
    lamp = entries["light.example-lamp"]
    assert (lamp["label"], lamp["service"]) == ("Example lamp", "light.toggle")
    assert lamp["adjust"] == {
        "brightness": [1, 255],
        "color_temp_kelvin": [2000, 6500],
        "hs_color": True,
    }
    assert entries["light.reading-light"]["adjust"] is None
    assert entries["light.reading-light"]["label"] == "Reading light"
    assert entries["scene.evening"]["service"] == "scene.turn_on"
    assert all(check_entry(e)[0] for e in entries.values())


def test_discovery_of_chosen_domains(rows):
    incoming = from_states(rows, ["sensor", "binary_sensor", "input_boolean", "automation"])
    entries = {e["id"]: e for e in incoming["entries"]}
    assert entries["input-boolean.guest-mode"]["group"] == "Toggles"
    assert entries["automation.porch-light"]["service"] == "automation.toggle"
    door = entries["binary-sensor.front-door"]
    assert (door["kind"], door["service"], door["group"]) == ("sensor", None, "Sensors")
    assert all(check_entry(e)[0] for e in entries.values())
    with pytest.raises(HomeError) as caught:
        from_states(rows, ["lock"])
    assert caught.value.code == "bad_request"


@pytest.mark.parametrize(
    ("attributes", "expected"),
    [
        ({"supported_color_modes": ["brightness"]}, {"brightness": [1, 255]}),
        (
            {
                "supported_color_modes": ["color_temp"],
                "min_color_temp_kelvin": 1000,
                "max_color_temp_kelvin": 10000,
            },
            {"brightness": [1, 255], "color_temp_kelvin": [1500, 9000]},
        ),
        (
            {"supported_color_modes": ["color_temp"], "min_color_temp_kelvin": 9500},
            {"brightness": [1, 255]},
        ),
        ({"supported_color_modes": ["rgbww"]}, {"brightness": [1, 255], "hs_color": True}),
        ({}, None),
    ],
)
def test_discovered_light_adjustments(attributes, expected):
    row = {"entity_id": "light.a", "attributes": attributes}
    assert from_states([row], ["light"])["entries"][0]["adjust"] == expected


def test_discovery_collisions():
    rows = [{"entity_id": "light.a_b"}, {"entity_id": "light.a__b"}]
    ids = [e["id"] for e in from_states(rows, ["light"])["entries"]]
    assert ids == ["light.a-b", "light.a-b-2"]
