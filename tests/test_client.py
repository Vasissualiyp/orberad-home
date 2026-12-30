import logging

import pytest
from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.types import Actor

from actl_home.client import HomeClient
from actl_home.errors import HomeError
from actl_home.importers import from_json
from fake_ha import EXAMPLE, FakeHA

PERSON = Actor("web", human=True, via="click")


class Home:
    """A client wired to the fake, remembering everything it gave back."""

    def __init__(self, tmp_path, fake, **settings):
        self.fake = fake
        self.clock = FakeClock()
        self.bus = Bus()
        self.events = []
        self.bus.subscribe("home.changed", self.events.append)
        view = {
            "url": fake.url,
            "token_file": str(fake.write_token(tmp_path / "token")),
            **settings,
        }
        self.client = HomeClient(
            settings=view,
            store=JsonStore(tmp_path / "catalogue.json"),
            bus=self.bus,
            log=logging.getLogger("test.home"),
            clock=self.clock,
        )
        catalogue = self.client.catalogue
        catalogue.apply(catalogue.plan(from_json(EXAMPLE)))

    def published(self):
        assert self.bus.drain()
        return self.events


@pytest.fixture
def fake():
    server = FakeHA()
    yield server
    server.close()


@pytest.fixture
def home(tmp_path, fake, caplog):
    caplog.set_level(logging.DEBUG)
    wired = Home(tmp_path, fake)
    yield wired
    wired.bus.close()


def rows(listing):
    return {row["id"]: row for row in listing["entries"]}


def test_listing_has_only_catalogue_states(home):
    listing = home.client.listing()
    assert (listing["configured"], listing["setup"], listing["ok"], listing["error"]) == (
        True,
        None,
        True,
        None,
    )
    assert listing["groups"] == EXAMPLE["groups"]
    assert rows(listing)["living-room.lamp"]["state"]["attrs"]["brightness"] == 128
    assert rows(listing)["sensors.temperature"]["state"]["state"] == "21.5"
    assert rows(listing)["scenes.doorbell-test"]["state"] is None
    assert "private_note" not in repr(listing)
    states = home.client.states()["states"]
    assert "sensor.not_in_catalogue" not in states
    assert "light.example_lamp" in states


def test_hidden_entries(home):
    home.client.catalogue.hide(["kitchen.plug", "kitchen.guests"])
    listing = home.client.listing()
    assert "kitchen.plug" not in rows(listing) and "Kitchen" not in listing["groups"]
    everything = home.client.listing(include_hidden=True)
    assert rows(everything)["kitchen.plug"]["hidden"] and "Kitchen" in everything["groups"]
    with pytest.raises(HomeError):
        home.client.entry("kitchen.plug")
    assert home.client.entry("living-room.lamp")["state"] is None
    # the page reloads when states name an entity it does not show
    states = home.client.states()["states"]
    assert "switch.example_plug" not in states and "light.example_lamp" in states


def test_cache(home, fake):
    home.client.listing()
    home.client.listing()
    assert fake.gets == 1
    home.client.states(force=True)
    assert fake.gets == 2
    home.clock.advance(11)
    home.client.states()
    assert fake.gets == 3


def test_failed_fetch_keeps_states_and_waits(home, fake):
    home.client.states()
    fake.fail = "down"
    answer = home.client.states(force=True)
    assert (answer["ok"], answer["error"]) == (False, "home assistant answered 500")
    assert "light.example_lamp" in answer["states"]
    fake.fail = None
    assert home.client.states(force=True)["ok"] is False
    assert fake.gets == 2
    home.clock.advance(6)
    assert home.client.states()["ok"] is True
    assert fake.gets == 3


def test_open_pages_learn_when_states_stop_and_start(home, fake):
    home.client.refresh()
    rev = home.client.states()["rev"]
    fake.fail = "down"
    home.client.refresh()
    assert home.published()[-1].data == {"rev": rev + 1, "entities": []}
    count = len(home.published())
    home.clock.advance(6)
    home.client.refresh()  # still down: nothing new to tell
    assert len(home.published()) == count
    fake.fail = None
    home.clock.advance(6)
    home.client.refresh()
    assert home.published()[-1].data == {"rev": rev + 2, "entities": []}
    assert home.client.states()["ok"] is True


@pytest.mark.parametrize(
    ("entry_id", "adjustments", "domain", "service", "data"),
    [
        ("kitchen.plug", {}, "switch", "toggle", {"entity_id": "switch.example_plug"}),
        (
            "living-room.lamp",
            {"brightness": 200},
            "light",
            "turn_on",
            {"brightness": 200, "entity_id": "light.example_lamp"},
        ),
        ("scenes.good-night", {}, "script", "turn_on", {"entity_id": "script.good_night"}),
        ("scenes.doorbell-test", {}, "rest_command", "doorbell_test", {}),
        ("scenes.porch", {}, "automation", "trigger", {"entity_id": "automation.porch_light"}),
    ],
)
def test_do(home, fake, entry_id, adjustments, domain, service, data):
    answer = home.client.do(entry_id, actor=PERSON, **adjustments)
    assert fake.calls == [{"domain": domain, "service": service, "data": data}]
    assert (answer["ok"], answer["id"], answer["service"]) == (
        True,
        entry_id,
        f"{domain}.{service}",
    )
    assert len(home.published()) == 1


def test_do_updates_states_and_revision(home, fake):
    first = home.client.listing()["rev"]
    answer = home.client.do("kitchen.plug", actor=PERSON)
    assert answer["state"]["state"] == "on"
    assert answer["rev"] == first + 1
    event = home.published()[-1]
    assert event.data == {"rev": answer["rev"], "entities": ["switch.example_plug"]}
    assert event.origin == "plugin:home"
    gets = fake.gets
    assert home.client.states()["rev"] == answer["rev"]
    assert fake.gets == gets + 1


def test_a_broken_bus_does_not_break_a_press(home, monkeypatch):
    def broken(event):
        raise RuntimeError("no")

    monkeypatch.setattr(home.bus, "publish", broken)
    assert home.client.do("kitchen.plug", actor=PERSON)["ok"]


@pytest.mark.parametrize(
    ("entry_id", "adjustments", "code"),
    [
        ("sensors.temperature", {}, "read_only"),
        ("no.such", {}, "not_found"),
        ("../x", {}, "not_found"),
        ("kitchen.guests", {}, "not_found"),  # hidden below
        ("living-room.lamp", {"brightness": 0}, "bad_request"),
        ("kitchen.plug", {"brightness": 10}, "bad_request"),
    ],
)
def test_refused_presses_never_reach_home_assistant(home, fake, entry_id, adjustments, code):
    home.client.catalogue.hide(["kitchen.guests"])
    for call in (
        lambda: home.client.do(entry_id, actor=PERSON, **adjustments),
        lambda: home.client.check(entry_id, **adjustments),
    ):
        with pytest.raises(HomeError) as caught:
            call()
        assert caught.value.code == code
    assert fake.calls == []


@pytest.mark.parametrize(
    ("actor", "code"),
    [
        (Actor("plugin:other"), "human_only"),
        (Actor("cli", human=True, agent="box1/abc"), "inside_agent"),
        (Actor("mcp", agent="box1/abc"), "inside_agent"),
    ],
)
def test_only_people_press(home, fake, actor, code):
    with pytest.raises(Refused) as caught:
        home.client.do("kitchen.plug", actor=actor)
    assert caught.value.code == code
    assert fake.calls == []


def test_check(home, fake):
    assert home.client.check("living-room.lamp", brightness=5) == {
        "id": "living-room.lamp",
        "label": "Lamp",
        "service": "light.turn_on",
        "entity": "light.example_lamp",
    }
    assert fake.calls == [] and fake.gets == 0


def test_refresh(home, fake):
    assert home.client.refresh()
    assert home.client.refresh() == []
    rev = home.client.states()["rev"]
    fake.set_state("switch.example_plug", "on")
    assert home.client.refresh() == ["switch.example_plug"]
    assert home.client.states()["rev"] == rev + 1
    assert home.published()[-1].data["entities"] == ["switch.example_plug"]
    fake.fail = "down"
    assert home.client.refresh() == []


def test_discover(home, fake):
    incoming = home.client.discover(["switch"])
    assert [e["id"] for e in incoming["entries"]] == ["switch.example-plug"]
    gets = fake.gets
    with pytest.raises(HomeError):
        home.client.discover(["lock"])
    assert fake.gets == gets
    fake.fail = "auth"
    with pytest.raises(HomeError) as caught:
        home.client.discover(["switch"])
    assert caught.value.code == "ha_refused"


def test_status(home, fake, tmp_path):
    home.client.catalogue.hide(["kitchen.plug"])
    status = home.client.status()
    assert status == {
        "configured": True,
        "setup": None,
        "url": "ok",
        "token": "ok",
        "token_file": str(tmp_path / "token"),
        "token_shared": False,
        "reachable": True,
        "error": None,
        "entries": len(EXAMPLE["entries"]),
        "hidden": 1,
    }
    fake.fail = "down"
    assert home.client.status()["reachable"] is False
    (tmp_path / "token").write_text("two\nlines\n", encoding="utf-8")
    status = home.client.status()
    assert (status["token"], status["reachable"], status["configured"]) == (
        "not one line",
        None,
        False,
    )


def test_not_configured(tmp_path, fake):
    home = Home(tmp_path, fake, url="")
    listing = home.client.listing()
    assert (listing["configured"], listing["ok"], listing["error"]) == (False, False, None)
    assert listing["setup"]["missing"] == ["url"]
    assert len(listing["entries"]) == len(EXAMPLE["entries"])
    for call in (
        home.client.states,
        lambda: home.client.do("kitchen.plug", actor=PERSON),
        lambda: home.client.discover(["switch"]),
    ):
        with pytest.raises(HomeError) as caught:
            call()
        assert caught.value.code == "not_configured"
        assert caught.value.extra["missing"] == ["url"]
    assert home.client.refresh() == []
    assert home.client.status()["url"] == "missing"
    assert Home(tmp_path, fake, url="ftp://box1").client.status()["url"] == "invalid"
    assert fake.seen_auth == []
    home.bus.close()


def test_the_token_never_leaks(home, fake, caplog):
    seen = []
    client = home.client

    def collect(call):
        try:
            seen.append(repr(call()))
        except (HomeError, Refused) as error:
            seen.append(f"{error} {error!r} {getattr(error, 'extra', '')}")

    for fail in (None, "down", "auth", "redirect", "huge", "notjson"):
        fake.fail = fail
        home.clock.advance(20)
        collect(client.listing)
        collect(lambda: client.states(force=True))
        collect(lambda: client.do("kitchen.plug", actor=PERSON))
        collect(lambda: client.discover(["light"]))
        collect(client.refresh)
        collect(client.status)
        collect(client.setup)
        collect(lambda: client.entry("kitchen.plug"))
        collect(lambda: client.check("kitchen.plug"))
    seen += [repr(e) for e in home.published()]
    seen += [f"{r.getMessage()} {r.exc_text}" for r in caplog.records]
    assert any("home: ha_refused" in line for line in seen)
    assert fake.token not in "\n".join(seen)
