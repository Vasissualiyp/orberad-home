"""The Home page over the plugin's real routes, with the made-up Home Assistant behind them."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import browser, plugins, web
from playwright.sync_api import expect

from fake_ha import EXAMPLE, FakeHA

ROOT = Path(__file__).resolve().parents[2]
ON = re.compile(r"(^| )on( |$)")


def test_the_page_shows_and_presses_the_catalogue(tmp_path: Path) -> None:
    fake = FakeHA()
    paths = Paths.from_env()
    paths.ensure()
    token = fake.write_token(tmp_path / "secrets" / "token")
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(
        f'[plugins.home]\nurl = "{fake.url}"\ntoken_file = "{token}"\npoll_s = 5\n'
    )
    # the store file itself: the import command has its own test
    store = paths.state_dir / "plugins" / "home" / "catalogue.json"
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps({"v": 1, "rev": 1, **_catalogue()}))
    plugins.home_with(ROOT, paths.config_dir.parent)
    try:
        with (
            web.ServerProcess() as server,
            browser.browser_page("chromium", browser.DESKTOP, "light") as page,
        ):
            watch = browser.watch_console(page)
            browser.paired_page(server, page)
            page.locator('.rail [data-page="home"]').click()
            plug = page.get_by_test_id("home-tile-kitchen.plug")
            expect(plug).to_contain_text("off")
            expect(page.get_by_test_id("home-tile-sensors.temperature")).to_contain_text("21.5 °C")
            expect(page.get_by_test_id("home-error")).to_be_hidden()

            plug.click()
            expect(plug).to_have_class(ON)
            assert fake.states["switch.example_plug"]["state"] == "on"

            slider = page.get_by_test_id("home-slider-light.example_lamp")
            slider.locator("input").fill("200")
            expect(page.get_by_test_id("home-tile-living-room.lamp")).to_contain_text("on · 78%")
            assert fake.calls[-1] == {
                "domain": "light",
                "service": "turn_on",
                "data": {"brightness": 200, "entity_id": "light.example_lamp"},
            }
            shots = ROOT / "test-results"
            shots.mkdir(exist_ok=True)
            page.screenshot(path=shots / "home-real.png")
            page.set_viewport_size(browser.PHONE["viewport"])
            page.emulate_media(color_scheme="dark")
            page.reload()
            expect(plug).to_be_visible()
            page.screenshot(path=shots / "home-real-phone.png")
            fake.fail = "down"  # an open page says so by itself, and takes it back
            expect(page.get_by_test_id("home-error")).to_be_visible(timeout=30_000)
            fake.fail = None
            expect(page.get_by_test_id("home-error")).to_be_hidden(timeout=30_000)
            browser.assert_clean(watch)
    finally:
        fake.close()


def _catalogue() -> dict:
    from actl_home.rules import check_entry

    entries = [check_entry(raw)[0] for raw in EXAMPLE["entries"]]
    assert all(entries)
    return {"groups": EXAMPLE["groups"], "entries": entries}
