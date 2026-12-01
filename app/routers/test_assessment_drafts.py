"""Assessment drafts: each sheet saved on the server while it's being filled
in, so a reload or another phone doesn't lose the work."""

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

import routers.assessment_drafts as drafts
from database.models import AssessmentDraft, Base, InspectionSheet

INSPECTION = {
    "date": "2026-03-04",
    "uniform": "blues",
    "marks": {
        "101": {"score": "8.5", "comments": [
            {"id": "c1", "region": "Shoes", "type": "fault", "text": "Scuffed toes"},
        ]},
        "102": {"score": "", "comments": [], "absent": True},
    },
    "order": [102, 101],
}
RADIO = {"cadetCin": 101, "cadetName": "Zoë Ünal", "criteria": {"callsigns": True},
         "comments": "Good — clear and calm", "date": "2026-03-04"}
SAVED_AT = "2026-03-04T19:42:00.000Z"


def _path(kind):
    return f"/assessment-drafts/{kind}"


def _put(api, kind, headers, data=None, saved_at=SAVED_AT):
    return api.put(_path(kind), json={"data": data or RADIO, "saved_at": saved_at}, headers=headers)


def _call(api, method, kind, headers):
    if method == "put":
        return _put(api, kind, headers)
    return getattr(api, method)(_path(kind), headers=headers)


# ── access ────────────────────────────────────────────────────────────────────
# Each sheet's draft lets in the same people as the sheet's own submit endpoint.

ALLOWED = {
    "inspection": {"staff", "staff2", "owner", "oc", "snco"},
    "leadership": {"staff", "staff2", "owner", "oc", "snco", "nco", "nco2"},
    "radio":      {"staff", "staff2", "owner", "oc", "snco", "nco", "nco2"},
    "space":      {"staff", "staff2", "owner", "oc", "snco", "nco", "nco2"},
    "moi":        {"staff", "staff2", "owner", "oc"},
}
PERSONAS = ["staff", "staff2", "owner", "oc", "snco", "nco", "nco2", "cadet", "cadet2"]


def test_every_sheet_with_a_draft_is_covered_here():
    assert set(drafts.ACCESS) == set(ALLOWED)


@pytest.mark.parametrize("method", ["get", "put", "delete"])
@pytest.mark.parametrize("kind", ALLOWED)
def test_no_token_is_401(api, method, kind):
    assert _call(api, method, kind, {}).status_code == 401


@pytest.mark.parametrize("method", ["get", "put", "delete"])
@pytest.mark.parametrize("kind", ALLOWED)
@pytest.mark.parametrize("persona", PERSONAS)
def test_only_the_people_who_can_submit_the_sheet_get_in(api, method, kind, persona):
    status = _call(api, method, kind, api.as_(persona)).status_code
    if persona in ALLOWED[kind]:
        assert status not in (401, 403)
    else:
        assert status == 403


def test_an_unknown_sheet_is_404(api):
    assert _put(api, "flying", api.as_("staff")).status_code == 404
    assert api.get(_path("flying"), headers=api.as_("staff")).status_code == 404


# ── saving and restoring ──────────────────────────────────────────────────────

@pytest.mark.parametrize("kind,data", [("inspection", INSPECTION), ("radio", RADIO)])
def test_a_saved_sheet_comes_back_exactly(api, kind, data):
    headers = api.as_("staff")
    assert _put(api, kind, headers, data).status_code == 200
    res = api.get(_path(kind), headers=headers)
    assert res.status_code == 200
    assert res.json()["data"] == data
    assert res.json()["saved_at"] == SAVED_AT
    assert res.json()["updated_at"]


def test_nothing_saved_is_404(api):
    res = api.get(_path("radio"), headers=api.as_("nco"))
    assert res.status_code == 404
    assert res.json()["detail"] == "No draft saved"


def test_each_save_replaces_the_last(api, db):
    headers = api.as_("staff")
    _put(api, "inspection", headers, INSPECTION)
    # A cadet removed from the sheet must stay removed, so this is a
    # replacement, not a merge.
    smaller = {**INSPECTION, "marks": {"101": {"score": "9", "comments": []}}, "order": [101]}
    _put(api, "inspection", headers, smaller, saved_at="2026-03-04T19:50:00.000Z")

    got = api.get(_path("inspection"), headers=headers).json()
    assert got["data"] == smaller
    assert got["saved_at"] == "2026-03-04T19:50:00.000Z"
    assert db.query(AssessmentDraft).count() == 1


def test_a_save_from_an_older_page_has_no_saved_at(api):
    headers = api.as_("staff")
    api.put(_path("radio"), json={"data": RADIO}, headers=headers)
    assert api.get(_path("radio"), headers=headers).json()["saved_at"] is None


def test_each_assessor_has_their_own_draft(api):
    # Two inspectors marking different flights on the same night mustn't
    # overwrite each other's sheet.
    _put(api, "inspection", api.as_("staff"), INSPECTION)
    _put(api, "inspection", api.as_("snco"), {**INSPECTION, "uniform": "mtp", "marks": {}, "order": []})

    assert api.get(_path("inspection"), headers=api.as_("staff")).json()["data"]["uniform"] == "blues"
    assert api.get(_path("inspection"), headers=api.as_("snco")).json()["data"]["uniform"] == "mtp"
    assert api.get(_path("inspection"), headers=api.as_("staff2")).status_code == 404


def test_each_kind_of_sheet_is_kept_apart(api):
    # A radio assessment in progress mustn't replace the inspection sheet.
    headers = api.as_("staff")
    _put(api, "inspection", headers, INSPECTION)
    _put(api, "radio", headers, RADIO)
    assert api.get(_path("inspection"), headers=headers).json()["data"] == INSPECTION
    assert api.get(_path("radio"), headers=headers).json()["data"] == RADIO


def test_a_draft_never_counts_as_a_submitted_inspection(api, db):
    # History and flight scores read Inspection_Sheets. A half-marked night
    # must not appear there, or every unmarked cadet would look AWOL.
    _put(api, "inspection", api.as_("staff"), INSPECTION)
    assert db.query(InspectionSheet).count() == 0
    assert api.get("/inspections/sheets", headers=api.as_("staff")).json() == []


def test_an_empty_sheet_can_be_saved(api):
    headers = api.as_("staff")
    assert _put(api, "inspection", headers, {"date": "2026-03-04", "marks": {}}).status_code == 200


# ── rejections ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("body", [
    {"data": "nope"},
    {"data": ["a", "list"]},
    {"saved_at": SAVED_AT},
    {"data": RADIO, "saved_at": 12},
])
def test_malformed_saves_are_422(api, body):
    assert api.put(_path("radio"), json=body, headers=api.as_("staff")).status_code == 422


def test_an_oversized_draft_is_refused_and_keeps_the_previous_one(api, monkeypatch):
    headers = api.as_("staff")
    _put(api, "radio", headers, RADIO)
    monkeypatch.setattr(drafts, "MAX_DRAFT_BYTES", 200)
    res = _put(api, "radio", headers, {**RADIO, "comments": "x" * 500})
    assert res.status_code == 413
    assert api.get(_path("radio"), headers=headers).json()["data"] == RADIO


# ── clearing ──────────────────────────────────────────────────────────────────

def test_clearing_removes_only_your_own_draft_of_that_sheet(api):
    _put(api, "radio", api.as_("staff"))
    _put(api, "leadership", api.as_("staff"))
    _put(api, "radio", api.as_("nco"))

    assert api.delete(_path("radio"), headers=api.as_("staff")).json() == {"deleted": True}
    assert api.get(_path("radio"), headers=api.as_("staff")).status_code == 404
    assert api.get(_path("leadership"), headers=api.as_("staff")).status_code == 200
    assert api.get(_path("radio"), headers=api.as_("nco")).status_code == 200


def test_clearing_with_nothing_saved_is_fine(api):
    res = api.delete(_path("space"), headers=api.as_("nco"))
    assert res.status_code == 200
    assert res.json() == {"deleted": False}


# ── stress: a whole night's marking, saved cadet by cadet ─────────────────────
# The night every inspection score was lost to a refresh is why drafts exist.
# These check the database itself ends up holding the sheet exactly.

def _night(n):
    """An inspection sheet with n cadets, each with a few comments, names and
    comments not all ASCII."""
    marks = {
        str(1000 + i): {
            "score": str(i % 11),
            "absent": i % 17 == 0,
            "comments": [
                {"id": f"c{i}-{j}", "region": region, "type": kind, "text": f"Ünal’s {region.lower()} — {j}"}
                for j, (region, kind) in enumerate([("Shoes", "fault"), ("Beret", "positive"), ("Tie", "fault")])
            ],
        }
        for i in range(n)
    }
    return {**INSPECTION, "marks": marks, "order": [1000 + i for i in reversed(range(n))]}


def _stored(db, kind="inspection"):
    # Read the row back from the database, not from the session's cache.
    db.expire_all()
    return db.query(AssessmentDraft).filter_by(kind=kind).one()


def test_a_full_nights_sheet_is_stored_in_the_database_exactly(api, db):
    sheet = _night(150)
    assert _put(api, "inspection", api.as_("snco"), sheet).status_code == 200

    row = _stored(db)
    assert row.data == sheet
    assert row.saved_at == SAVED_AT
    assert api.get(_path("inspection"), headers=api.as_("snco")).json()["data"] == sheet


def test_saving_after_every_cadet_ends_with_every_cadet(api, db):
    headers = api.as_("snco")
    for n in range(1, 121):
        saved_at = f"2026-03-04T19:{n // 60:02d}:{n % 60:02d}.000Z"
        assert _put(api, "inspection", headers, _night(n), saved_at=saved_at).status_code == 200

    row = _stored(db)
    assert row.data == _night(120)
    assert len(row.data["marks"]) == 120
    assert db.query(AssessmentDraft).count() == 1


def test_the_same_save_sent_twice_is_harmless(api, db):
    # A save whose answer was lost to bad signal is sent again by the page.
    headers = api.as_("snco")
    sheet = _night(5)
    for _ in range(2):
        assert _put(api, "inspection", headers, sheet).status_code == 200
    assert db.query(AssessmentDraft).count() == 1
    assert _stored(db).data == sheet


def test_a_drawn_signature_sized_sheet_is_stored_whole(api, db):
    # Space and MOI carry the cadet's signature as a data URL: the biggest
    # drafts, and the ones a size cap or a truncating column would hurt.
    sheet = {**RADIO, "cadetSignature": "data:image/png;base64," + "A" * 400_000}
    assert _put(api, "space", api.as_("nco"), sheet).status_code == 200
    assert _stored(db, "space").data == sheet


# ── a save built on a copy that has since changed ─────────────────────────────
# An old tab, or a second phone, mustn't save over newer work: the page sends
# the saved_at of the copy it built on, and a mismatch is a 409 with the
# server's copy so the page can merge.

LATER = "2026-03-04T19:55:00.000Z"


def _put_on(api, headers, data, saved_at, base):
    return api.put(_path("inspection"), headers=headers,
                   json={"data": data, "saved_at": saved_at, "base_saved_at": base})


def test_a_save_built_on_the_current_copy_goes_through(api, db):
    headers = api.as_("snco")
    assert _put_on(api, headers, _night(1), SAVED_AT, None).status_code == 200
    assert _put_on(api, headers, _night(2), LATER, SAVED_AT).status_code == 200
    assert _stored(db).data == _night(2)


def test_a_save_built_on_an_older_copy_is_409_and_keeps_the_newer_one(api, db):
    headers = api.as_("snco")
    _put_on(api, headers, _night(3), LATER, None)

    res = _put_on(api, headers, _night(1), "2026-03-04T20:00:00.000Z", SAVED_AT)

    assert res.status_code == 409
    assert res.json()["detail"]["draft"]["data"] == _night(3)
    assert res.json()["detail"]["draft"]["saved_at"] == LATER
    assert _stored(db).data == _night(3)


def test_a_save_that_expected_nothing_saved_is_409_when_something_is(api, db):
    headers = api.as_("snco")
    _put_on(api, headers, _night(3), LATER, None)
    res = _put_on(api, headers, _night(1), "2026-03-04T20:00:00.000Z", None)
    assert res.status_code == 409
    assert _stored(db).data == _night(3)


def test_a_save_that_expected_a_copy_since_cleared_is_409_with_no_draft(api, db):
    headers = api.as_("snco")
    res = _put_on(api, headers, _night(1), LATER, SAVED_AT)
    assert res.status_code == 409
    assert res.json()["detail"]["draft"] is None
    assert db.query(AssessmentDraft).count() == 0


def test_a_page_from_before_base_saved_at_still_saves_over_whatever_is_there(api, db):
    headers = api.as_("snco")
    _put_on(api, headers, _night(3), LATER, None)
    assert _put(api, "inspection", headers, _night(1)).status_code == 200
    assert _stored(db).data == _night(1)


def test_one_persons_copy_never_conflicts_with_anothers(api):
    _put_on(api, api.as_("staff"), _night(3), LATER, None)
    assert _put_on(api, api.as_("snco"), _night(1), SAVED_AT, None).status_code == 200


# ── clearing only up to a time, for a sheet sent from the offline queue ───────

@pytest.mark.parametrize("through,deleted", [
    (SAVED_AT, True),                       # the queued sheet itself
    ("2026-03-04T19:50:00.000Z", True),     # an older autosave of it
    ("2026-03-04T19:40:00.000Z", False),    # a newer sheet started since
    ("2026-03-04T19:42:00", True),          # no zone: read as UTC
])
def test_clearing_through_a_time_leaves_a_newer_sheet(api, db, through, deleted):
    headers = api.as_("staff")
    _put(api, "radio", headers)
    res = api.delete(_path("radio"), params={"through": through}, headers=headers)
    assert res.status_code == 200
    assert res.json() == {"deleted": deleted}
    assert db.query(AssessmentDraft).count() == (0 if deleted else 1)


def test_clearing_through_a_time_also_clears_a_draft_with_no_time(api, db):
    headers = api.as_("staff")
    api.put(_path("radio"), json={"data": RADIO}, headers=headers)
    assert api.delete(_path("radio"), params={"through": SAVED_AT}, headers=headers).json() == {"deleted": True}


def test_clearing_through_nonsense_is_400_and_keeps_the_draft(api, db):
    headers = api.as_("staff")
    _put(api, "radio", headers)
    assert api.delete(_path("radio"), params={"through": "soon"}, headers=headers).status_code == 400
    assert db.query(AssessmentDraft).count() == 1


def test_clearing_through_a_time_with_nothing_saved_is_fine(api):
    res = api.delete(_path("radio"), params={"through": SAVED_AT}, headers=api.as_("staff"))
    assert res.json() == {"deleted": False}


# ── saves arriving at the same instant (real Postgres only) ───────────────────
# SQLite ignores FOR UPDATE, so this needs TEST_POSTGRES_URL, e.g.
#   TEST_POSTGRES_URL=postgresql://app:<password>@localhost:5433/app pytest -k same_instant

PG_URL = os.environ.get("TEST_POSTGRES_URL")


@pytest.mark.skipif(not PG_URL, reason="needs TEST_POSTGRES_URL (a real Postgres)")
def test_saves_at_the_same_instant_on_the_same_copy_let_exactly_one_through(monkeypatch):
    # Ten phones that all loaded the same copy save at once. Without the row
    # lock several pass the base_saved_at check and all but the last are
    # silently overwritten; with it, one wins and the rest are told to merge.
    schema = "draft_race_test"
    admin = create_engine(PG_URL)
    with admin.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE; CREATE SCHEMA {schema}"))
    engine = create_engine(PG_URL, connect_args={"options": f"-csearch_path={schema}"}, pool_size=12)
    try:
        Base.metadata.create_all(engine)
        idinfo = {"email": "snco@317atc.co.uk"}
        with Session(engine) as db:
            drafts.save_draft("inspection", drafts.DraftBody(data=_night(1), saved_at=SAVED_AT), db, idinfo)

        gate = threading.Barrier(10)
        # Each save pauses after reading the row, as a slow request would, so
        # the saves really do overlap between the check and the write.
        find = drafts._find

        def slow_find(*args, **kwargs):
            found = find(*args, **kwargs)
            time.sleep(0.2)
            return found

        monkeypatch.setattr(drafts, "_find", slow_find)

        def save(i):
            body = drafts.DraftBody(data=_night(2 + i), saved_at=f"2026-03-04T20:00:{i:02d}.000Z",
                                    base_saved_at=SAVED_AT)
            with Session(engine) as db:
                gate.wait()
                try:
                    drafts.save_draft("inspection", body, db, idinfo)
                    return i
                except HTTPException as e:
                    assert e.status_code == 409
                    return None

        with ThreadPoolExecutor(10) as pool:
            winners = [i for i in pool.map(save, range(10)) if i is not None]

        assert len(winners) == 1
        with Session(engine) as db:
            assert db.query(AssessmentDraft).one().data == _night(2 + winners[0])
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        admin.dispose()
