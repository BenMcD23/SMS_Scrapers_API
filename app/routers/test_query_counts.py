"""Pages that used to run a query per row. The database is a network hop away in
production, so each extra query is a few milliseconds on the page."""

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import event

from database.models import (
    Cadet,
    CadetAttendance,
    CadetMedical,
    ProgrammeDraft,
    ProgrammeDraftNight,
    ProgrammeNight,
    ProgrammeSession,
    ProgrammeSlot,
)

TODAY = date.today()
NOW = datetime(2026, 1, 1)


@pytest.fixture
def queries(engine):
    seen = []
    event.listen(engine, "before_cursor_execute", lambda conn, cur, sql, *_: seen.append(sql))
    return seen


def _count(api, queries, path) -> int:
    queries.clear()
    r = api.get(path, headers=api.as_("staff"))
    assert r.status_code == 200, r.text
    return len(queries)


def _add_nights(db, start: int, n: int):
    for i in range(start, start + n):
        night = ProgrammeNight(date=TODAY - timedelta(days=7 * (i + 1)), imported_at=NOW)
        night.sessions.append(ProgrammeSession(
            flight="A", period=1, activity="Drill", category="drill", raw="Drill"))
        db.add(night)
        # Only a night with a register has its sessions read.
        db.add(CadetAttendance(cadet_id=1, status="Present Correctly Dressed",
                               date=datetime.combine(night.date, datetime.min.time())))
    db.commit()


def _add_draft(db, start: int, n: int):
    draft = ProgrammeDraft(month=f"2030-{start + 1:02d}", created_at=NOW, updated_at=NOW)
    for i in range(n):
        night = ProgrammeDraftNight(date=date(2030, start + 1, i + 1))
        night.slots.append(ProgrammeSlot(period=1, flights=["A"], title="Drill", category="drill"))
        draft.nights.append(night)
    db.add(draft)
    db.commit()


def _add_medical(db, start: int, n: int):
    for i in range(start, start + n):
        db.add(Cadet(cin=100 + i, first_name="A", last_name=f"B{i}"))
        db.flush()
        db.add(CadetMedical(cadet_id=100 + i, allergy_name="Nuts"))
    db.commit()


@pytest.mark.parametrize("path,add", [
    ("/programme/stats", _add_nights),
    ("/programme/cadets/1", _add_nights),
    ("/programme-builder/months", _add_draft),
    ("/cadets/audit/medical", _add_medical),
])
def test_more_rows_do_not_mean_more_queries(api, db, queries, path, add):
    db.add(Cadet(cin=1, first_name="Zoë", last_name="Jones", flight="A"))
    db.commit()
    add(db, 0, 2)
    few = _count(api, queries, path)
    add(db, 2, 6)
    assert _count(api, queries, path) == few


def test_the_badge_catalogue_counts_every_category_at_once(api, queries):
    api.get("/catalogue/badges", headers=api.as_("staff"))  # seeds the lists
    assert _count(api, queries, "/catalogue/badges") <= 6
