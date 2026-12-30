import json

import pytest
from agentctl_core.kernel.errors import Conflict
from agentctl_core.kernel.store import JsonStore

from actl_home.catalogue import Catalogue
from actl_home.errors import HomeError
from actl_home.importers import from_json
from fake_ha import EXAMPLE


@pytest.fixture
def catalogue(tmp_path):
    return Catalogue(JsonStore(tmp_path / "catalogue.json"))


def load(catalogue, doc, **options):
    return catalogue.apply(catalogue.plan(from_json(doc), **options))


def plug(entry_id="kitchen.plug", **more):
    return {
        "id": entry_id,
        "group": "Kitchen",
        "kind": "switch",
        "service": "switch.toggle",
        "target": "switch.example_plug",
        **more,
    }


def test_empty(catalogue):
    assert catalogue.read() == {"rev": 0, "groups": [], "entries": []}


def test_import_and_private_file(catalogue, tmp_path):
    plan = load(catalogue, EXAMPLE)
    assert len(plan["add"]) == len(EXAMPLE["entries"])
    assert plan["rev"] == 1
    assert catalogue.groups() == EXAMPLE["groups"]
    assert (tmp_path / "catalogue.json").stat().st_mode & 0o777 == 0o600


def test_merge_keeps_stored_fields_and_hidden(catalogue):
    load(catalogue, {"entries": [plug(label="Plug", icon="P"), plug("kitchen.two")]})
    catalogue.hide(["kitchen.plug"])
    plan = load(catalogue, {"entries": [{"id": "kitchen.plug", "label": "New"}, plug("a.b")]})
    assert (plan["add"], plan["change"], plan["remove"], plan["same"]) == (
        ["a.b"],
        ["kitchen.plug"],
        [],
        1,
    )
    entry = catalogue.get("kitchen.plug", include_hidden=True)
    assert (entry["label"], entry["icon"], entry["hidden"]) == ("New", "P", True)
    ids = [e["id"] for e in catalogue.entries(include_hidden=True)]
    assert ids == ["kitchen.plug", "kitchen.two", "a.b"]


def test_replace_removes(catalogue):
    load(catalogue, {"entries": [plug(), plug("kitchen.two", label="Two")]})
    plan = load(catalogue, {"entries": [plug("a.b")]}, replace=True)
    assert plan["remove"] == ["kitchen.plug", "kitchen.two"]
    assert [e["id"] for e in catalogue.entries()] == ["a.b"]


@pytest.mark.parametrize("replace", [False, True])
def test_invalid_entry_is_skipped_and_the_stored_one_stays(catalogue, replace):
    load(catalogue, {"entries": [plug(label="Plug")]})
    bad = plug(service="homeassistant.restart")
    plan = load(catalogue, {"entries": [bad]}, replace=replace)
    assert plan["skipped"] == [
        {"where": "entry kitchen.plug", "why": "service homeassistant.restart is not allowed"}
    ]
    assert plan["remove"] == []
    assert catalogue.get("kitchen.plug")["service"] == "switch.toggle"


def test_duplicate_ids_later_wins(catalogue):
    plan = load(catalogue, {"entries": [plug(label="One"), plug(label="Two")]})
    assert catalogue.get("kitchen.plug")["label"] == "Two"
    assert plan["skipped"] == [{"where": "entry kitchen.plug", "why": "duplicate id"}]


def test_override_form(catalogue):
    load(catalogue, {"entries": [plug(), plug("kitchen.two"), plug("kitchen.three")]})
    patches = {
        "kitchen.plug": None,
        "kitchen.two": {"hidden": True},
        "kitchen.three": {"label": "Renamed"},
        "kitchen.new": plug("kitchen.new"),
        "kitchen.half": {"label": "Incomplete"},
    }
    plan = load(catalogue, {"entries": patches})
    assert plan["remove"] == ["kitchen.plug"]
    assert plan["add"] == ["kitchen.new"]
    assert [s["where"] for s in plan["skipped"]] == ["entry kitchen.half"]
    assert catalogue.get("kitchen.two", include_hidden=True)["hidden"]
    assert catalogue.get("kitchen.three")["label"] == "Renamed"
    with pytest.raises(HomeError) as caught:
        catalogue.plan(from_json({"entries": patches}), replace=True)
    assert caught.value.message == "--replace needs a full catalogue, not an override file"


def test_caps(catalogue):
    many = [plug(f"kitchen.p{n}") for n in range(501)]
    with pytest.raises(HomeError) as caught:
        load(catalogue, {"entries": many})
    assert caught.value.code == "bad_request"
    groups = [plug(f"kitchen.p{n}", group=f"G{n}") for n in range(51)]
    with pytest.raises(HomeError):
        load(catalogue, {"entries": groups})
    assert catalogue.read()["rev"] == 0
    load(catalogue, {"entries": many[:500]})
    with pytest.raises(HomeError):
        load(catalogue, {"entries": [plug("one.more")]})


def test_group_order_and_empty_groups(catalogue):
    load(
        catalogue,
        {
            "groups": ["B", "Unused", "A"],
            "entries": [plug("x.a", group="A"), plug("x.b", group="B"), plug("x.c", group="C")],
        },
    )
    assert catalogue.read()["groups"] == ["B", "A", "C"]
    catalogue.hide(["x.a"])
    assert catalogue.groups() == ["B", "C"]
    assert catalogue.read()["groups"] == ["B", "A", "C"]
    catalogue.remove(["x.b"])
    assert catalogue.read()["groups"] == ["A", "C"]


def test_conflict_between_plan_and_apply(catalogue):
    load(catalogue, {"entries": [plug()]})
    plan = catalogue.plan(from_json({"entries": [plug("a.b")]}))
    catalogue.edit("kitchen.plug", label="Other label")
    with pytest.raises(Conflict) as caught:
        catalogue.apply(plan)
    assert str(caught.value) == "the catalogue changed meanwhile: run the command again"
    assert [e["id"] for e in catalogue.entries()] == ["kitchen.plug"]


def test_export_round_trip(catalogue, tmp_path):
    load(catalogue, EXAMPLE)
    catalogue.hide(["kitchen.plug"])
    exported = json.loads(json.dumps(catalogue.export()))
    assert exported["format"] == "actl-home" and exported["version"] == 1
    other = Catalogue(JsonStore(tmp_path / "other.json"))
    load(other, exported, replace=True)
    assert other.export() == exported
    plan = catalogue.plan(from_json(exported), replace=True)
    assert plan["add"] == plan["change"] == plan["remove"] == []


def test_edit_hide_remove(catalogue):
    load(catalogue, {"entries": [plug(label="Plug", icon="P")]})
    edited = catalogue.edit("kitchen.plug", label="L", icon="", group="Hall")
    assert (edited["label"], edited["icon"], edited["group"]) == ("L", None, "Hall")
    assert catalogue.groups() == ["Hall"]
    with pytest.raises(HomeError) as caught:
        catalogue.edit("kitchen.plug")
    assert caught.value.message == "nothing to change"
    rev = catalogue.read()["rev"]
    for call in (
        lambda: catalogue.remove(["kitchen.plug", "no.such"]),
        lambda: catalogue.hide(["kitchen.plug", "no.such"]),
        lambda: catalogue.edit("no.such", label="x"),
    ):
        with pytest.raises(HomeError) as caught:
            call()
        assert caught.value.code == "not_found"
    assert catalogue.read()["rev"] == rev
    assert catalogue.hide(["kitchen.plug"]) == ["kitchen.plug"]
    with pytest.raises(HomeError):
        catalogue.get("kitchen.plug")
    catalogue.hide(["kitchen.plug"], False)
    assert catalogue.remove(["kitchen.plug"]) == ["kitchen.plug"]
    assert catalogue.entries(include_hidden=True) == []


def test_invalid_stored_entry_is_left_out(tmp_path):
    store = JsonStore(tmp_path / "c.json")
    store.write({"groups": [], "entries": [plug(), {"id": "a.b", "kind": "nope"}]})
    assert [e["id"] for e in Catalogue(store).entries()] == ["kitchen.plug"]
