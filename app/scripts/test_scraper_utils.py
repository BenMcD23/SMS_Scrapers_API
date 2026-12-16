import scripts.scraper_utils as su


def test_pages_get_longer_than_playwrights_default_to_load(monkeypatch):
    # Bader's classification report regularly took over Playwright's 30s
    # default, failing the whole cadet-quali run.
    class Ctx:
        timeout = None

        def set_default_navigation_timeout(self, ms):
            self.timeout = ms

        def new_page(self):
            return "page"

    ctx = Ctx()
    monkeypatch.setattr(su._pool, "new_context", lambda: ctx)
    assert su.init_driver() == (ctx, "page")
    assert ctx.timeout == su.NAVIGATION_TIMEOUT_MS >= 90_000
