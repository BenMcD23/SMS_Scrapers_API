"""GET /access/me: the SMS site's only source for who may see what."""

import pytest

from core import security


def test_needs_a_token(api):
    assert api.get("/access/me").status_code == 401


@pytest.mark.parametrize("persona,role,is_oc", [
    ("staff", "staff", False), ("owner", "staff", False), ("oc", "staff", True),
    ("snco", "snco", False), ("nco", "nco", False), ("cadet", None, False),
])
def test_says_what_each_person_is(api, persona, role, is_oc):
    r = api.get("/access/me", headers=api.as_(persona))
    assert r.status_code == 200
    assert r.json() == {"role": role, "is_oc": is_oc}


def test_groups_that_cannot_be_read_are_503_not_no_role(api, monkeypatch):
    # The site refuses a sign-in with no role; an outage must not look like one.
    monkeypatch.setattr(security, "_groups", lambda unknown=False: None)
    r = api.get("/access/me", headers=api.as_("staff"))
    assert r.status_code == 503


@pytest.mark.parametrize("who,role", [("staff", "staff"), ("nco", "nco"), ("cadet", None)])
def test_works_under_the_preview_sign_in(monkeypatch, who, role):
    # No service account there, so no groups to read: not an outage.
    monkeypatch.setenv("DEV_FAKE_AUTH", "1")
    monkeypatch.setattr(security, "_groups", lambda unknown=False: None)
    assert security.get_role_or_503(security._dev_fake_email(who)) == role
