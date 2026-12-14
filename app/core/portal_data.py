"""Turns the raw Volunteer Portal JSON in Cadet_Portal_Data into the records the
squadron's normal tables hold: flights, join date, classification dates and
the classification exams that tick theory lessons.

The portal's shapes are undocumented, so every parser here is defensive: an
unexpected shape gives an empty result, never an exception. Field names follow
what the portal returned in the first real syncs.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from core.theory_lessons import THEORY_LESSON_BY_KEY, THEORY_LESSONS

# The portal writes "no date" as .NET's DateTime.MinValue.
_NO_DATE = "0001-01-01"


def _day(value) -> date | None:
    """A date from a portal timestamp ("2025-07-16T00:00:00"), or None."""
    if not isinstance(value, str) or not value.strip() or value.startswith(_NO_DATE):
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _text(row: dict, *keys) -> str | None:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return None


def _rows(value) -> list[dict]:
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def flights(raw) -> list[dict]:
    """Every flight and simulator session, newest first. The portal groups them
    under "powered" and "gliding", then by category (AEF, VGS, PTT, ...)."""
    raw = raw if isinstance(raw, dict) else {}
    out = []
    for group_key in ("powered", "gliding"):
        for group in _rows(raw.get(group_key)):
            for e in _rows(group.get("entries")):
                when = _day(e.get("date"))
                if not when:
                    continue
                category = _text(e, "aefCategory") or _text(group, "groupName")
                powered = e.get("isPowered")
                activity = (
                    "simulator" if (category or "").upper() == "PTT"
                    else ("powered" if powered else "gliding") if isinstance(powered, bool)
                    else group_key
                )
                minutes = e.get("durationMinutes")
                out.append({
                    "date": when,
                    "activity": activity,
                    "aircraft": _text(e, "type"),
                    "category": category,
                    "duty": _text(e, "duty"),
                    "sortie": _text(e, "sortie"),
                    "unit": _text(e, "flyingUnit"),
                    # A simulator session is logged with 0 minutes; that means unknown.
                    "minutes": round(minutes) if isinstance(minutes, (int, float)) and minutes > 0 else None,
                })
    return sorted(out, key=lambda f: f["date"], reverse=True)


CLASSIFICATION_STAGES = (
    ("First Class Cadet", "firstClassPart3Passed"),
    ("Leading Cadet", "leadingCadetPassed"),
    ("Senior Cadet", "seniorCadetPassed"),
    ("Master Air Cadet", "masterAirCadetPassed"),
)


def classification_dates(raw) -> dict[str, str]:
    """{classification: ISO date passed} for each one the cadet has passed."""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for name, key in CLASSIFICATION_STAGES:
        when = _day(raw.get(key))
        if when:
            out[name] = when.isoformat()
    return out


def joined_on(raw) -> date | None:
    """When they joined their current squadron: the start of the open primary
    unit (falling back to any open unit)."""
    units = [u for u in _rows(raw) if _day(u.get("startDate")) and not _day(u.get("endDate"))]
    primary = [u for u in units if u.get("isPrimaryUnit") is True] or units
    starts = [_day(u.get("startDate")) for u in primary]
    return max(starts) if starts else None


# ── Exam results → theory lessons ─────────────────────────────────────────────
# Portal course names → theory lesson keys (core/theory_lessons). Results are
# named for the exam ("Rocketry Exam", "Leading Cadet/CCF Part 2 Principles of
# Flight Exam"), so match on a distinctive phrase; most specific first, since
# "navigation" alone appears in three subjects.
EXAM_LESSON_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("pilot navigation", "acp_32_4"),
    ("air navigation", "acp_32_3"),
    ("navigation on land", "acp_32_2"),
    ("basic navigation", "acp_32_2"),
    ("principles of flight", "acp_33_2"),
    ("piston engine", "acp_33_3"),
    ("jet engine", "jet_engine_propulsion"),
    ("airframe", "acp_33_4"),
    ("aircraft handling", "acp_34_3"),
    ("air power", "air_power"),
    ("military aircraft", "military_aircraft"),
    ("rocketry", "rocketry"),
    ("airmanship", "acp_34_2"),
    ("radio and radar", "acp_35_3"),
    ("satellite", "acp_35_4"),
)


def exam_lesson_key(course: str) -> str | None:
    name = course.lower()
    for phrase, key in EXAM_LESSON_KEYWORDS:
        if phrase in name:
            return key
    return None


def completed_theory(raw_exams) -> dict[str, datetime]:
    """{lesson_key: earliest pass} for each passed portal exam we can map.
    Result status 2 is a pass, 1 is in progress (as the RAFAC Dashy extension reads it)."""
    raw = raw_exams if isinstance(raw_exams, dict) else {}
    out: dict[str, datetime] = {}
    for r in _rows(raw.get("results")):
        key = exam_lesson_key(_text(r, "courseName") or "")
        when = _day(r.get("updatedDate"))
        if r.get("status") == 2 and key in THEORY_LESSON_BY_KEY and when:
            at = datetime(when.year, when.month, when.day)
            out[key] = min(out.get(key, at), at)
    return out


# ponytail: status 3 as a fail is a guess; only 1 (in progress) and 2 (pass) have
# been seen in real syncs. Correct it once a real failed result turns up.
_FAILED = 3


def exam_states(raw_exams) -> dict[str, str]:
    """{lesson_key: "failed" | "enrolled"} for exams not yet passed, for the
    Training board's exam box. A fail needs a resit, so it outranks an
    enrolment; an in-progress result counts as enrolled. Passes are left to
    completed_theory, which already makes them theory progress."""
    raw = raw_exams if isinstance(raw_exams, dict) else {}
    passed, out = set(), {}
    for r in _rows(raw.get("results")):
        key = exam_lesson_key(_text(r, "courseName") or "")
        if key not in THEORY_LESSON_BY_KEY:
            continue
        if r.get("status") == 2:
            passed.add(key)
        elif r.get("status") == _FAILED:
            out[key] = "failed"
        elif r.get("status") == 1:
            out.setdefault(key, "enrolled")
    for e in _rows(raw.get("enrolments")):
        key = exam_lesson_key(_text(e, "courseName") or "")
        if key in THEORY_LESSON_BY_KEY and e.get("enrolled") is True:
            out.setdefault(key, "enrolled")
    return {k: v for k, v in out.items() if k not in passed}


def exams_to_remind(raw_exams, today: date, cooloff_days: int) -> list[str]:
    """Lesson keys of the exams a cadet has been assigned and should be nudged
    to sit, in lesson order.

    Assigned is an enrolment on the portal, or a result still in progress. Never
    nudged: a passed exam, an exam nobody assigned (a fail with no enrolment on
    it is not a resit), and a resit whose cooling-off hasn't ended, counted
    from the last fail. A fail with no date can't be timed, so it counts as
    failed today rather than risk emailing too early."""
    raw = raw_exams if isinstance(raw_exams, dict) else {}
    assigned, passed, failed_on = set(), set(), {}
    for r in _rows(raw.get("results")):
        key = exam_lesson_key(_text(r, "courseName") or "")
        if key not in THEORY_LESSON_BY_KEY:
            continue
        if r.get("status") == 2:
            passed.add(key)
        elif r.get("status") == 1:
            assigned.add(key)
        elif r.get("status") == _FAILED:
            failed_on[key] = max(failed_on.get(key, date.min), _day(r.get("updatedDate")) or today)
    for e in _rows(raw.get("enrolments")):
        key = exam_lesson_key(_text(e, "courseName") or "")
        if key in THEORY_LESSON_BY_KEY and e.get("enrolled") is True:
            assigned.add(key)
    cooloff = timedelta(days=cooloff_days)
    due = {k for k in assigned - passed if k not in failed_on or failed_on[k] + cooloff <= today}
    return [lesson.key for lesson in THEORY_LESSONS if lesson.key in due]


# ── Fieldcraft lessons ────────────────────────────────────────────────────────
# The portal records each fieldcraft lesson a cadet has done, where Bader only
# has the finished badge. Lessons are identified by the portal's lessonId.

FIELDCRAFT_LEVELS = ("Blue", "Bronze", "Silver", "Gold")


def fieldcraft_lessons(raw) -> dict[int, dict]:
    """{lessonId: lesson} for each fieldcraft lesson the cadet has done, from
    the portal's completions (a list, or {"completions": [...]})."""
    rows = _rows(raw.get("completions") if isinstance(raw, dict) else raw)
    out: dict[int, dict] = {}
    for r in rows:
        lesson_id, level = r.get("lessonId"), _text(r, "badgeLevel")
        if type(lesson_id) is not int or level not in FIELDCRAFT_LEVELS:
            continue
        when = _day(r.get("completedDate"))
        seen = out.get(lesson_id)
        if seen and seen["completed_on"] and (not when or seen["completed_on"] <= when):
            continue  # recorded twice: keep the first time it was done
        out[lesson_id] = {
            "lesson_id": lesson_id,
            "level": level,
            "reference": _text(r, "reference"),
            "title": _text(r, "title") or f"Lesson {lesson_id}",
            "completed_on": when,
            "delivered_by": _text(r, "deliveredBy"),
        }
    return out


def fieldcraft_syllabus(done_by_cadet) -> list[dict]:
    """Each level with its lessons in the portal's order:
    [{"level": "Blue", "lessons": [{lesson_id, reference, title}, ...]}, ...].
    Levels nobody has a lesson in are left out."""
    # ponytail: the syllabus is every lesson a cadet here has done, so a lesson
    # nobody at the unit has had yet isn't listed. If that matters (Silver and
    # Gold), read fieldcraftmanagement/getLessons in the sync instead.
    lessons: dict[int, dict] = {}
    for done in done_by_cadet:
        for lesson_id, ls in done.items():
            lessons.setdefault(lesson_id, {k: ls[k] for k in ("lesson_id", "level", "reference", "title")})
    return [
        {"level": level, "lessons": sorted((ls for ls in lessons.values() if ls["level"] == level),
                                           key=lambda ls: ls["lesson_id"])}
        for level in FIELDCRAFT_LEVELS
        if any(ls["level"] == level for ls in lessons.values())
    ]
