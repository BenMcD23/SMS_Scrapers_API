"""The weekly exam reminder: which assigned exams are worth a nudge
(portal_data.exams_to_remind), and the job that emails cadets about them."""

from datetime import date, datetime, timedelta

import pytest

import core.jobs as jobs
from core import portal_data as pd
from database.models import Cadet, CadetPortalData, CadetTheoryProgress

TODAY = date.today()
COOLOFF = 14


def _iso(days_ago: int) -> str:
    return (TODAY - timedelta(days=days_ago)).isoformat() + "T19:00:00"


def _enrolled(*courses, enrolled=True):
    return [{"courseName": c, "enrolled": enrolled, "dateEnrolled": _iso(30)} for c in courses]


def _result(course, status, days_ago):
    return {"courseName": course, "status": status, "updatedDate": _iso(days_ago)}


def _due(raw):
    return pd.exams_to_remind(raw, TODAY, COOLOFF)


# ── which exams are due a nudge ───────────────────────────────────────────────

def test_an_exam_assigned_and_not_passed_is_due():
    assert _due({"enrolments": _enrolled("Rocketry"), "results": []}) == ["rocketry"]


def test_an_exam_nobody_assigned_is_not_due():
    assert _due({"enrolments": _enrolled("Rocketry", enrolled=False), "results": []}) == []


def test_a_passed_exam_is_not_due_even_if_still_enrolled():
    raw = {"enrolments": _enrolled("Rocketry"), "results": [_result("Rocketry Exam", 2, 5)]}
    assert _due(raw) == []


def test_an_exam_in_progress_counts_as_assigned():
    assert _due({"results": [_result("Principles of Flight Exam", 1, 3)]}) == ["acp_33_2"]


def test_a_resit_still_in_its_cooling_off_is_left_alone():
    raw = {"enrolments": _enrolled("Rocketry"), "results": [_result("Rocketry Exam", 3, COOLOFF - 1)]}
    assert _due(raw) == []


def test_a_resit_is_due_once_the_cooling_off_has_ended():
    # The cooling-off ends on the 14th day: failed exactly 14 days ago is due.
    raw = {"enrolments": _enrolled("Rocketry"), "results": [_result("Rocketry Exam", 3, COOLOFF)]}
    assert _due(raw) == ["rocketry"]


def test_the_latest_fail_sets_the_cooling_off():
    raw = {"enrolments": _enrolled("Rocketry"),
           "results": [_result("Rocketry Exam", 3, 60), _result("Rocketry Exam", 3, 2)]}
    assert _due(raw) == []


def test_a_fail_with_no_date_is_treated_as_recent():
    raw = {"enrolments": _enrolled("Rocketry"), "results": [{"courseName": "Rocketry Exam", "status": 3}]}
    assert _due(raw) == []


def test_a_fail_nobody_has_reassigned_is_not_a_resit():
    assert _due({"enrolments": _enrolled("Rocketry", enrolled=False),
                 "results": [_result("Rocketry Exam", 3, 90)]}) == []


def test_one_exam_cooling_off_does_not_hold_back_another():
    raw = {"enrolments": _enrolled("Rocketry", "Airmanship"), "results": [_result("Rocketry Exam", 3, 1)]}
    assert _due(raw) == ["acp_34_2"]


def test_exams_come_in_lesson_order():
    raw = {"enrolments": _enrolled("Rocketry", "Airmanship", "Principles of Flight")}
    assert _due(raw) == ["acp_33_2", "acp_34_2", "rocketry"]


@pytest.mark.parametrize("raw", [None, "", 3, [], {}, [None, 1], {"enrolments": "x", "results": "y"},
                                 {"enrolments": [None, {"courseName": None}], "results": [3, {"status": 3}]},
                                 {"enrolments": _enrolled("Safeguarding")}])
def test_unexpected_shapes_and_unknown_courses_are_never_due(raw):
    assert _due(raw) == []


# ── the weekly job ────────────────────────────────────────────────────────────

CIN = 5000


def _cadet(db, cin=CIN, email="cadet@example.com", first="Órla", classification=None, banned=False):
    db.add(Cadet(cin=cin, first_name=first, last_name="Ní Bhriain", email=email,
                 classification=classification, banned=banned))
    db.commit()


def _exams(db, raw, cin=CIN, synced=None):
    db.add(CadetPortalData(cadet_id=cin, dataset="exams", data=raw, synced_at=synced or datetime.now()))
    db.commit()


ASSIGNED = {"enrolments": _enrolled("Rocketry", "Airmanship"), "results": []}


def test_a_cadet_is_emailed_about_each_assigned_exam(db, outbox):
    _cadet(db)
    _exams(db, ASSIGNED)
    jobs.exam_reminder()
    [mail] = outbox
    assert mail["to"] == "cadet@example.com"
    assert "Hi Órla" in mail["html"] and "Rocketry" in mail["html"] and "Airmanship" in mail["html"]


def test_it_runs_every_week_until_the_exam_is_passed(db, outbox):
    _cadet(db)
    _exams(db, ASSIGNED)
    jobs.exam_reminder()
    jobs.exam_reminder()
    assert len(outbox) == 2
    row = db.query(CadetPortalData).one()
    row.data = {**ASSIGNED, "results": [_result("Rocketry Exam", 2, 0), _result("Airmanship Exam", 2, 0)]}
    db.commit()
    outbox.clear()
    jobs.exam_reminder()
    assert outbox == []


def test_a_passed_exam_is_left_out_of_the_email(db, outbox):
    _cadet(db)
    _exams(db, {**ASSIGNED, "results": [_result("Rocketry Exam", 2, 1)]})
    jobs.exam_reminder()
    [mail] = outbox
    assert "Airmanship" in mail["html"] and "Rocketry" not in mail["html"]


def test_a_cadet_in_a_resit_cooling_off_is_not_emailed(db, outbox):
    _cadet(db)
    _exams(db, {"enrolments": _enrolled("Rocketry"), "results": [_result("Rocketry Exam", 3, 3)]})
    jobs.exam_reminder()
    assert outbox == []


def test_a_cadet_whose_cooling_off_has_ended_is_emailed(db, outbox):
    _cadet(db)
    _exams(db, {"enrolments": _enrolled("Rocketry"), "results": [_result("Rocketry Exam", 3, 20)]})
    jobs.exam_reminder()
    assert [m["to"] for m in outbox] == ["cadet@example.com"]


def test_a_classification_they_hold_covers_its_exams(db, outbox):
    # Airmanship is a Leading Cadet subject: a Leading Cadet has already done it,
    # whatever a stale enrolment still says. Rocketry (Senior/Master) is still due.
    _cadet(db, classification="Leading Cadet")
    _exams(db, ASSIGNED)
    jobs.exam_reminder()
    [mail] = outbox
    assert "Rocketry" in mail["html"] and "Airmanship" not in mail["html"]


def test_a_pass_staff_recorded_on_the_portal_sync_counts(db, outbox):
    _cadet(db)
    _exams(db, {"enrolments": _enrolled("Rocketry"), "results": []})
    db.add(CadetTheoryProgress(cadet_id=CIN, lesson_key="rocketry", completed_at=datetime.now(),
                               recorded_by="Volunteer Portal"))
    db.commit()
    jobs.exam_reminder()
    assert outbox == []


def test_exam_data_that_has_gone_stale_is_not_acted_on(db, outbox):
    # Staff run the sync by hand. A fortnight-old copy may predate a pass.
    _cadet(db)
    _exams(db, ASSIGNED, synced=datetime.now() - jobs.EXAM_DATA_MAX_AGE - timedelta(hours=1))
    jobs.exam_reminder()
    assert outbox == []


def test_a_cadet_with_no_email_is_skipped_and_the_rest_still_get_theirs(db, outbox):
    _cadet(db, cin=1, email=None)
    _cadet(db, cin=2, email="two@example.com")
    _exams(db, ASSIGNED, cin=1)
    _exams(db, ASSIGNED, cin=2)
    jobs.exam_reminder()
    assert [m["to"] for m in outbox] == ["two@example.com"]


def test_a_banned_cadet_is_still_reminded(db, outbox):
    # Banned only bars events, it doesn't mean they've left.
    _cadet(db, banned=True)
    _exams(db, ASSIGNED)
    jobs.exam_reminder()
    assert len(outbox) == 1


def test_a_cadet_with_nothing_assigned_is_not_emailed(db, outbox):
    _cadet(db)
    _exams(db, {"enrolments": _enrolled("Rocketry", enrolled=False), "results": []})
    jobs.exam_reminder()
    assert outbox == []


def test_one_failed_send_does_not_stop_the_others(db, outbox, monkeypatch):
    _cadet(db, cin=1, email="one@example.com")
    _cadet(db, cin=2, email="two@example.com")
    _exams(db, ASSIGNED, cin=1)
    _exams(db, ASSIGNED, cin=2)
    real = jobs.send_email

    def flaky(to, *a, **k):
        if to == "one@example.com":
            raise RuntimeError("gmail down")
        real(to, *a, **k)

    monkeypatch.setattr(jobs, "send_email", flaky)
    jobs.exam_reminder()
    assert [m["to"] for m in outbox] == ["two@example.com"]


def test_a_database_failure_is_logged_not_raised(db, outbox, monkeypatch):
    def boom(_db):
        raise RuntimeError("db down")

    monkeypatch.setattr(jobs, "taught_and_passed", boom)
    jobs.exam_reminder()
    assert outbox == []


def test_it_is_scheduled_for_friday_afternoon():
    from apscheduler.schedulers.background import BackgroundScheduler

    sched = BackgroundScheduler()
    jobs.register_jobs(sched)
    job = next(j for j in sched.get_jobs() if j.func is jobs.exam_reminder)
    fields = {f.name: str(f) for f in job.trigger.fields}
    assert (fields["day_of_week"], fields["hour"], fields["minute"]) == ("fri", "16", "30")
