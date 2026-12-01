"""The discipline log: who can reach it, logging, editing, and what happens
when a cadet leaves the roster."""

from datetime import datetime, timedelta

import pytest

from database.models import Cadet, DisciplineEntry

AMY, BEN = 1, 2


@pytest.fixture
def cadets(db):
    db.add_all([
        Cadet(cin=AMY, first_name="Amy", last_name="Able", rank="Cadet", flight="A"),
        Cadet(cin=BEN, first_name="Siobhán", last_name="Ó Briain", rank="Corporal", flight="B"),
    ])
    db.commit()


def _log(api, persona="staff", **body):
    return api.post("/discipline", headers=api.as_(persona), json={
        "cadet_cin": AMY, "description": "Phone out during the drill lesson", **body})


# ── access ───────────────────────────────────────────────────────────────────

ENDPOINTS = [("get", "/discipline"), ("post", "/discipline"), ("put", "/discipline/1"),
             ("delete", "/discipline/1")]


@pytest.mark.parametrize("method,path", ENDPOINTS)
@pytest.mark.parametrize("persona,code", [(None, 401), ("cadet", 403), ("nco", 403), ("snco", 403)])
def test_cadets_of_any_rank_are_kept_out(api, cadets, method, path, persona, code):
    # "SNCO" here is the adult SNCOs, who sign in as staff: cadet SNCOs never see it.
    headers = api.as_(persona) if persona else {}
    call = getattr(api, method)
    res = call(path, headers=headers) if method in ("get", "delete") else call(path, json={}, headers=headers)
    assert res.status_code == code


@pytest.mark.parametrize("persona", ["staff", "owner", "oc"])
def test_every_staff_member_can_log_and_read(api, cadets, persona):
    assert _log(api, persona).status_code == 201
    entries = api.get("/discipline", headers=api.as_(persona)).json()["entries"]
    assert [e["description"] for e in entries] == ["Phone out during the drill lesson"]


# ── logging ──────────────────────────────────────────────────────────────────

def test_an_entry_records_who_what_and_what_was_done(api, cadets):
    res = _log(api, incident_date="2026-11-04", action_taken="Spoke to her after parade")
    assert res.status_code == 201
    entry = res.json()
    assert entry["cadet_cin"] == AMY
    assert entry["cadet_name"] == "Cadet Amy Able"
    assert entry["flight"] == "A"
    assert entry["incident_date"].startswith("2026-11-04T00:00")
    assert entry["action_taken"] == "Spoke to her after parade"
    assert entry["is_mine"] and entry["can_change"]
    assert entry["logged_by"]


def test_no_date_means_today_and_no_action_is_left_blank(api, cadets):
    entry = _log(api, action_taken="   ").json()
    today = datetime.now().strftime("%Y-%m-%d")
    assert entry["incident_date"].startswith(today)
    assert entry["action_taken"] is None


def test_non_ascii_names_come_back_intact(api, cadets):
    entry = _log(api, cadet_cin=BEN).json()
    assert entry["cadet_name"] == "Corporal Siobhán Ó Briain"


@pytest.mark.parametrize("body,detail", [
    ({"description": "   "}, "Say what happened"),
    ({"incident_date": "not a date"}, "Invalid date"),
    ({"incident_date": (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")}, "future"),
])
def test_bad_input_is_refused_with_a_reason(api, cadets, db, body, detail):
    res = _log(api, **body)
    assert res.status_code == 400
    assert detail in res.json()["detail"]
    assert db.query(DisciplineEntry).count() == 0


def test_an_unknown_cadet_is_a_404(api, cadets):
    assert _log(api, cadet_cin=999).status_code == 404


def test_a_missing_field_is_a_validation_error(api, cadets):
    res = api.post("/discipline", headers=api.as_("staff"), json={"description": "x"})
    assert res.status_code == 422


# ── reading ──────────────────────────────────────────────────────────────────

def test_newest_incident_first_and_filtered_by_cadet(api, cadets):
    _log(api, incident_date="2026-10-01", description="Older")
    _log(api, incident_date="2026-11-01", description="Newer")
    _log(api, cadet_cin=BEN, incident_date="2026-10-15", description="Ben's")

    every = api.get("/discipline", headers=api.as_("staff")).json()["entries"]
    assert [e["description"] for e in every] == ["Newer", "Ben's", "Older"]

    amy = api.get(f"/discipline?cin={AMY}", headers=api.as_("staff")).json()["entries"]
    assert [e["description"] for e in amy] == ["Newer", "Older"]


def test_an_empty_log_is_an_empty_list(api, cadets):
    assert api.get("/discipline", headers=api.as_("staff")).json() == {"entries": []}


# ── editing and deleting ─────────────────────────────────────────────────────

def test_the_author_can_add_the_action_later(api, cadets):
    entry = _log(api).json()
    res = api.put(f"/discipline/{entry['id']}", headers=api.as_("staff"), json={
        "description": entry["description"], "action_taken": "Parents phoned"})
    assert res.status_code == 200
    assert res.json()["action_taken"] == "Parents phoned"
    assert res.json()["updated_at"]


def test_an_entry_can_be_moved_to_the_right_cadet(api, cadets):
    entry = _log(api).json()
    res = api.put(f"/discipline/{entry['id']}", headers=api.as_("staff"), json={
        "description": entry["description"], "cadet_cin": BEN})
    assert res.json()["cadet_cin"] == BEN
    assert res.json()["cadet_name"] == "Corporal Siobhán Ó Briain"


def test_someone_elses_entry_is_read_only(api, cadets):
    entry = _log(api, "staff").json()
    seen = api.get("/discipline", headers=api.as_("staff2")).json()["entries"][0]
    assert not seen["is_mine"] and not seen["can_change"]

    put = api.put(f"/discipline/{entry['id']}", headers=api.as_("staff2"), json={"description": "Changed"})
    assert put.status_code == 403
    assert api.delete(f"/discipline/{entry['id']}", headers=api.as_("staff2")).status_code == 403


def test_an_edit_still_has_to_say_what_happened(api, cadets):
    entry = _log(api).json()
    res = api.put(f"/discipline/{entry['id']}", headers=api.as_("staff"), json={"description": ""})
    assert res.status_code == 400


def test_the_author_can_delete_their_entry(api, cadets, db):
    entry = _log(api).json()
    assert api.delete(f"/discipline/{entry['id']}", headers=api.as_("staff")).status_code == 200
    assert db.query(DisciplineEntry).count() == 0


@pytest.mark.parametrize("method", ["put", "delete"])
def test_a_missing_entry_is_a_404(api, cadets, method):
    call = getattr(api, method)
    res = call("/discipline/42", headers=api.as_("staff")) if method == "delete" else \
        call("/discipline/42", headers=api.as_("staff"), json={"description": "x"})
    assert res.status_code == 404


# ── the roster moving underneath ─────────────────────────────────────────────

def test_the_entry_outlives_the_cadet_leaving(api, cadets, db):
    # The scraper hard-deletes leavers; the record of how a matter was handled stays.
    _log(api)
    # SQLite in the tests doesn't enforce ON DELETE SET NULL, so do what Postgres does.
    db.query(DisciplineEntry).update({DisciplineEntry.cadet_id: None})
    db.query(Cadet).filter(Cadet.cin == AMY).delete()
    db.commit()
    db.expire_all()
    entry = api.get("/discipline", headers=api.as_("staff")).json()["entries"][0]
    assert entry["cadet_cin"] is None
    assert entry["cadet_name"] == "Cadet Amy Able"
    assert entry["flight"] is None


def test_an_entry_whose_author_has_gone_can_be_tidied_by_anyone(api, cadets, db):
    entry = _log(api, "staff").json()
    db.query(DisciplineEntry).update({DisciplineEntry.author_id: None})
    db.commit()
    seen = api.get("/discipline", headers=api.as_("staff2")).json()["entries"][0]
    assert seen["logged_by"] == "Former staff" and seen["can_change"]
    assert api.delete(f"/discipline/{entry['id']}", headers=api.as_("staff2")).status_code == 200
