"""Uploads with a size limit must not read the whole file before checking it.

Reading everything and then comparing the length still refuses an oversized
file, but only after holding all of it in memory: a multi-gigabyte upload from
any NCO could take the API pod down before the 400 is sent. Each handler reads
at most one byte past its limit, and these tests watch what was read.
"""

import tempfile

import pytest

import routers.committee as committee
import routers.session_plans as session_plans
import routers.settings as settings

NCO = {"Authorization": "Bearer nco"}
STAFF = {"Authorization": "Bearer staff"}
OC = {"Authorization": "Bearer oc"}


@pytest.fixture
def biggest_read(monkeypatch):
    """The largest number of bytes any one read of an uploaded file returned."""
    seen = {"max": 0}
    real_read = tempfile.SpooledTemporaryFile.read

    def read(self, *args):
        data = real_read(self, *args)
        seen["max"] = max(seen["max"], len(data))
        return data

    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "read", read)
    return seen


def _signature(api, data):
    return api.post("/save-signature", files={"file": ("s.png", data, "image/png")}, headers=NCO)


def _attachment(api, data):
    pid = api.post("/session-plans", json={"session_name": "Map reading"}, headers=NCO).json()["id"]
    return api.post(f"/session-plans/{pid}/attachments", headers=NCO,
                    files=[("files", ("map.png", data, "image/png"))])


def _receipt(api, data, monkeypatch):
    monkeypatch.setattr(committee, "OC_EMAIL", "oc@317atc.co.uk")
    monkeypatch.setattr(committee, "COMMITTEE_EMAIL", "committee@317atc.co.uk")
    rid = api.post("/committee-requests", headers=STAFF, json={
        "title": "Camping kit", "justification": "Annual camp", "items": [{"description": "Tent", "cost": 120}],
    }).json()["id"]
    assert api.post(f"/committee-requests/{rid}/send-to-committee", headers=OC).status_code == 200
    assert api.post(f"/committee-requests/{rid}/approve", headers=OC).status_code == 200
    return api.post(f"/committee-requests/{rid}/receipts", headers=STAFF,
                    files=[("files", ("r.pdf", data, "application/pdf"))])


CASES = {
    "signature": (settings.MAX_SIGNATURE_BYTES, lambda api, data, mp: _signature(api, data)),
    "session plan attachment": (session_plans.MAX_ATTACHMENT_BYTES, lambda api, data, mp: _attachment(api, data)),
    "committee receipt": (committee.MAX_RECEIPT_BYTES, _receipt),
}


@pytest.mark.parametrize("kind", CASES)
def test_an_oversized_upload_is_refused_without_reading_all_of_it(api, biggest_read, monkeypatch, kind):
    limit, upload = CASES[kind]
    res = upload(api, b"x" * (limit + 3 * 1024 * 1024), monkeypatch)
    assert res.status_code == 400
    assert biggest_read["max"] <= limit + 1


@pytest.mark.parametrize("kind", CASES)
def test_a_file_exactly_at_the_limit_is_still_accepted(api, monkeypatch, kind):
    limit, upload = CASES[kind]
    assert upload(api, b"x" * limit, monkeypatch).status_code == 200


# What each limit was before it was relaxed. A real phone photo of a receipt or
# a scanned signature can land between the two, and used to be refused.
OLD_LIMITS = {
    "signature": 2 * 1024 * 1024,
    "session plan attachment": 5 * 1024 * 1024,
    "committee receipt": 5 * 1024 * 1024,
}


@pytest.mark.parametrize("kind", CASES)
def test_a_file_just_over_the_old_limit_is_now_accepted(api, monkeypatch, kind):
    _, upload = CASES[kind]
    assert upload(api, b"x" * (OLD_LIMITS[kind] + 1), monkeypatch).status_code == 200
