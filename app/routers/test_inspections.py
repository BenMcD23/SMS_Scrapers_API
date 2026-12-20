"""Inspection sheets: submission/merging, AWOL detection, scoring, history
rankings, per-date browsing, PDF export and the AI analysis."""

import json
from datetime import datetime, timedelta

import pytest

import routers.inspections as insp
from database.models import Cadet, CadetAbsence, InspectionSheet

STAFF = {"Authorization": "Bearer staff"}
SNCO = {"Authorization": "Bearer snco"}


@pytest.fixture
def squadron(db):
    db.add_all([
        Cadet(cin=1, first_name="Amy", last_name="Able", flight="A", rank="Cpl"),
        Cadet(cin=2, first_name="Ben", last_name="Baker", flight="A"),
        Cadet(cin=3, first_name="Cal", last_name="Cole", flight="A"),
        Cadet(cin=4, first_name="Dee", last_name="Dunn", flight="B"),
    ])
    # Ben has a logged absence for the parade night.
    db.add(CadetAbsence(cadet_id=2, date_from=datetime(2026, 3, 1), date_to=datetime(2026, 3, 10),
                        reason="Holiday", scraped_at=datetime(2026, 3, 1)))
    db.commit()


def _submit(api, marks, date="2026-03-04", headers=STAFF, **extra):
    return api.post("/inspections", json={"date": date, "marks": marks, **extra}, headers=headers)


# ── access ────────────────────────────────────────────────────────────────────

def _call(api, method, path, headers):
    if method in ("get", "delete"):
        return getattr(api, method)(path, headers=headers)
    return api.post(path, json={}, headers=headers)


# What the inspection sheet itself needs: SNCOs run inspections.
@pytest.mark.parametrize("method,path", [
    ("get", "/absences"), ("post", "/inspections"), ("get", "/inspections/comments"),
])
def test_staff_and_snco_only(api, method, path):
    assert _call(api, method, path, {}).status_code == 401
    for persona in ("nco", "cadet"):
        assert _call(api, method, path, api.as_(persona)).status_code == 403
    for persona in ("staff", "snco"):
        assert _call(api, method, path, api.as_(persona)).status_code not in (401, 403)


# History, saved sheets and analysis are on the site's staff-only
# /cadets/inspections page, so SNCOs are kept out here too.
@pytest.mark.parametrize("method,path", [
    ("get", "/inspections/history"), ("get", "/inspections/sheets"), ("get", "/inspections/sheets/1"),
    ("delete", "/inspections/sheets/1"), ("get", "/inspections/sheets/1/pdf"), ("post", "/inspections/analyse"),
    # Tidying rewrites saved sheets, so SNCOs who mark them can't.
    ("post", "/inspections/comments/tidy"), ("post", "/inspections/comments/merge"),
])
def test_staff_only(api, method, path):
    assert _call(api, method, path, {}).status_code == 401
    for persona in ("snco", "nco", "cadet"):
        assert _call(api, method, path, api.as_(persona)).status_code == 403
    assert _call(api, method, path, api.as_("staff")).status_code not in (401, 403)


# ── helpers ───────────────────────────────────────────────────────────────────

def test_parse_date_rejects_bad_input(api):
    assert api.get("/absences?date=04/03/2026", headers=STAFF).status_code == 400
    assert _submit(api, [], date="yesterday").status_code == 400


@pytest.mark.parametrize("n,label", [
    (1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th"), (11, "11th"), (12, "12th"), (13, "13th"),
    (19, "19th"), (21, "21st"), (22, "22nd"), (23, "23rd"), (101, "101st"), (111, "111st"),
])
def test_ordinal_mirrors_the_spreadsheet(n, label):
    # 111 → "111st": the spreadsheet only special-cases 11–19, and we match it.
    assert insp._ordinal(n) == label


@pytest.mark.parametrize("values,ranks", [
    ([], []),
    ([5], [1]),
    ([1, 3, 2], [3, 1, 2]),
    ([9, 9, 7], [1, 1, 3]),
    ([0, 0, 0], [1, 1, 1]),
])
def test_competition_ranks(values, ranks):
    assert insp._competition_ranks(values) == ranks


def test_flight_scores_unit():
    marks = [
        {"cin": 1, "score": 7.5, "absent": False},
        {"cin": 2, "absent": True},           # excused
        {"cin": 3, "absent": True},           # awol
        {"cin": 4, "score": None},            # present, unscored
        {"cin": 9, "score": 3},               # cadet not on the roster
    ]
    scores = insp._flight_scores(marks, {3}, {1: "A", 2: "A", 3: "A", 4: "B"})
    assert scores["A"] == {"total": 2.5, "present_count": 1, "awol_count": 1}
    assert scores["B"] == {"total": 0.0, "present_count": 1, "awol_count": 0}
    assert scores["Unassigned"]["total"] == 3


def test_summarise_timeline_empty_and_mixed():
    assert insp.summarise_timeline([]) == {
        "present_count": 0, "attendance_avg": 0.0, "score_avg": 0.0, "overall": 0.0}
    tl = [{"absent": False, "score": 8}, {"absent": False, "score": None}, {"absent": True, "score": None},
          {"absent": False, "score": 6}]
    assert insp.summarise_timeline(tl) == {
        "present_count": 3, "attendance_avg": 75.0, "score_avg": 7.0, "overall": 5.25}


# ── absences ──────────────────────────────────────────────────────────────────

def test_absences_on_a_date_inclusive(api, squadron):
    assert [a["cin"] for a in api.get("/absences?date=2026-03-01", headers=SNCO).json()] == [2]
    assert [a["cin"] for a in api.get("/absences?date=2026-03-10", headers=SNCO).json()] == [2]
    assert api.get("/absences?date=2026-03-11", headers=SNCO).json() == []
    # No date means today — just mustn't error.
    assert api.get("/absences", headers=SNCO).status_code == 200


# ── submit ────────────────────────────────────────────────────────────────────

def test_submit_resolves_the_whole_flight(api, db, squadron):
    res = _submit(api, [
        {"cin": 1, "score": 8, "comments": [{"type": "fault", "region": "Shoes", "text": "dull"}]},
        {"cin": 3, "absent": True},
    ], uniform="mtp")
    assert res.status_code == 200
    body = res.json()
    # Cal marked absent with no log = AWOL; Ben (not marked, has a log) is
    # excused; B-flight Dee isn't pulled in.
    assert body["awol"] == [3]
    assert body["flight_scores"] == {"A": {"total": 3.0, "present_count": 1, "awol_count": 1}}

    sheet = db.get(InspectionSheet, body["id"])
    marks = {m["cin"]: m for m in sheet.data["marks"]}
    assert set(marks) == {1, 2, 3}
    assert marks[2] == {**marks[2], "absent": True, "awol": False, "auto": True}
    assert sheet.data["uniform"] == "mtp"
    assert sheet.submitted_by == "staff@317atc.co.uk"


def test_a_banned_cadet_is_still_on_their_flights_roster(api, db, squadron):
    # Banned only bars a cadet from events. They still parade, so an unmarked
    # banned cadet with no absence log is AWOL like anyone else in the flight.
    db.add(Cadet(cin=5, first_name="Eve", last_name="Ent", flight="A", banned=True))
    db.commit()
    body = _submit(api, [{"cin": 1, "score": 8}, {"cin": 3, "score": 6}]).json()
    assert body["awol"] == [5]
    assert body["flight_scores"]["A"] == {"total": 14 - insp.AWOL_PENALTY, "present_count": 2, "awol_count": 1}


def test_unmarked_cadet_without_a_log_is_awol(api, squadron):
    body = _submit(api, [{"cin": 1, "score": 5}], date="2026-04-01").json()
    # Ben's absence doesn't cover April, so both Ben and Cal are AWOL.
    assert body["awol"] == [2, 3]
    assert body["flight_scores"]["A"]["total"] == 5 - 2 * insp.AWOL_PENALTY


def _remove(db, *cins):
    # What the old scraper did to leavers: the row goes, the sheets don't.
    db.query(Cadet).filter(Cadet.cin.in_(cins)).delete(synchronize_session=False)
    db.commit()


def test_a_cadet_who_leaves_keeps_their_mark_and_counts_for_their_flight(api, db, squadron):
    sid = _submit(api, [{"cin": 1, "score": 8, "comments": [_c("Shoes", "Uppers")]},
                        {"cin": 3, "absent": True}]).json()["id"]
    before = api.get(f"/inspections/sheets/{sid}", headers=STAFF).json()["flights"]
    _remove(db, 1, 3)

    flights = api.get(f"/inspections/sheets/{sid}", headers=STAFF).json()["flights"]
    assert [f["flight"] for f in flights] == ["A"]
    # Same figures as the night it was marked: Amy's 8, Cal's AWOL penalty.
    for key in ("present", "awol", "penalty", "average", "total"):
        assert flights[0][key] == before[0][key]
    amy = next(c for c in flights[0]["cadets"] if c["cin"] == 1)
    assert (amy["first_name"], amy["last_name"]) == ("1", "Cadet Left")
    assert amy["score"] == 8 and amy["faults"] == [{"region": "Shoes", "text": "Uppers"}]
    assert api.get(f"/inspections/sheets/{sid}/pdf", headers=STAFF).content.startswith(b"%PDF")


def test_a_later_submission_still_counts_a_leaver_for_their_flight(api, db, squadron):
    _submit(api, [{"cin": 1, "score": 8}, {"cin": 3, "absent": True}])
    _remove(db, 1)
    body = _submit(api, [{"cin": 4, "score": 7}], headers=SNCO).json()
    assert body["flight_scores"]["A"] == {"total": 3.0, "present_count": 1, "awol_count": 1}
    assert "Unassigned" not in body["flight_scores"]


def test_a_cadet_who_changes_flight_stays_in_the_old_one_on_old_sheets(api, db, squadron):
    sid = _submit(api, [{"cin": 1, "score": 8}]).json()["id"]
    db.get(Cadet, 1).flight = "B"
    db.commit()
    flights = {f["flight"]: f for f in api.get(f"/inspections/sheets/{sid}", headers=STAFF).json()["flights"]}
    assert set(flights) == {"A"} and 1 in {c["cin"] for c in flights["A"]["cadets"]}


def test_second_submitter_merges_and_wins_on_overlap(api, db, squadron):
    first = _submit(api, [{"cin": 1, "score": 4}, {"cin": 3, "score": 6}]).json()
    second = _submit(api, [{"cin": 1, "score": 9}, {"cin": 4, "score": 7}], headers=SNCO).json()
    assert first["id"] == second["id"]
    assert db.query(InspectionSheet).count() == 1

    sheet = db.get(InspectionSheet, first["id"])
    db.refresh(sheet)
    marks = {m["cin"]: m for m in sheet.data["marks"]}
    assert marks[1]["score"] == 9 and marks[3]["score"] == 6 and marks[4]["score"] == 7
    assert sheet.submitted_by == "staff@317atc.co.uk, snco@317atc.co.uk"
    # Only the flights this submitter touched are reported back.
    assert second["awol"] == []
    assert set(second["flight_scores"]) == {"A", "B"}

    # The first inspector submitting again moves to the end, not duplicated.
    _submit(api, [{"cin": 3, "score": 6}])
    db.refresh(sheet)
    assert sheet.submitted_by == "snco@317atc.co.uk, staff@317atc.co.uk"


def test_a_later_real_mark_replaces_an_auto_awol(api, db, squadron):
    _submit(api, [{"cin": 1, "score": 5}], date="2026-04-01")
    body = _submit(api, [{"cin": 3, "score": 8}], date="2026-04-01").json()
    sheet = db.get(InspectionSheet, body["id"])
    db.refresh(sheet)
    marks = {m["cin"]: m for m in sheet.data["marks"]}
    assert marks[3]["awol"] is False and "auto" not in marks[3]
    assert body["awol"] == [2]


def test_submit_for_unknown_cadets_does_not_crash(api):
    body = _submit(api, [{"cin": 999, "score": 3}]).json()
    assert body["flight_scores"] == {"Unassigned": {"total": 3.0, "present_count": 1, "awol_count": 0}}


@pytest.mark.parametrize("bad", [
    {"date": "2026-03-04"},
    {"date": "2026-03-04", "marks": [{"score": 3}]},
    {"date": "2026-03-04", "marks": [{"cin": "abc"}]},
    {"marks": []},
])
def test_submit_validation(api, bad):
    assert api.post("/inspections", json=bad, headers=STAFF).status_code == 422


# ── history ───────────────────────────────────────────────────────────────────

def test_history_includes_banned_cadets(api, db, squadron):
    db.add(Cadet(cin=5, first_name="Eve", last_name="Ent", flight="A", banned=True))
    db.commit()
    _submit(api, [{"cin": 1, "score": 8}, {"cin": 5, "score": 6}], date="2026-03-04")
    rows = {r["cin"]: r for r in api.get("/inspections/history", headers=STAFF).json()["cadets"]}
    assert (rows[5]["last_name"], rows[5]["score_avg"], rows[5]["attendance_avg"]) == ("Ent", 6.0, 100.0)


def test_history_ranks_and_averages(api, squadron):
    _submit(api, [{"cin": 1, "score": 8}, {"cin": 3, "score": 6}, {"cin": 4, "score": 8}], date="2026-03-04")
    _submit(api, [{"cin": 1, "score": 6}, {"cin": 3, "absent": True}, {"cin": 4, "score": 8}], date="2026-03-11")

    body = api.get("/inspections/history", headers=STAFF).json()
    assert body["inspection_count"] == 2 and body["dates"] == ["2026-03-04", "2026-03-11"]
    rows = {r["cin"]: r for r in body["cadets"]}

    assert (rows[1]["attendance_avg"], rows[1]["score_avg"], rows[1]["overall"]) == (100.0, 7.0, 7.0)
    assert (rows[4]["attendance_avg"], rows[4]["score_avg"], rows[4]["overall"]) == (100.0, 8.0, 8.0)
    assert (rows[3]["attendance_avg"], rows[3]["score_avg"]) == (50.0, 6.0)
    assert rows[3]["timeline"][1]["awol"] is True

    assert rows[4]["overall_rank"] == 1 and rows[4]["overall_rank_label"] == "1st"
    assert rows[1]["overall_rank"] == 2
    # Amy and Dee both attended every night: shared attendance rank.
    assert rows[1]["attendance_rank"] == rows[4]["attendance_rank"] == 1


def test_history_window_ranks_only_the_recent_sheets(api, db, squadron):
    today = datetime.now().replace(hour=19, minute=0, second=0, microsecond=0)
    for when, score in ((today - timedelta(days=400), 2), (today - timedelta(days=10), 9)):
        db.add(InspectionSheet(date=when, submitted_at=when, data={"marks": [{"cin": 1, "score": score}]}))
    db.commit()

    everything = api.get("/inspections/history", headers=STAFF).json()
    assert everything["inspection_count"] == 2 and everything["since"] is None
    recent = api.get("/inspections/history?days=365", headers=STAFF).json()
    assert recent["inspection_count"] == 1
    assert recent["since"] == (today - timedelta(days=365)).date().isoformat()
    amy = next(r for r in recent["cadets"] if r["cin"] == 1)
    assert amy["score_avg"] == 9.0 and len(amy["timeline"]) == 1


def test_a_sheet_on_the_window_s_first_day_counts(api, db, squadron):
    # The window starts at midnight, so that day's evening inspection is in.
    first_day = (datetime.now() - timedelta(days=7)).replace(hour=19, minute=30, second=0, microsecond=0)
    db.add(InspectionSheet(date=first_day, submitted_at=first_day, data={"marks": [{"cin": 1, "score": 5}]}))
    db.commit()
    assert api.get("/inspections/history?days=7", headers=STAFF).json()["inspection_count"] == 1


@pytest.mark.parametrize("days", [0, -1, 5000, "year"])
def test_history_window_is_validated(api, days):
    assert api.get(f"/inspections/history?days={days}", headers=STAFF).status_code == 422


def test_history_with_no_sheets(api, squadron):
    body = api.get("/inspections/history", headers=STAFF).json()
    assert body["inspection_count"] == 0
    assert all(r["timeline"] == [] and r["overall_rank"] == 1 for r in body["cadets"])


def test_history_tolerates_legacy_sheets(api, db, squadron):
    db.add(InspectionSheet(date=datetime(2025, 1, 1), submitted_at=datetime(2025, 1, 1),
                           data={"marks": [{"score": 3}, {"cin": 1, "score": 4}]}))
    db.add(InspectionSheet(date=datetime(2025, 1, 2), submitted_at=datetime(2025, 1, 2), data={}))
    db.commit()
    rows = {r["cin"]: r for r in api.get("/inspections/history", headers=STAFF).json()["cadets"]}
    assert rows[1]["timeline"][0]["uniform"] == "blues"


# ── comment quick-pick ────────────────────────────────────────────────────────

def _c(region, text, type="fault"):
    return {"region": region, "type": type, "text": text}


def test_comment_suggestions_merge_spellings_and_rank_by_use(api, db, squadron):
    _submit(api, [
        {"cin": 1, "comments": [_c("Shoes", "Uppers"), _c("Trousers", "Press")]},
        {"cin": 3, "comments": [_c("Shoes", "uppers "), _c("Shoes", "Uppers", "positive")]},
    ])
    _submit(api, [{"cin": 4, "comments": [_c("Shoes", "Uppers"), _c("Hair / Face", "Wispy hair ✂")]}],
            date="2026-03-11")
    got = api.get("/inspections/comments", headers=SNCO).json()
    assert got[0] == {"region": "Shoes", "type": "fault", "text": "Uppers", "count": 3}
    # The same words as praise, or on another region, stay their own entry.
    assert {"region": "Shoes", "type": "positive", "text": "Uppers", "count": 1} in got
    assert {"region": "Hair / Face", "type": "fault", "text": "Wispy hair ✂", "count": 1} in got
    assert len(got) == 4


def test_comment_suggestions_are_only_for_the_uniform_asked_for(api, db, squadron):
    _submit(api, [{"cin": 1, "comments": [_c("Trousers", "Press")]}])  # Blues by default
    _submit(api, [{"cin": 1, "comments": [_c("Trousers", "Pockets undone")]}],
            date="2026-03-11", uniform="mtp")
    texts = lambda q: [s["text"] for s in api.get(f"/inspections/comments{q}", headers=STAFF).json()]  # noqa: E731
    assert texts("") == ["Press"]
    assert texts("?uniform=blues") == ["Press"]
    assert texts("?uniform=mtp") == ["Pockets undone"]
    assert api.get("/inspections/comments?uniform=tracksuit", headers=STAFF).status_code == 422


def test_comment_suggestions_tolerate_empty_and_legacy_sheets(api, db):
    assert api.get("/inspections/comments", headers=STAFF).json() == []
    db.add(InspectionSheet(date=datetime(2025, 1, 1), submitted_at=datetime(2025, 1, 1), data={
        "marks": [{"cin": 1}, {"cin": 2, "comments": None},
                  {"cin": 3, "comments": [_c("Shoes", "  "), {"text": "no region"}, _c("Shoes", None)]}],
    }))
    db.add(InspectionSheet(date=datetime(2025, 1, 2), submitted_at=datetime(2025, 1, 2), data={}))
    db.commit()
    assert api.get("/inspections/comments", headers=STAFF).json() == []


def test_comment_suggestions_merge_typos_punctuation_and_word_order(api, db, squadron):
    _submit(api, [
        {"cin": 1, "comments": [_c("Beret / Headdress", "Beret not shaped"),
                                _c("Shoes", "Toecaps scuffed")]},
        {"cin": 3, "comments": [_c("Beret / Headdress", "Beret not shapped."),
                                _c("Shoes", "scuffed toecaps")]},
        {"cin": 4, "comments": [_c("Beret / Headdress", "Beret not shaped"),
                                _c("Shoes", "Dull")]},
    ])
    got = api.get("/inspections/comments", headers=SNCO).json()
    assert got == [
        {"region": "Beret / Headdress", "type": "fault", "text": "Beret not shaped", "count": 3},
        # A tie on use: the alphabetically first spelling leads.
        {"region": "Shoes", "type": "fault", "text": "scuffed toecaps", "count": 2},
        {"region": "Shoes", "type": "fault", "text": "Dull", "count": 1},
    ]


# ── tidying the comment list ──────────────────────────────────────────────────

@pytest.fixture
def messy(api, squadron):
    _submit(api, [
        {"cin": 1, "comments": [_c("Beret / Headdress", "Beret not shaped"),
                                _c("Shoes", "Shoes not polished")]},
        {"cin": 3, "comments": [_c("Beret / Headdress", "beret not shapped"),
                                _c("Shoes", "Shoes unpolished"), _c("Shoes", "Shoes dull")]},
    ])
    _submit(api, [{"cin": 1, "comments": [_c("Beret / Headdress", "Beret not shaped"),
                                          _c("Beret / Headdress", "Beret badly shaped"),
                                          _c("Shoes", "Shoes not polished", "positive")]}],
            date="2026-03-11")
    # An MTP night with the same typo is left alone by a Blues tidy.
    _submit(api, [{"cin": 1, "comments": [_c("Beret / Headdress", "beret not shapped")]}],
            date="2026-03-18", uniform="mtp")


def _tidy(api, **body):
    res = api.post("/inspections/comments/tidy", json=body, headers=STAFF)
    assert res.status_code == 200, res.text
    return res.json()


def _ai_says(monkeypatch, reply, seen=None):
    def fake(prompt, system, **kw):
        if seen is not None:
            seen["prompt"] = prompt
        return reply, "fake-model"
    monkeypatch.setattr(insp, "generate", fake)


def test_tidy_without_ai_suggests_the_typo_merges_only(api, messy, monkeypatch):
    def never(*a, **k):
        raise AssertionError("the AI is asked only when ai is set")
    monkeypatch.setattr(insp, "generate", never)

    assert _tidy(api) == {"suggestions": [
        {"region": "Beret / Headdress", "type": "fault", "into": "Beret not shaped",
         "merge": ["beret not shapped"], "count": 3, "source": "rules"},
    ], "model": None, "ai_error": None}


def test_tidy_with_ai_adds_same_meaning_groups(api, messy, monkeypatch):
    seen = {}
    listing = {}

    def fake(prompt, system, **kw):
        seen["prompt"] = prompt
        # Pick the ids out of the listing, as the model would.
        for line in prompt.splitlines():
            if ". [" in line:
                i, rest = line.split(". [", 1)
                listing[rest] = int(i)
        ids = lambda *t: [listing[x] for x in t]  # noqa: E731
        beret = ids("Beret / Headdress · fault] Beret not shaped", "Beret / Headdress · fault] Beret badly shaped")
        shoes = ids("Shoes · fault] Shoes not polished", "Shoes · fault] Shoes unpolished")
        groups = [{"ids": beret, "into": beret[1]}, {"ids": shoes}]
        return "Sure! " + json.dumps({"groups": groups}), "fake-model"

    monkeypatch.setattr(insp, "generate", fake)
    got = _tidy(api, ai=True)
    # The model sees each list entry once: the typo is already folded in.
    assert "shapped" not in seen["prompt"]
    assert "[Shoes · positive] Shoes not polished" in seen["prompt"]
    assert got["model"] == "fake-model" and got["ai_error"] is None
    assert got["suggestions"] == [
        # The wording the model chose leads, and the typo goes with its group.
        {"region": "Beret / Headdress", "type": "fault", "into": "Beret badly shaped",
         "merge": ["Beret not shaped", "beret not shapped"], "count": 4, "source": "ai"},
        # No "into" given: the most used wording (a tie, so alphabetical) leads.
        {"region": "Shoes", "type": "fault", "into": "Shoes not polished",
         "merge": ["Shoes unpolished"], "count": 2, "source": "ai"},
    ]


@pytest.mark.parametrize("reply", [
    # Groups across regions or types, unknown ids, single members and reused
    # ids are all dropped rather than trusted.
    '{"groups": [{"ids": [0, 99]}, {"ids": [1]}, {"ids": "1,2"}, "junk"]}',
    '{"groups": []}',
])
def test_tidy_ignores_ai_groups_that_stray(api, messy, monkeypatch, reply):
    _ai_says(monkeypatch, reply)
    got = _tidy(api, ai=True)
    assert [s["source"] for s in got["suggestions"]] == ["rules"]
    assert got["ai_error"] is None


def test_tidy_rejects_an_ai_group_spanning_two_regions(api, messy, monkeypatch):
    # 0 and the last id are always different regions (the listing is sorted).
    _ai_says(monkeypatch, '{"groups": [{"ids": [0, 4]}, {"ids": [0, 1]}]}')
    got = _tidy(api, ai=True)
    ai = [s for s in got["suggestions"] if s["source"] == "ai"]
    # [0, 4] spans regions so is dropped; [0, 1] (both beret faults) is kept.
    assert len(ai) == 1 and ai[0]["region"] == "Beret / Headdress"


@pytest.mark.parametrize("failure,message", [
    (RuntimeError("every model in the chain failed"), "every model in the chain failed"),
    ("I think they're all different.", "couldn't be read"),
    ('{"groups": "none"}', "couldn't be read"),
    ("[1, 2]", "couldn't be read"),
])
def test_tidy_falls_back_to_the_rules_when_the_ai_fails(api, messy, monkeypatch, failure, message):
    if isinstance(failure, Exception):
        def down(*a, **k):
            raise failure
        monkeypatch.setattr(insp, "generate", down)
    else:
        _ai_says(monkeypatch, failure)
    got = _tidy(api, ai=True)
    assert [s["source"] for s in got["suggestions"]] == ["rules"]
    assert message in got["ai_error"]


def test_tidy_with_nothing_to_tidy(api, squadron, monkeypatch):
    def never(*a, **k):
        raise AssertionError("one comment or none needs no AI")
    monkeypatch.setattr(insp, "generate", never)
    assert _tidy(api, ai=True) == {"suggestions": [], "model": None, "ai_error": None}
    _submit(api, [{"cin": 1, "comments": [_c("Shoes", "Dull")]}])
    assert _tidy(api, ai=True)["suggestions"] == []


def test_tidy_rejects_an_unknown_uniform(api):
    assert api.post("/inspections/comments/tidy", json={"uniform": "kilt"}, headers=STAFF).status_code == 422


def _merge(api, merges, uniform="blues"):
    return api.post("/inspections/comments/merge", json={"uniform": uniform, "merges": merges}, headers=STAFF)


def _list(api, q="", region="Beret / Headdress"):
    return [(s["text"], s["count"]) for s in api.get(f"/inspections/comments{q}", headers=STAFF).json()
            if s["region"] == region]


def _sheet_texts(db):
    """Every comment text on every saved sheet, in order."""
    return [c["text"] for (data,) in db.query(InspectionSheet.data).order_by(InspectionSheet.id)
            for m in data.get("marks", []) for c in m.get("comments") or []]


def test_merge_changes_the_list_but_never_a_saved_sheet(api, db, messy):
    before = db.query(InspectionSheet.data).order_by(InspectionSheet.id).all()
    texts_before = _sheet_texts(db)
    res = _merge(api, [
        {"region": "Beret / Headdress", "type": "fault", "into": "Beret not shaped",
         "merge": ["beret not shapped", "Beret badly shaped"]},
    ])
    assert res.status_code == 200
    assert res.json()["saved"] == 2
    # The quick-pick list offers one comment, MTP's list is untouched.
    assert _list(api) == [("Beret not shaped", 4)]
    assert _list(api, "?uniform=mtp") == [("beret not shapped", 1)]
    # Completed inspections keep exactly what was typed on the night.
    db.expire_all()
    assert db.query(InspectionSheet.data).order_by(InspectionSheet.id).all() == before
    assert _sheet_texts(db) == texts_before
    assert "beret not shapped" in texts_before and "Beret badly shaped" in texts_before


def test_merge_only_touches_the_region_and_type_named(api, messy):
    # "Shoes not polished" is also a positive; only the fault is merged.
    res = _merge(api, [{"region": "Shoes", "type": "fault", "into": "Shoes unpolished",
                        "merge": ["Shoes not polished"]}])
    assert res.json()["saved"] == 1
    got = api.get("/inspections/comments", headers=STAFF).json()
    assert {"region": "Shoes", "type": "positive", "text": "Shoes not polished", "count": 1} in got
    assert {"region": "Shoes", "type": "fault", "text": "Shoes unpolished", "count": 2} in got


def test_merge_matches_case_and_punctuation_and_tidies_the_kept_wording(api, messy):
    res = _merge(api, [{"region": "Beret / Headdress", "type": "fault", "into": "  Beret not shaped ",
                        "merge": ["BERET NOT SHAPPED!"]}])
    assert res.json()["saved"] == 1
    assert _list(api) == [("Beret not shaped", 3), ("Beret badly shaped", 1)]


def test_a_merge_applies_to_sheets_submitted_afterwards(api, messy):
    _merge(api, [{"region": "Shoes", "type": "fault", "into": "Shoes dull", "merge": ["Shoes unpolished"]}])
    _submit(api, [{"cin": 1, "comments": [_c("Shoes", "shoes unpolished!")]}], date="2026-03-25")
    # dull (1) + unpolished (1) on the old sheet, and tonight's mistyped one.
    assert ("Shoes dull", 3) in _list(api, region="Shoes")


def test_merging_again_saves_nothing_new(api, messy):
    body = [{"region": "Shoes", "type": "fault", "into": "Shoes dull", "merge": ["Shoes unpolished"]}]
    assert _merge(api, body).json()["saved"] == 1
    # Another phone sent the same merge: not an error, just nothing left to do.
    assert _merge(api, body).json()["saved"] == 0
    assert _tidy(api)["suggestions"][0]["region"] == "Beret / Headdress"


def test_a_merged_comment_is_not_suggested_again(api, messy):
    _merge(api, [{"region": "Beret / Headdress", "type": "fault", "into": "Beret not shaped",
                  "merge": ["beret not shapped"]}])
    assert _tidy(api)["suggestions"] == []


def test_merging_into_a_wording_that_was_itself_merged_follows_it(api, messy):
    _merge(api, [{"region": "Shoes", "type": "fault", "into": "Shoes dull", "merge": ["Shoes unpolished"]}])
    _merge(api, [{"region": "Shoes", "type": "fault", "into": "Shoes dirty", "merge": ["Shoes dull"]}])
    # "Shoes unpolished" follows "Shoes dull" to its new wording rather than chaining.
    # (the two "Shoes not polished" are a fault and a positive)
    assert _list(api, region="Shoes")[0] == ("Shoes dirty", 2)
    assert ("Shoes unpolished", 1) not in _list(api, region="Shoes")


def test_merge_on_an_empty_database(api):
    res = _merge(api, [{"region": "Shoes", "type": "fault", "into": "Dull", "merge": ["dul"]}])
    assert res.status_code == 200 and res.json()["saved"] == 1
    assert api.get("/inspections/comments", headers=STAFF).json() == []


def test_merge_refuses_a_text_sent_to_two_wordings(api, messy):
    res = _merge(api, [
        {"region": "Shoes", "type": "fault", "into": "Shoes dull", "merge": ["Shoes unpolished"]},
        {"region": "Shoes", "type": "fault", "into": "Shoes not polished", "merge": ["shoes unpolished"]},
    ])
    assert res.status_code == 400 and "two merges" in res.json()["detail"]


@pytest.mark.parametrize("merges", [
    [],
    [{"region": "Shoes", "type": "fault", "into": "  ", "merge": ["x"]}],
    [{"region": "Shoes", "type": "fault", "into": "Dull", "merge": []}],
    [{"region": "", "type": "fault", "into": "Dull", "merge": ["x"]}],
    [{"region": "Shoes", "type": "praise", "into": "Dull", "merge": ["x"]}],
])
def test_merge_validation(api, merges):
    assert _merge(api, merges).status_code == 422


def test_merge_tolerates_legacy_sheets(api, db):
    db.add(InspectionSheet(date=datetime(2025, 1, 1), submitted_at=datetime(2025, 1, 1), data={
        "marks": [{"cin": 1}, {"cin": 2, "comments": None},
                  {"cin": 3, "comments": [_c("Shoes", None), _c("Shoes", "dul")]}],
    }))
    db.add(InspectionSheet(date=datetime(2025, 1, 2), submitted_at=datetime(2025, 1, 2), data={}))
    db.commit()
    res = _merge(api, [{"region": "Shoes", "type": "fault", "into": "Dull", "merge": ["dul"]}])
    assert res.status_code == 200
    assert _list(api, region="Shoes") == [("Dull", 1)]
    assert _sheet_texts(db) == [None, "dul"]


# ── sheets ────────────────────────────────────────────────────────────────────

def test_sheets_list_detail_pdf_delete(api, squadron):
    sid = _submit(api, [
        {"cin": 1, "score": 8, "comments": [{"type": "fault", "region": "Shoes", "text": "dull"},
                                            {"type": "positive", "region": "Beret", "text": "sharp"}]},
        {"cin": 3, "absent": True},
        {"cin": 4, "score": 6},
    ]).json()["id"]

    listing = api.get("/inspections/sheets", headers=STAFF).json()
    assert listing == [{**listing[0], "id": sid, "date": "2026-03-04", "cadet_count": 4, "present": 2,
                        "uniform": "blues"}]

    detail = api.get(f"/inspections/sheets/{sid}", headers=STAFF).json()
    flights = {f["flight"]: f for f in detail["flights"]}
    assert [f["flight"] for f in detail["flights"]] == ["A", "B"]
    a = flights["A"]
    assert (a["present"], a["awol"], a["penalty"], a["average"], a["total"]) == (1, 1, 5, 8.0, 3.0)
    assert [c["last_name"] for c in a["cadets"]] == ["Able", "Baker", "Cole"]
    amy = a["cadets"][0]
    assert amy["faults"] == [{"region": "Shoes", "text": "dull"}]
    assert amy["positives"] == [{"region": "Beret", "text": "sharp"}]

    pdf = api.get(f"/inspections/sheets/{sid}/pdf", headers=STAFF)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert "inspection-2026-03-04.pdf" in pdf.headers["content-disposition"]

    assert api.delete(f"/inspections/sheets/{sid}", headers=STAFF).json() == {"deleted": sid}
    for method in ("get",):
        assert getattr(api, method)(f"/inspections/sheets/{sid}", headers=STAFF).status_code == 404
    assert api.get(f"/inspections/sheets/{sid}/pdf", headers=STAFF).status_code == 404
    assert api.delete(f"/inspections/sheets/{sid}", headers=STAFF).status_code == 404


def test_mtp_pdf_and_unknown_cadet_in_detail(api, db):
    db.add(InspectionSheet(date=datetime(2026, 1, 1), submitted_at=datetime(2026, 1, 1),
                           data={"uniform": "mtp", "marks": [{"cin": 77, "score": 2}]}))
    db.commit()
    detail = api.get("/inspections/sheets/1", headers=STAFF).json()
    cadet = detail["flights"][0]["cadets"][0]
    assert detail["flights"][0]["flight"] == "Unassigned"
    assert (cadet["first_name"], cadet["last_name"]) == ("77", "Cadet Left")
    assert api.get("/inspections/sheets/1/pdf", headers=STAFF).content.startswith(b"%PDF")


def test_flight_order_puts_ncos_first_and_unknowns_last():
    flights = ["Unassigned", "C", "NCO", "A", "Zulu", "B"]
    assert sorted(flights, key=insp._flight_order) == ["NCO", "A", "B", "C", "Unassigned", "Zulu"]


# ── AI analysis ───────────────────────────────────────────────────────────────

def test_analyse_builds_a_prompt_from_recurring_faults(api, squadron, monkeypatch):
    seen = {}

    def fake_generate(prompt, system, **kw):
        seen["prompt"] = prompt
        return "Looks good", "fake-model"

    monkeypatch.setattr(insp, "generate", fake_generate)
    fault = {"type": "fault", "region": "Shoes", "text": " Dull "}
    _submit(api, [{"cin": 1, "score": 6, "comments": [fault]}], date="2026-03-04")
    _submit(api, [{"cin": 1, "score": None, "comments": [{**fault, "text": "dull"}]}], date="2026-03-11")
    _submit(api, [{"cin": 1, "absent": True}], date="2026-03-18")

    res = api.post("/inspections/analyse", json={"cin": 1}, headers=STAFF).json()
    assert res == {"cin": 1, "model": "fake-model", "analysis": "Looks good"}
    prompt = seen["prompt"]
    assert "Cpl Amy Able" in prompt
    assert "6.0, ?, -" in prompt or "6, ?, -" in prompt
    # Faults are normalised so the same note counts as recurring.
    assert '"dull" (×2)' in prompt
    assert "Positive notes logged:\n- None logged" in prompt


def test_analyse_errors(api, squadron, monkeypatch):
    assert api.post("/inspections/analyse", json={"cin": 99}, headers=STAFF).status_code == 404
    res = api.post("/inspections/analyse", json={"cin": 1}, headers=STAFF)
    assert res.status_code == 404 and "No inspection history" in res.json()["detail"]

    def down(*a, **k):
        raise RuntimeError("all providers down")

    monkeypatch.setattr(insp, "generate", down)
    _submit(api, [{"cin": 1, "score": 5}])
    res = api.post("/inspections/analyse", json={"cin": 1}, headers=STAFF)
    assert res.status_code == 503 and "providers down" in res.json()["detail"]
