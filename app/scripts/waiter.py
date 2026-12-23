import logging

from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

logger = logging.getLogger(__name__)


# How long Bader gets to answer, then how long the page gets to finish, before
# it's asked for again. Healthy pages take about a second for both. All the tries
# together have to stay under the scraper watchdog's idle limit.
NO_RESPONSE_MS = 30_000
STALLED_LOAD_MS = 15_000
STALLED_LOAD_RELOADS = 3


def goto_page(page: Page, url: str):
    """Open ``url``, asking again if the page or one of its files gets stuck.

    Bader now and then never finishes sending a page's logo, stylesheet or
    script (or, less often, the page itself), and a plain ``goto`` waits on it
    until the whole run fails. Asking again gets it. The last try keeps the full
    navigation timeout, so a page that is only slow still loads. Only for plain
    page loads: a postback can't be safely repeated.
    """
    for _ in range(STALLED_LOAD_RELOADS):
        try:
            page.goto(url, wait_until="commit", timeout=NO_RESPONSE_MS)
            page.wait_for_load_state("load", timeout=STALLED_LOAD_MS)
            return
        except PlaywrightTimeoutError:
            logger.warning(f"page load stalled, reloading {url}")
    page.goto(url)


def wait_for_aspx_load(page: Page, timeout: int = 30000):
    page.wait_for_load_state("domcontentloaded", timeout=timeout)
    try:
        page.evaluate("""
            () => new Promise((resolve) => {
                const deadline = Date.now() + 25000;
                const check = () => {
                    try {
                        if (document.readyState !== 'complete') {
                            if (Date.now() < deadline) setTimeout(check, 100); else resolve();
                            return;
                        }
                        if (typeof Sys !== 'undefined' &&
                            Sys.WebForms.PageRequestManager.getInstance().get_isInAsyncPostBack()) {
                            if (Date.now() < deadline) setTimeout(check, 100); else resolve();
                        } else { resolve(); }
                    } catch (e) { resolve(); }
                };
                check();
            })
        """)
    except Exception:
        pass


def wait_for_preloader(page: Page, timeout: int = 20000):
    try:
        page.locator(".preloader").wait_for(state="visible", timeout=1000)
        page.locator(".preloader").wait_for(state="hidden", timeout=timeout)
    except PlaywrightTimeoutError:
        pass
    except Exception:
        pass


def safe_click(page: Page, element):
    try:
        element.click()
    except Exception:
        try:
            element.evaluate("el => el.click()")
        except Exception:
            pass


def open_tab(page: Page, dropdown: str, item: str, timeout: int = 15000):
    """Open a profile tab: the dropdown toggle, then the item in it.

    Only the item is a postback. The toggle just shows the menu (Bootstrap
    stops its href), so waiting for a preloader after it only ever sat out
    wait_for_preloader's one-second window. The item click itself waits for
    the menu to show it.
    """
    safe_click(page, page.wait_for_selector(dropdown, timeout=timeout))
    safe_click(page, page.wait_for_selector(item, state="attached", timeout=timeout))
    wait_for_preloader(page)
    wait_for_aspx_load(page)
