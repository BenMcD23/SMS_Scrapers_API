"""Which browser origins may call the API."""

import pytest


@pytest.mark.parametrize("origin", ["https://sms.317atc.co.uk", "https://www.317atc.co.uk"])
def test_the_sites_own_origins_are_allowed(api, origin):
    res = api.options("/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})
    assert res.headers.get("access-control-allow-origin") == origin


@pytest.mark.parametrize("origin", [
    # Vercel previews are no longer used, and anyone can register a project
    # whose preview host matches the old pattern.
    "https://317-sms-site-attacker.vercel.app",
    "https://317-sms-site-git-main-someone.vercel.app",
    "https://evil.example",
])
def test_other_origins_are_not(api, origin):
    res = api.options("/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in res.headers
