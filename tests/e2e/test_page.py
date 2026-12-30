"""The Home page in a real browser, over a server whose home routes are canned."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from orberad.testing import browser, web
from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parents[2]
SIZES = {"desktop": browser.DESKTOP, "phone": browser.PHONE}
ON = re.compile(r"(^| )on( |$)")

_POST = """async ([path, body]) => {
  const session = await (await fetch('/api/session')).json();
  const answer = await fetch(path, {
    method: 'POST',
    headers: {'content-type': 'application/json', 'x-orberad-csrf': session.csrf,
              'x-orberad-via': 'click'},
    body: JSON.stringify(body),
  });
  return [answer.status, await answer.json()];
}"""


class App:
    def __init__(self, server: Any, page: Any, watch: Any, size: str) -> None:
        self.server, self.page, self.watch, self.size = server, page, watch, size
        self._other: web.HttpSession | None = None

    def post(self, path: str, body: dict[str, Any]) -> Any:
        status, data = self.page.evaluate(_POST, [path, body])
        assert status == 200, (path, status, data)
        return data

    @property
    def other(self) -> web.HttpSession:
        """A second owner device."""
        if self._other is None:
            link = self.post("/api/pair", {"via": "click"})["link"]
            self._other = web.pair(self.server.url, link)
        return self._other

    def stub(self, **fields: Any) -> None:
        assert self.other.post("/api/x/home/stub", fields).status == 200

    def calls(self) -> list[dict[str, Any]]:
        return self.other.get("/api/x/home/stub").json()["calls"]

    def open_home(self) -> None:
        """Through the rail, or the More sheet of a phone."""
        if self.size == "desktop":
            self.page.locator('.rail [data-page="home"]').click()
        else:
            self.page.locator(".ribbon").get_by_role("button", name="More").click()
            self.page.locator(".more-pages").get_by_text("Home", exact=True).click()
        self.page.wait_for_url(re.compile(r"/app/x/home"))
        expect(self.page.get_by_test_id("home-page")).to_be_visible()

    def tile(self, entry_id: str) -> Any:
        return self.page.get_by_test_id(f"home-tile-{entry_id}")


@contextmanager
def running(size: str = "desktop", theme: str = "light") -> Iterator[App]:
    path = os.pathsep.join(
        filter(None, [str(ROOT / "src"), str(ROOT / "tests" / "e2e"), os.environ.get("PYTHONPATH")])
    )
    env = {"PYTHONPATH": path, "ORBERAD_CONTRIB": "page_stub:CONTRIBUTOR"}
    with (
        web.ServerProcess("--fixture", "--seed", "0", "--clock", "manual", env=env) as server,
        browser.browser_page("chromium", SIZES[size], theme) as page,
    ):
        watch = browser.watch_console(page)
        browser.paired_page(server, page)
        yield App(server, page, watch, size)
        browser.assert_clean(watch)


@pytest.mark.parametrize("size", list(SIZES))
def test_the_page_lists_tiles_by_group(size: str) -> None:
    with running(size) as app:
        app.open_home()
        page = app.page
        for index, name in enumerate(["Living room", "Kitchen", "Scenes", "Sensors"]):
            expect(page.get_by_test_id(f"home-group-{index}").locator("h2")).to_have_text(name)
        expect(app.tile("living-room.lamp")).to_contain_text("on · 50%")
        expect(app.tile("sensors.temperature")).to_contain_text("21.5 °C")
        expect(app.tile("scenes.evening")).not_to_contain_text("2026")
        slider = page.get_by_test_id("home-slider-light.example_lamp")
        expect(slider).to_contain_text("50%")
        expect(page.locator(".home-slider")).to_have_count(1)
        expect(page.get_by_test_id("home-error")).to_be_hidden()


def test_a_press_turns_a_tile_on_and_off() -> None:
    with running() as app:
        app.open_home()
        plug = app.tile("kitchen.plug")
        expect(plug).not_to_have_class(ON)
        plug.click()
        expect(plug).to_have_class(ON)
        plug.click()
        expect(plug).not_to_have_class(ON)
        expect(plug).not_to_have_attribute("aria-busy", "true")
        assert app.calls() == [{"id": "kitchen.plug", "via": "click"}] * 2


def test_a_sensor_is_not_a_button() -> None:
    with running() as app:
        app.open_home()
        sensor = app.tile("sensors.temperature")
        assert sensor.evaluate("node => node.tagName") == "DIV"
        sensor.click()
        assert app.calls() == []


def test_the_slider_sends_the_brightness_on_release() -> None:
    with running() as app:
        app.open_home()
        slider = app.page.get_by_test_id("home-slider-light.example_lamp")
        slider.locator("input").fill("200")
        expect(slider).to_contain_text("78%")
        expect(app.tile("living-room.lamp")).to_contain_text("on · 78%")
        assert app.calls() == [{"id": "living-room.lamp", "brightness": 200, "via": "click"}]


def test_a_press_elsewhere_updates_the_open_page() -> None:
    with running() as app:
        app.open_home()
        plug = app.tile("kitchen.plug")
        expect(plug).to_contain_text("off")
        answer = app.other.post("/api/x/home/do", {"id": "kitchen.plug", "via": "click"})
        assert answer.status == 200
        expect(plug).to_have_class(ON)


def test_a_failed_press_says_why() -> None:
    with running() as app:
        app.open_home()
        app.stub(fail_do=True)
        app.watch.allow(r"status of 502")
        app.tile("kitchen.plug").click()
        toast = app.page.locator(".toast")
        expect(toast).to_contain_text("Plug: home assistant unreachable")
        expect(app.tile("kitchen.plug")).not_to_have_attribute("aria-busy", "true")


@pytest.mark.parametrize("size", list(SIZES))
def test_without_setup_the_page_says_what_to_set(size: str) -> None:
    with running(size) as app:
        app.stub(mode="setup")
        app.open_home()
        card = app.page.get_by_test_id("home-setup")
        expect(card).to_contain_text("Connect Home Assistant")
        expect(card.locator("pre")).to_have_text(
            '[plugins.home]\nurl = "http://homeassistant.local:8123"\n'
            'token_file = "~/.config/orberad-home/token"',
            use_inner_text=True,
        )
        expect(card).to_contain_text("then restart orberad.")
        expect(app.tile("kitchen.plug")).to_be_visible()
        expect(app.page.get_by_test_id("home-error")).to_be_hidden()
        expect(app.page.locator(".home-slider-value")).to_have_text("")


def test_an_empty_catalogue_names_the_commands() -> None:
    with running() as app:
        app.stub(mode="empty")
        app.open_home()
        empty = app.page.get_by_test_id("home-empty")
        expect(empty).to_contain_text("No home controls yet")
        expect(empty.locator("code")).to_have_text(
            ["orberad home discover --yes", "orberad home import FILE --yes", "--yes"]
        )


def test_without_home_assistant_the_page_shows_a_note() -> None:
    with running() as app:
        app.stub(mode="error")
        app.open_home()
        note = app.page.get_by_test_id("home-error")
        expect(note).to_have_text("No live states: home assistant unreachable")
        expect(app.tile("kitchen.plug")).to_be_enabled()


def test_a_page_that_cannot_load_says_why_and_tries_again() -> None:
    with running() as app:
        app.stub(mode="down")
        app.watch.allow(r"status of 503")
        app.open_home()
        failure = app.page.get_by_test_id("home-failure")
        expect(failure).to_contain_text("Cannot load home controls: the stub is down")
        expect(app.tile("kitchen.plug")).to_have_count(0)
        app.stub(mode="entries")
        failure.get_by_role("button", name="Retry").click()
        expect(app.tile("kitchen.plug")).to_contain_text("off")
        expect(failure).to_have_count(0)


def test_a_viewer_device_sees_only_why() -> None:
    with running() as app:
        link = app.post("/api/pair", {"via": "click", "viewer": True})["link"]
        context = app.page.context.browser.new_context(**browser.DESKTOP)
        page = context.new_page()
        watch = browser.watch_console(page)
        watch.allow(r"status of 403")
        browser.paired_page(app.server, page, link)
        page.goto(f"{app.server.url.rstrip('/')}/app/x/home")
        expect(page.get_by_test_id("home-viewer")).to_have_text(
            "Home controls need an owner device."
        )
        expect(page.locator(".home-tile")).to_have_count(0)
        browser.assert_clean(watch)
        context.close()


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", list(SIZES))
def test_screenshots(size: str, theme: str) -> None:
    shots = ROOT / "test-results"
    shots.mkdir(exist_ok=True)
    with running(size, theme) as app:
        app.page.emulate_media(color_scheme=theme)
        app.open_home()
        expect(app.tile("kitchen.plug")).to_be_visible()
        app.page.screenshot(path=shots / f"home-{size}-{theme}.png")
        app.tile("sensors.front-door").scroll_into_view_if_needed()
        app.page.screenshot(path=shots / f"home-{size}-{theme}-end.png")
        assert app.page.evaluate(
            "() => [...document.querySelectorAll('.home-page, .home-grid')]"
            ".every(node => node.scrollWidth <= node.clientWidth)"
        )
        app.stub(mode="setup")
        app.page.reload()
        expect(app.page.get_by_test_id("home-setup")).to_be_visible()
        app.page.screenshot(path=shots / f"home-{size}-{theme}-setup.png")
