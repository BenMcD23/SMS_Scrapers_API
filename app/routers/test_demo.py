"""The demo's named logins (core/demo.py, routers/demo.py), with the real token
and role checks. The names are real people's and the demo is on a public
address, so what matters most is what it refuses."""

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

import core.security as security
from core import demo
from core.db import get_db
from core.ratelimit import limiter
from database.models import Cadet, CadetAttendance, ParadeReportRecipient, Staff, User
from routers import access, assessment_drafts, parade_reports, settings, volunteer_portal
from routers import demo as demo_router
from scripts.dev_server import REPORT_NIGHTS, ensure_demo_people, seed, seed_parade_reports

EXAMPLE = Path(__file__).resolve().parents[2] / "docs" / "demo-people.example.json"
PASSCODE = "blue-hangar-317"


def person(**over):
    return {"first_name": "Nina", "last_name": "Dummy", "rank": "Cpl", "role": "nco", **over}


@pytest.fixture
def running(monkeypatch):
    monkeypatch.setenv("DEV_FAKE_AUTH", "1")
    file = demo.load(EXAMPLE)
    monkeypatch.setattr(demo, "_active", file)
    return file


@pytest.fixture
def client(session_factory):
    """The demo's own app: the real one never has these routes mounted."""
    app = FastAPI()
    app.state.limiter = limiter
    for r in (demo_router, access, assessment_drafts, parade_reports, settings, volunteer_portal):
        app.include_router(r.router)

    def _db():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    return TestClient(app)


def sign_in(client, person_id):
    res = client.post("/demo/sign-in", json={"passcode": PASSCODE, "person_id": person_id})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# ── Who gets in ───────────────────────────────────────────────────────────────

def test_the_names_need_the_passcode(client, running):
    assert client.get("/demo").json() == {"enabled": True}
    for wrong in ("", "nope", "blue-hangar-31", "bløe"):
        res = client.post("/demo/people", json={"passcode": wrong})
        assert res.status_code == 403 and "Dummy" not in res.text
        assert client.post("/demo/sign-in", json={"passcode": wrong, "person_id": "nina-dummy"}).status_code == 403
    listed = client.post("/demo/people", json={"passcode": f" {PASSCODE} "}).json()
    assert listed[0] == {"id": "olive-example", "name": "Olive Example", "rank": "Flt Lt", "role": "staff"}
    assert len(listed) == len(running.people)


@pytest.mark.parametrize("who,role,is_oc", [
    ("olive-example", "staff", True), ("sam-sample", "staff", False),
    ("zoe-o-test", "snco", False), ("nina-dummy", "nco", False),
])
def test_each_person_signs_in_with_the_role_the_file_gives(client, running, monkeypatch, who, role, is_oc):
    monkeypatch.setattr(security, "OC_EMAIL", next(p.email for p in running.people if p.oc))
    assert client.get("/access/me", headers=sign_in(client, who)).json() == {"role": role, "is_oc": is_oc}


def test_someone_not_in_the_file_cant_sign_in(client, running):
    assert client.post("/demo/sign-in", json={"passcode": PASSCODE, "person_id": "ghost"}).status_code == 404


@pytest.mark.parametrize("token", [
    "dev-fake-token", "dev-fake-token:snco", "demo-token:nina-dummy", "demo-token:nina-dummy:", "",
    "demo-token:nina-dummy:" + "0" * 64,
])
def test_only_tokens_the_demo_gave_out_work(client, running, token):
    # The dev token above all: it is in this public repo and means the owner.
    assert client.get("/access/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.get("/access/me").status_code == 401


def test_one_persons_token_cant_be_edited_into_anothers(client, running):
    mine = sign_in(client, "nina-dummy")["Authorization"]
    forged = mine.replace("nina-dummy", "olive-example")
    assert client.get("/access/me", headers={"Authorization": forged}).status_code == 401


def test_nobody_in_the_demo_is_the_owner(running):
    assert security.OWNER_EMAIL not in {p.email for p in running.people}


def test_a_token_outlives_other_people_being_added_but_not_a_new_passcode(client, running, monkeypatch):
    held = sign_in(client, "nina-dummy")
    raw = running.model_dump()
    monkeypatch.setattr(demo, "_active", demo.DemoFile(**{**raw, "people": [person(first_name="New"), *raw["people"]]}))
    assert client.get("/access/me", headers=held).json()["role"] == "nco"
    monkeypatch.setattr(demo, "_active", demo.DemoFile(**{**raw, "passcode": "another-one"}))
    assert client.get("/access/me", headers=held).status_code == 401


# ── Off everywhere else ───────────────────────────────────────────────────────

def test_the_real_app_has_no_demo_routes(api):
    assert api.get("/demo").status_code == 404
    assert api.post("/demo/people", json={"passcode": PASSCODE}).status_code == 404


def test_enabled_without_the_dev_flag_it_stays_off(client, running, monkeypatch):
    token = demo.token_for("nina-dummy")
    monkeypatch.delenv("DEV_FAKE_AUTH")
    monkeypatch.setattr(security.id_token, "verify_oauth2_token", lambda *a, **k: (_ for _ in ()).throw(ValueError()))
    assert client.get("/demo").json() == {"enabled": False}
    assert client.post("/demo/people", json={"passcode": PASSCODE}).status_code == 404
    assert client.get("/access/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


# ── A room of people at once ──────────────────────────────────────────────────

def test_two_ncos_marking_the_same_sheet_keep_their_own_drafts(client, running):
    # What the single dev "NCO" login gets wrong, and why everyone has a name.
    nina, ned = sign_in(client, "nina-dummy"), sign_in(client, "ned-madeup")
    for who, mark in ((nina, 1), (ned, 2)):
        body = {"data": {"mark": mark}, "saved_at": "2026-01-01T19:00:00Z", "base_saved_at": None}
        assert client.put("/assessment-drafts/radio", json=body, headers=who).status_code == 200
    assert client.get("/assessment-drafts/radio", headers=nina).json()["data"] == {"mark": 1}


def test_real_records_cant_be_brought_into_the_demo(client, running, db):
    staff = sign_in(client, "sam-sample")
    res = client.post("/save-credentials", json={"role_user": "me", "role_pass": "secret"}, headers=staff)
    assert res.status_code == 403 and "Don't type yours in" in res.json()["detail"]
    assert client.post("/vp-sync", json={}, headers=staff).status_code == 403
    assert db.query(User).count() == 0


# ── The roster ────────────────────────────────────────────────────────────────

def test_everyone_goes_on_the_roster_once(db, running):
    db.add(Cadet(cin=50, first_name="Made", last_name="Up"))
    db.commit()
    assert ensure_demo_people(db, running.people) == len(running.people)
    assert ensure_demo_people(db, running.people) == 0  # a restart
    assert db.query(User).count() == len(running.people)
    assert {s.email for s in db.query(Staff)} == {p.email for p in running.people if p.role == "staff"}
    nina = db.query(Cadet).filter(Cadet.email == "demo.nina-dummy@317atc.co.uk").one()
    assert nina.rank == "Cpl" and db.query(CadetAttendance).filter_by(cadet_id=nina.cin).count()


def test_signing_in_uses_the_account_the_seed_made(client, db, running):
    ensure_demo_people(db, running.people)
    client.get("/settings/user-profile", headers=sign_in(client, "sam-sample"))
    assert db.query(User).count() == len(running.people)


def test_the_demos_ncos_can_read_the_parade_reports_and_are_on_them(client, db, running, outbox):
    # The order dev_server.main runs them in: people first, so they're counted.
    seed(db)
    ensure_demo_people(db, running.people)
    seed_parade_reports(db)
    ncos = [p for p in running.people if p.role != "staff"]
    assert {p.role for p in ncos} == {"nco", "snco"}
    for person in ncos:
        headers = sign_in(client, person.id)
        body = client.get("/parade-reports", headers=headers).json()
        assert body["onList"] and not body["canManage"] and len(body["reports"]) == REPORT_NIGHTS
        for report in body["reports"]:
            cadets = client.get(f"/parade-reports/{report['date']}", headers=headers).json()["cadets"]
            assert f"{person.first_name} {person.last_name}" in {c["name"] for c in cadets}
    # Staff read the reports without being on the list.
    listed = {r.email for r in db.query(ParadeReportRecipient)}
    assert not listed & {p.email for p in running.people if p.role == "staff"}
    assert not outbox


# ── The file ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("bad", [
    {"passcode": "short", "people": [person()]},
    {"passcode": PASSCODE, "people": []},
    {"people": [person()]},
    {"passcode": PASSCODE, "people": [person(role="cadet")]},
    {"passcode": PASSCODE, "people": [person(first_name=" ")]},
    {"passcode": PASSCODE, "people": [person(rank="Flt Lt")]},  # staff listed as an NCO
    {"passcode": PASSCODE, "people": [person(oc=True)]},
    {"passcode": PASSCODE, "people": [person(), person(rank="Sgt", role="snco")]},  # listed twice
    {"passcode": PASSCODE, "people": [person(first_name="李", last_name="王")]},  # no usable id
    {"passcode": PASSCODE, "people": [person(rol="nco")]},
])
def test_a_mistake_in_the_file_stops_the_server_starting(tmp_path, bad):
    path = tmp_path / "people.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValidationError):
        demo.load(path)
