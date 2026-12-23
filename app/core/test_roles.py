"""The shared group snapshot behind get_user_role, and the signing-cert cache.
Google is stubbed: _directory/_fetch_group_members and the HTTP layer."""

import threading

import pytest
from fastapi import HTTPException

import core.security as security

GROUPS = {"staff@x": "staff", "snco@x": "snco", "nco@x": "nco"}


@pytest.fixture
def google(monkeypatch):
    """Counts group fetches; set .fail to make Google error."""
    state = type("G", (), {"fetches": 0, "attempts": 0, "fail": False, "members": dict(GROUPS)})()
    group_role = {security.STAFF_GROUP: "staff", security.SNCO_GROUP: "snco", security.NCO_GROUP: "nco"}

    def fetch(admin, group):
        state.attempts += 1
        if state.fail:
            raise RuntimeError("google down")
        state.fetches += 1
        return {e for e, r in state.members.items() if r == group_role[group]}

    clock = [1000.0]
    monkeypatch.setattr(security.time, "time", lambda: clock[0])
    monkeypatch.setattr(security, "_group_snapshot", None)
    monkeypatch.setattr(security, "_group_retry_at", 0.0)
    monkeypatch.setattr(security, "SA_EMAIL", "sa@x")
    monkeypatch.setattr(security, "SA_PRIVATE_KEY", "key")
    monkeypatch.setattr(security, "_directory", lambda: None)
    monkeypatch.setattr(security, "_fetch_group_members", fetch)
    monkeypatch.delenv("DEV_FAKE_AUTH", raising=False)
    state.clock = clock
    return state


def test_one_snapshot_serves_everyone(google):
    assert [security.get_user_role(e) for e in GROUPS] == ["staff", "snco", "nco"]
    assert security.get_roles_for_emails(list(GROUPS)) == GROUPS
    assert google.fetches == 3  # three groups, once


def test_refreshes_after_ttl(google):
    security.get_user_role("staff@x")
    google.clock[0] += security.ROLE_CACHE_S + 1
    security.get_user_role("staff@x")
    assert google.fetches == 6


def test_new_member_gets_in_within_a_minute_but_no_sooner(google):
    assert security.get_user_role("new@x") is None
    google.members["new@x"] = "staff"
    google.clock[0] += 10
    assert security.get_user_role("new@x") is None  # unknown refresh is rate-limited
    google.clock[0] += security.ROLE_MISS_REFRESH_S
    assert security.get_user_role("new@x") == "staff"


def test_google_failure_keeps_last_snapshot(google):
    security.get_user_role("staff@x")
    google.fail = True
    google.clock[0] += security.ROLE_CACHE_S + 1
    assert security.get_user_role("staff@x") == "staff"


def test_an_outage_asks_google_once_not_once_per_request(google):
    # Each request used to retry, one at a time behind the lock, for as long as
    # Google took to time out: the whole API stopped answering.
    security.get_user_role("staff@x")
    google.fail = True
    google.clock[0] += security.ROLE_CACHE_S + 1
    google.attempts = 0
    assert [security.get_user_role("staff@x") for _ in range(5)] == ["staff"] * 5
    assert security.get_user_role("stranger@x") is None
    assert google.attempts == 1

    google.fail = False
    google.clock[0] += security.ROLE_RETRY_S
    security.get_user_role("staff@x")
    assert google.attempts == 4  # back: all three groups fetched again


def test_a_slow_refresh_holds_up_nobody_already_known(google, monkeypatch):
    security.get_user_role("staff@x")
    google.clock[0] += security.ROLE_CACHE_S + 1
    started, release = threading.Event(), threading.Event()

    def slow(admin, group):
        started.set()
        assert release.wait(5)
        return {"staff@x"}

    monkeypatch.setattr(security, "_fetch_group_members", slow)
    refresher = threading.Thread(target=security.get_user_role, args=("staff@x",))
    refresher.start()
    try:
        assert started.wait(5)
        answers = []
        other = threading.Thread(target=lambda: answers.append(security.get_user_role("snco@x")))
        other.start()
        other.join(2)
        assert answers == ["snco"]
    finally:
        release.set()
        refresher.join(5)


@pytest.mark.parametrize("dep", [
    security.require_staff, security.require_staff_or_snco, security.require_staff_or_nco,
])
def test_never_having_reached_google_is_503_not_403(google, monkeypatch, dep):
    # 403 would tell staff they had lost their access.
    monkeypatch.setattr(security, "verify_token", lambda authorization: {"email": "staff@x"})
    google.fail = True
    with pytest.raises(HTTPException) as e:
        dep("Bearer t")
    assert e.value.status_code == 503


def test_certs_cached_for_max_age(monkeypatch):
    calls = []

    class Resp:
        status = 200
        headers = {"cache-control": "public, max-age=100"}

    monkeypatch.setattr(security.requests.Request, "__call__", lambda self, url, method="GET", **k: calls.append(url) or Resp())
    clock = [0.0]
    monkeypatch.setattr(security.time, "time", lambda: clock[0])
    req = security._CertCachingRequest()
    url = security.id_token._GOOGLE_OAUTH2_CERTS_URL
    req(url)
    req(url)
    assert len(calls) == 1
    clock[0] = 101
    req(url)
    req("https://example.com/other")
    req("https://example.com/other")
    assert len(calls) == 4  # expired → refetched; other URLs never cached
