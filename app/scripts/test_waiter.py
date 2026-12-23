import re
from pathlib import Path

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from routers.scrapers import SCRAPER_IDLE_TIMEOUT_SECONDS
from scripts.scraper_utils import NAVIGATION_TIMEOUT_MS
from scripts.waiter import NO_RESPONSE_MS, STALLED_LOAD_MS, STALLED_LOAD_RELOADS, goto_page

URL = "https://sms.bader.mod.uk/"


class StallingPage:
    """A page whose first ``stalls`` loads get stuck: on one of its files, or
    with ``responds=False`` before Bader answers at all."""

    def __init__(self, stalls=0, responds=True):
        self.stalls = stalls
        self.responds = responds
        self.gotos = []

    def _finish_loading(self):
        if len(self.gotos) <= self.stalls:
            raise PlaywrightTimeoutError("Timeout exceeded")

    def goto(self, url, wait_until="load", timeout=None):
        self.gotos.append((url, wait_until))
        if wait_until == "load" or not self.responds:
            self._finish_loading()

    def wait_for_load_state(self, state, timeout=None):
        assert state == "load"
        self._finish_loading()


def test_a_page_that_loads_is_opened_once():
    page = StallingPage()
    goto_page(page, URL)
    assert page.gotos == [(URL, "commit")]


@pytest.mark.parametrize("responds", [True, False])
@pytest.mark.parametrize("stalls", range(1, STALLED_LOAD_RELOADS + 1))
def test_a_stalled_page_is_reloaded_until_it_loads(stalls, responds):
    page = StallingPage(stalls=stalls, responds=responds)
    goto_page(page, URL)
    assert len(page.gotos) == stalls + 1


def test_a_page_that_always_stalls_still_fails_with_a_timeout():
    # The scrapers report PlaywrightTimeoutError as "took too long to load".
    page = StallingPage(stalls=99)
    with pytest.raises(PlaywrightTimeoutError):
        goto_page(page, URL)
    # The last try waits for the full load, on the long navigation timeout.
    assert page.gotos[-1] == (URL, "load")
    assert len(page.gotos) == STALLED_LOAD_RELOADS + 1


def test_all_the_tries_fit_inside_the_watchdogs_idle_limit():
    # Nothing is logged to the run while a page reloads, so going over would get
    # the scraper killed as "timed out" in the middle of recovering.
    worst_ms = STALLED_LOAD_RELOADS * (NO_RESPONSE_MS + STALLED_LOAD_MS) + NAVIGATION_TIMEOUT_MS
    assert worst_ms / 1000 < SCRAPER_IDLE_TIMEOUT_SECONDS


def test_every_scraper_opens_pages_through_goto_page():
    # A bare page.goto brings the stall back for whichever scraper uses it.
    bare = [
        path.name
        for path in Path(__file__).parent.glob("*.py")
        if path.name != "waiter.py" and not path.name.startswith("test_")
        and re.search(r"\bpage\.goto\(", path.read_text(encoding="utf-8"))
    ]
    assert bare == []
