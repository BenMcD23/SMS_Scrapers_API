"""The local preview seed (scripts/dev_server.py). It's what every UI preview
and screenshot runs against, so it has to keep working as the models move."""

from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import core.security as security
from core.qualifications import BADGE_TYPES
from database.database import Base
from database.models import (
    ActivityLogEnrolment,
    Cadet,
    CadetAttendance,
    CadetFlight,
    CadetQualification,
    CadetSnapshot,
    CadetTheoryProgress,
    Staff,
    StatsSnapshot,
)
from scripts.dev_server import (
    CADET_COUNT,
    DEV_ENV,
    INSPECTION_NIGHTS,
    LAPSED_CADETS,
    LAPSED_WEEKS,
    PARADE_NIGHTS,
    REPORT_NIGHTS,
    _parade_nights,
    ensure_dev_cadet,
    parse_args,
    schema_is_stale,
    seed,
    seed_applications,
    seed_assistant,
    seed_audit,
    seed_check_ins,
    seed_discipline,
    seed_drill,
    seed_inspections,
    seed_nco_chart,
    seed_nco_notes,
    seed_oc_dashboard,
    seed_parade_reports,
    seed_programme,
    seed_programme_builder,
    seed_push,
    seed_recruits,
    seed_session_bank,
    seed_staff_compliance,
    seed_stats_history,
    seed_stores,
    seed_stores_history,
    seed_theory_custom,
    seed_training,
)

NOW = datetime(2026, 10, 8, 18, 0)  # a Thursday


def test_the_preview_server_declares_itself_dev():
    # core.config refuses to start with the fake-auth bypass unless ENV=dev, so
    # DEV_ENV must carry both or the preview crashes on import.
    assert DEV_ENV["DEV_FAKE_AUTH"] == "1" and DEV_ENV["ENV"] == "dev"


def fresh_session():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    return sessionmaker(bind=eng)()


def test_seeds_a_squadron_into_an_empty_database(db):
    assert seed(db, now=NOW) is True
    assert db.query(Cadet).count() == CADET_COUNT
    # Everyone has every night except the lapsed cadets, who miss the last LAPSED_WEEKS.
    missed = len(LAPSED_CADETS) * LAPSED_WEEKS
    assert db.query(CadetAttendance).count() == CADET_COUNT * PARADE_NIGHTS - missed
    assert db.query(Cadet).filter(Cadet.banned).count() == 1
    assert db.query(Cadet).filter(Cadet.missing_since.isnot(None)).count() == 1  # the overview banner
    # Flights are stored as the letter, as the scraper stores them.
    assert {c.flight for c in db.query(Cadet)} <= {"A", "B", "C"}


def test_never_touches_a_database_that_already_has_cadets(db):
    # Someone's been clicking around in it; a restart must not add a second squadron.
    db.add(Cadet(cin=1, first_name="Kept", last_name="Mine"))
    db.commit()
    assert seed(db, now=NOW) is False
    assert [c.first_name for c in db.query(Cadet)] == ["Kept"]


def test_the_dev_logins_are_on_the_roster(db):
    seed(db, now=NOW)
    emails = {c.email: c.rank for c in db.query(Cadet)}
    assert emails[security._dev_fake_email("snco")] == "Sgt"
    assert emails[security._dev_fake_email("nco")] == "Cpl"
    assert emails[security._dev_fake_email("cadet")] == "Cadet"
    # The dev staff login is the owner; Settings needs a staff record to link to.
    assert db.query(Staff).filter(Staff.email == security.OWNER_EMAIL).count() == 1


def test_the_dev_cadet_has_dofe_switched_on(db):
    # The portal's cadet login is for testing DofE, so it must land enrolled.
    seed(db, now=NOW)
    cadet = db.query(Cadet).filter(Cadet.email == security._dev_fake_email("cadet")).one()
    assert (cadet.first_name, cadet.last_name) == ("Kian", "Ashworth")
    assert cadet.activity_log_enrolment.level == "Bronze"
    # A freshly seeded database already has them, so a restart adds nobody.
    assert ensure_dev_cadet(db, now=NOW) is False
    assert db.query(Cadet).count() == CADET_COUNT


def test_a_database_seeded_before_the_dev_cadet_gets_one_added(db):
    # Someone's preview database from before the login existed: the cadet is
    # added alongside what's there, enrolled for DofE, and only once.
    db.add(Cadet(cin=5, first_name="Kept", last_name="Mine"))
    db.commit()
    assert ensure_dev_cadet(db, now=NOW) is True
    assert ensure_dev_cadet(db, now=NOW) is False
    cadet = db.query(Cadet).filter(Cadet.email == security._dev_fake_email("cadet")).one()
    assert cadet.cin == 6 and cadet.rank == "Cadet"
    assert db.query(ActivityLogEnrolment).filter_by(cadet_id=6, level="Bronze").count() == 1
    assert db.get(Cadet, 5).first_name == "Kept"


def test_every_seeded_qualification_counts_toward_a_dashboard_badge(db):
    # A made-up name ("first_aid") would leave the badge bars at 0% and the
    # expiring list showing raw keys — the preview would look broken when it isn't.
    seed(db, now=NOW)
    levels = [lvl for b in BADGE_TYPES for lvl in b.levels]
    quals = db.query(CadetQualification).all()
    assert quals
    for q in quals:
        assert any(lvl.matches(q.qual_type) for lvl in levels), q.qual_type


def test_first_aid_expiries_include_lapsed_and_upcoming(db):
    seed(db, now=NOW)
    expiries = [q.date_expires for q in db.query(CadetQualification) if q.date_expires]
    assert any(d < NOW for d in expiries)
    assert any(d > NOW for d in expiries)


def test_is_the_same_squadron_every_time():
    a, b = fresh_session(), fresh_session()
    seed(a, now=NOW)
    seed(b, now=NOW)
    names = lambda s: [(c.cin, c.first_name, c.last_name, c.rank) for c in s.query(Cadet).order_by(Cadet.cin)]  # noqa: E731
    assert names(a) == names(b)


def test_parade_nights_are_the_mondays_before_today():
    nights = _parade_nights(NOW, 3)
    assert [n.date().isoformat() for n in nights] == ["2026-09-21", "2026-09-28", "2026-10-05"]
    # On a Monday, that Monday hasn't been registered yet.
    assert _parade_nights(datetime(2026, 10, 5, 9), 1)[0].date().isoformat() == "2026-09-28"


def test_stores_seed_goes_through_the_api(api, db):
    seed(db, now=NOW)
    staff = api.as_("staff")
    seed_stores(api, staff)

    orders = api.get("/stores/orders", headers=staff).json()
    assert len(orders) == 4
    assert all(not o["completed"] for o in orders)
    assert any(i["needSizing"] for o in orders for i in o["items"])
    assert api.get("/stores/stock", headers=staff).json()
    assert len(api.get("/stores/badges/orders", headers=staff).json()) == 2
    stages = {b["stage"] for b in api.get("/stores/badges/to-give", headers=staff).json()}
    assert stages == {"not_ordered", "on_order", "in_hand", "notified"}
    # Cadets with orders have sizes on record too, for the orders page's Sizes popover.
    issued = [api.get(f"/stores/issuances/{o['cadetCin']}", headers=staff).json() for o in orders]
    assert sum(1 for i in issued if i) == 3


def test_the_catalogue_seed_shows_every_state_the_catalogue_page_has(api, db):
    seed(db, now=NOW)
    staff = api.as_("staff")
    seed_stores(api, staff)

    items = {i["name"]: i for i in api.get("/catalogue/uniform", headers=staff).json()}
    assert items["Jumper"]["lowStockLevel"] == 6 and items["Beret"]["lowStockLevel"] is None
    assert items["Fleece"]["stockRows"] > 0
    assert items["Cravat"]["active"] is False
    badges = {c["slug"]: c for c in api.get("/catalogue/badges", headers=staff).json()}
    assert badges["band-badges"]["active"] and badges["old-scheme"]["active"] is False
    # Retired entries stay out of the pickers the seeded stock was chosen from.
    ref = api.get("/reference", headers=staff).json()
    assert "Cravat" not in ref["uniform"]["itemTypes"] and "Fleece" in ref["uniform"]["itemTypes"]


def test_stores_history_gives_the_insights_page_past_demand(api, db):
    seed(db, now=NOW)
    staff = api.as_("staff")
    seed_stores(api, staff)
    seed_stores_history(api, staff, db, now=NOW)

    orders = api.get("/stores/orders", headers=staff).json()
    past = [o for o in orders if o["completed"]]
    assert len(past) == 70
    assert all(i["givenAt"] for o in past for i in o["items"])
    # Spread over the last year and a bit, never in the future.
    stamps = [datetime.fromisoformat(o["timestamp"]) for o in past]
    assert min(stamps) >= NOW - timedelta(days=451) and max(stamps) <= NOW

    insights = api.get("/stores/insights", headers=staff).json()
    assert insights["summary"]["requested"] > 50
    assert insights["toOrder"] and insights["unused"]


def test_the_portal_data_gives_every_progress_card_something_to_show(api, db):
    # The stats page's Blue Flying, exam and time-served cards read this.
    seed(db, now=NOW)
    assert db.query(CadetFlight).count() > 0
    assert db.query(CadetTheoryProgress).count() > 0
    assert all(c.joined_on for c in db.query(Cadet))
    for c in db.query(Cadet):
        # A classification date for every classification reached, in order.
        dates = list((c.classification_dates or {}).values())
        assert dates == sorted(dates)
        assert bool(dates) == bool(c.classification)
    body = api.get("/stats/progress", headers=api.as_("staff")).json()
    assert sum(1 for n in body["blue_flying"].values() if n) >= 4  # most pipeline states occur
    assert body["flown_last_year"] > 0


def test_the_classifications_page_has_lessons_part_done_and_taught_subjects_whole(api, db):
    # A taught subject has every lesson, as the real recording keeps it; some
    # cadets are part-way so the page shows "2 of 3", some by QR check-in.
    from core.theory_lessons import THEORY_LESSON_BY_KEY
    from core.theory_progress import PORTAL, QR_CHECK_IN
    from database.models import CadetTheoryLesson

    seed(db, now=NOW)
    had = {}
    for row in db.query(CadetTheoryLesson):
        had.setdefault((row.cadet_id, row.lesson_key), set()).add(row.part)
    taught = {(r.cadet_id, r.lesson_key) for r in db.query(CadetTheoryProgress) if r.recorded_by != PORTAL}
    for key, parts in had.items():
        whole = parts == set(range(1, THEORY_LESSON_BY_KEY[key[1]].parts + 1))
        assert whole == (key in taught), key
    assert taught <= set(had)
    assert any(len(parts) < 3 for parts in had.values())
    assert db.query(CadetTheoryLesson).filter_by(recorded_by=QR_CHECK_IN).count() > 0

    rows = api.get("/cadets/theory/progress", headers=api.as_("staff")).json()
    assert any(s["lessons"] and not s["taught"] for r in rows for s in r["subjects"].values())


def test_the_leaving_process_has_lapsed_cadets_and_parent_emails_to_show(db):
    seed(db, now=NOW)
    from core.leaving import gap_days
    from routers.leaving import _attendance_by_cadet, _current_parade_night, _is_lapsed_for

    current, stats = _current_parade_night(db), _attendance_by_cadet(db, _current_parade_night(db))
    lapsed = [c.cin for c in db.query(Cadet) if _is_lapsed_for(stats.get(c.cin))]
    assert len(lapsed) == len(LAPSED_CADETS)
    assert all(gap_days(stats[cin]["last"], current) >= 56 for cin in lapsed)

    parents = [c.parent_emails for c in db.query(Cadet)]
    assert any(parents) and not all(parents)  # some on file, some missing


def test_flying_paperwork_has_a_started_an_untouched_and_a_finished_event(db):
    from database.models import FlyingEvent
    from scripts.flying_paperwork import event_has_ticks

    seed(db, now=NOW)
    events = {e.title: e for e in db.query(FlyingEvent)}
    assert len(events) == 3
    assert [event_has_ticks(e) for e in events.values()] == [True, False, True]
    assert [e.on_bader for e in events.values()] == [True, True, False]
    assert any(not r.on_event for e in events.values() for r in e.cadets)


def test_inspections_give_the_audit_a_pattern_to_find(api, db):
    # Each flight was seeded with a fault the audit should rank top, and B's and
    # A's should trend the way they were seeded.
    seed(db, now=NOW)
    staff = api.as_("staff")
    seed_inspections(api, staff, now=NOW)

    sheets = api.get("/inspections/sheets", headers=staff).json()
    assert len(sheets) == INSPECTION_NIGHTS
    assert {s["uniform"] for s in sheets} == {"blues", "mtp"}

    squadron = api.get("/inspections/audit", headers=staff).json()
    assert [f["flight"] for f in squadron["flights"]] == ["A", "B", "C"]
    assert squadron["summary"]["awol"] > 0 and squadron["positives"]

    def top(flight):
        return api.get(f"/inspections/audit?scope=flight&flight={flight}", headers=staff).json()["faults"]

    a, b, c = top("A"), top("B"), top("C")
    assert a[0]["region"] == "Beret / Headdress" and a[0]["trend"] == "better"
    assert b[0]["region"] == "Shoes" and b[0]["trend"] == "worse" and b[0]["persistent_cadets"] > 0
    assert len(b[0]["texts"]) > 1
    assert c[0]["region"] == "Hair / Face"


def test_the_classification_day_planner_has_every_group_to_show(api, db):
    seed(db, now=NOW)
    db.commit()
    body = api.get("/classification-day", params={"date": NOW.date().isoformat()},
                   headers=api.as_("staff")).json()
    kinds = {c["kind"] for c in body["cadets"]}
    assert {"exam", "lesson", "first_class", "complete"} <= kinds
    assert any(c["attendance"]["flags"] for c in body["cadets"])


def test_a_database_missing_a_model_column_is_flagged_stale():
    # A preview db seeded before a model gained a column would 500 on every query.
    engine = create_engine("sqlite://", poolclass=StaticPool)
    assert not schema_is_stale(engine, Base)  # empty: create_all will build it
    Base.metadata.create_all(engine)
    assert not schema_is_stale(engine, Base)
    with engine.begin() as conn:
        conn.exec_driver_sql('ALTER TABLE "Cadets" DROP COLUMN parent_emails')
    assert schema_is_stale(engine, Base)


def test_a_database_missing_a_model_table_is_flagged_stale():
    # create_all would add the table empty, and the seed never runs on a
    # database that has cadets, so the preview would show nothing for it.
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql('DROP TABLE "Theory_Sections"')
    assert schema_is_stale(engine, Base)


def test_recruits_cover_every_stage_of_the_joining_form(api, db):
    staff = api.as_("staff")
    seed_recruits(api, staff, db)

    rows = {r["cadetFirstName"]: r for r in api.get("/recruits", headers=staff).json()}
    assert rows["Erin"]["status"] == "submitted"
    assert rows["Kian"]["status"] == "in_progress" and 0 < rows["Kian"]["progress"]["done"] < 8
    assert rows["Maisie"]["status"] == "not_started"
    assert rows["Oscar"]["expired"] is True
    # The submitted one has a health declaration, so both PDFs open.
    for form in ("3822A", "3822H"):
        res = api.get(f"/recruits/{rows['Erin']['id']}/pdf?form={form}", headers=staff)
        assert res.status_code == 200


def test_activity_logs_give_the_portal_and_the_dashboard_every_state(api, db, monkeypatch):
    import routers.activity_logs
    from database.models import ActivityLog, ActivityLogEnrolment

    monkeypatch.setattr(routers.activity_logs, "_today", lambda: NOW.date())
    seed(db, now=NOW)
    nco = db.query(Cadet).filter(Cadet.email == security._dev_fake_email("nco")).one()
    snco = db.query(Cadet).filter(Cadet.email == security._dev_fake_email("snco")).one()
    # The NCO login sees the page; the SNCO login is the "not switched on" path.
    assert db.get(ActivityLogEnrolment, nco.cin) and not db.get(ActivityLogEnrolment, snco.cin)
    assert db.query(ActivityLog).filter(ActivityLog.completed_at.isnot(None)).count() >= 1

    body = api.get("/activity-logs/grid", headers=api.as_("staff")).json()
    states = {cell["state"] for c in body["cadets"] for w in c["weeks"] for cell in w["cells"].values()}
    assert {"done", "missed", "due", "off"} <= states
    assert any(s["complete"] for c in body["cadets"] for s in c["sections"])
    assert any(c["behind"] for c in body["cadets"]) and not all(c["behind"] for c in body["cadets"])


# What the preview seed doesn't fill yet. Only ever shrink these: a new table or
# column must be seeded with a value that shows it in the UI, not added here.
# (Add one here only when there is genuinely nothing to show, e.g. a secret, and
# say why.) Both lists are checked both ways, so seeding one of these without
# taking it off fails too, keeping the list honest.
UNSEEDED_TABLES = {
    "317_Events", "All_Events", "Attachment_Check_Quals",
    "Bader_Credentials",  # secrets: a preview never scrapes
    "Ban_Notifications", "Cadet_Absences", "Cadet_Events", "Cadet_Leaving_Process",
    "Committee_Request_Receipts", "Committee_Requests",
    "Location", "Logs_Form_Entries", "Logs_Forms", "NCO_Appraisal_Reminders",
    "NCO_Comment_Replies", "NCO_Comments", "NCO_Holidays", "Parade_Night_Messages",
    "Removed_Cadets", "Scraper_Runs", "Scraper_Schedules", "Session_Plan_Attachments",
    "Session_Plan_Comments", "Session_Plans", "Sms_Recipients", "Staff_Attendance",
    "Stats_Targets", "Text_Settings", "User_Profiles", "User_Signatures",
}
UNSEEDED_COLUMNS = {
    ("Badge_Order_Items", "gained_where_detail"),
    ("Cadet_Dietary", "details"),
    ("Cadet_Qualifications", "expiry_alert_sent_at"),
    ("Flying_Paperwork", "updated_at"), ("Flying_Paperwork", "updated_by"),
    ("Recruit_Applications", "cadet_signature"),
    ("Staff", "address"),
    ("Stores_Order_Items", "ready_to_collect"),
    ("Stores_Orders", "user_id"),
}


def _seed_everything(api, db):
    """Every seed step, in the order dev_server.main runs them."""
    staff = api.as_("staff")
    seed(db, now=NOW)
    seed_stores(api, staff)
    seed_stores_history(api, staff, db, now=NOW)
    seed_inspections(api, staff, now=NOW)
    seed_recruits(api, staff, db)
    seed_applications(api, staff, db)
    seed_oc_dashboard(api, api.as_("oc"))
    seed_audit(api, staff, db, now=NOW)
    seed_push(db, now=NOW)
    seed_nco_chart(db, now=NOW)
    seed_assistant(db, now=NOW)
    seed_programme(db, now=NOW)
    seed_programme_builder(api, staff, api.as_("nco"), db, now=NOW)
    seed_session_bank(api, staff, now=NOW)
    seed_theory_custom(api, staff)
    seed_check_ins(api, staff, db, now=NOW)
    seed_nco_notes(api, staff, db, now=NOW)
    seed_discipline(api, staff, db, now=NOW)
    seed_training(api, staff, db, now=NOW)
    seed_drill(api, staff, db, now=NOW)
    seed_staff_compliance(db, now=NOW)
    seed_parade_reports(db, now=NOW)
    seed_stats_history(db, now=NOW)


def test_the_seeded_stats_history_draws_every_badge_line(api, db):
    # Real time, as the endpoint's look-back window runs from today.
    seed(db)
    assert seed_stats_history(db)

    points = api.get("/stats/history?days=365", headers=api.as_("staff")).json()
    assert len(points) >= 52
    first, last = points[0]["data"], points[-1]["data"]
    live = api.get("/stats/current", headers=api.as_("staff")).json()
    # The line ends on the numbers the cards show, or it looks broken.
    assert last["badges"] == live["badges"]
    assert last["by_classification"] == live["by_classification"]

    def holders(data, key):
        return sum(n for level, n in data["badges"][key].items() if level != "None")

    assert all(holders(first, key) <= holders(last, key) for key in live["badges"])
    assert sum(holders(first, key) < holders(last, key) for key in live["badges"]) > len(live["badges"]) / 2
    # Clicking into the past needs the per-cadet rows.
    on = (datetime.now() - timedelta(days=200)).date()
    assert api.get(f"/stats/cadets?on={on}", headers=api.as_("staff")).json()["cadets"]


def test_stats_history_is_seeded_once_and_copes_with_undated_people(db):
    # The demo's people have no join or classification dates.
    db.add(Cadet(cin=1, first_name="Zoë", last_name="Undated", classification="Leading Cadet"))
    db.commit()
    assert seed_stats_history(db, now=NOW)
    rows = db.query(CadetSnapshot).all()
    assert len(rows) == db.query(StatsSnapshot).count() == 53
    assert {r.classification for r in rows} == {"Leading Cadet"}
    # A restart on the same database must not double it.
    assert not seed_stats_history(db, now=NOW)
    assert db.query(StatsSnapshot).count() == 53


def test_the_seeded_parade_reports_show_every_section_and_both_kinds_of_reader(api, db):
    # Every night has someone in all three sections; the dev SNCO is on
    # the list (sees them) and the dev NCO is not (the page's other state).
    import core.security as security

    seed(db, now=NOW)
    # A few seconds later, as in dev_server.main, which takes `now` again.
    seed_parade_reports(db, now=NOW + timedelta(seconds=5))
    reports = api.get("/parade-reports", headers=api.as_("staff")).json()["reports"]
    assert len(reports) == REPORT_NIGHTS
    assert all(min(r["counts"].values()) > 0 for r in reports)
    assert [r["emailedAt"] is None for r in reports] == [True] + [False] * (REPORT_NIGHTS - 1)  # newest first

    from database.models import ParadeReportRecipient

    listed = {r.email for r in db.query(ParadeReportRecipient)}
    assert security._dev_fake_email("snco") in listed
    assert security._dev_fake_email("nco") not in listed


def test_the_drill_tracker_has_cadets_at_every_point_on_the_syllabus(api, db):
    seed(db, now=NOW)
    seed_drill(api, api.as_("staff"), db, now=NOW)
    body = api.get("/drill/progress", headers=api.as_("nco")).json()
    statuses = {status for c in body["cadets"] for status in c["stages"].values()}
    assert statuses == {"not_started", "in_progress", "ready", "complete"}
    assert any(c["ready_for_test"] for c in body["cadets"])
    assert any(c["current"] is None for c in body["cadets"])  # the whole syllabus passed
    assert any(not t["passed"] for c in body["cadets"] for t in c["tests"])
    # A stage with no test, and one decided by a pass mark.
    assert {s["test_name"] for s in body["stages"]} >= {None, "5x5 drill test"}
    assert any(s["pass_mark"] for s in body["stages"])


def test_staff_compliance_shows_every_state(api, db):
    seed(db, now=NOW)
    seed_staff_compliance(db, now=NOW)
    body = api.get("/staff/compliance", headers=api.as_("oc")).json()
    # The page judges against today; the seed is relative to NOW, so allow for
    # the gap by checking the spread rather than exact statuses.
    statuses = {s["status"] for s in body["staff"]}
    assert None in statuses  # never synced
    assert {"expired", "missing"} <= statuses


def test_the_door_list_has_cadets_in_by_code_by_an_nco_and_not_yet(api, db, monkeypatch):
    from routers import check_ins
    _seed_everything(api, db)
    monkeypatch.setattr(check_ins, "london_today", lambda: NOW.date())
    cadets = api.get("/check-ins", headers=api.as_("nco")).json()["cadets"]
    states = {("by code" if c["checked_in_by"] is None else "by nco") if c["checked_in"] else "not yet"
              for c in cadets}
    assert states == {"by code", "by nco", "not yet"}
    assert api.get("/check-ins/code", headers=api.as_("staff")).json()["changed_by"]


def test_the_applications_show_one_of_each_state(api, db):
    seed(db, now=NOW)
    staff = api.as_("staff")
    seed_applications(api, staff, db)
    cadets = api.get("/applications/staff-cadets", headers=staff).json()
    assert len(cadets["applications"]) == 1 and cadets["applications"][0]["done"] == 5
    assert cadets["applications"][0]["notes"]
    adults = api.get("/applications/uniformed", headers=staff).json()["applications"]
    assert {a["route"] for a in adults} == {"snco", "cfc"}
    # One on the Complete tab by hand, with nothing ticked.
    assert [(a["name"], a["done"]) for a in adults if a["complete"]] == [("Grace Mensah", 0)]


def test_the_audit_trail_has_a_read_through_the_api_and_a_send(api, db):
    from database.models import AuditEvent

    seed(db, now=NOW)
    seed_audit(api, api.as_("staff"), db, now=NOW)
    rows = {(e.action, e.resource): e for e in db.query(AuditEvent)}
    # The medical read was recorded by the endpoint itself, as the real one is.
    read = rows[("read", "cadet_medical")]
    assert read.actor_role == "staff" and read.detail["cadet_count"] > 0
    assert rows[("send", "parade_message")].resource_id == "1"


def test_the_oc_custom_dashboard_has_panels_that_all_answer(api, db):
    # A panel whose query 400s shows an error box: the preview would look broken.
    seed(db, now=NOW)
    oc = api.as_("oc")
    seed_oc_dashboard(api, oc)
    dash = api.get("/oc/custom-dashboard", headers=oc).json()
    assert dash["customised"] is True
    assert {p["viz"] for p in dash["panels"]} == {"stat", "bar", "line", "table"}
    for p in dash["panels"]:
        res = api.post("/oc/custom-dashboard/query", headers=oc,
                       json={"query": p["query"], "range_days": dash["range_days"]})
        assert res.status_code == 200, (p["id"], res.text)
        assert res.json()["rows"], p["id"]


def test_every_table_and_column_the_models_have_is_seeded(api, db):
    # A column the seed never sets is invisible in every preview and screenshot,
    # so UI work against it is checked against nothing.
    from sqlalchemy import text

    _seed_everything(api, db)
    empty, unset = set(), set()
    for table in Base.metadata.sorted_tables:
        q = f'SELECT COUNT(*) FROM "{table.name}"'
        if not db.execute(text(q)).scalar():
            empty.add(table.name)
            continue
        for col in table.columns:
            if not db.execute(text(f'{q} WHERE "{col.name}" IS NOT NULL')).scalar():
                unset.add((table.name, col.name))

    assert empty - UNSEEDED_TABLES == set(), "new tables the preview seed leaves empty: seed them"
    assert unset - UNSEEDED_COLUMNS == set(), "new columns the preview seed never sets: seed them"
    assert UNSEEDED_TABLES - empty == set(), "seeded now: take these off UNSEEDED_TABLES"
    assert UNSEEDED_COLUMNS - unset == set(), "seeded now: take these off UNSEEDED_COLUMNS"


def test_listens_on_loopback_unless_told_otherwise():
    # The fake sign-in makes anyone who reaches it the owner, so a laptop run
    # must not be reachable from the rest of the network by default.
    assert parse_args([]).host == "127.0.0.1"
    # The cluster's preview stacks run it in a pod, behind the tailnet.
    assert parse_args(["--host", "0.0.0.0", "--db", "/data/dev.db"]).host == "0.0.0.0"


def test_the_seeded_push_devices_never_reach_a_real_push_service(db):
    # A preview send goes to whatever endpoint is stored; .invalid never resolves.
    from database.models import PushSubscription

    seed_push(db, now=NOW)
    subs = db.query(PushSubscription).all()
    assert len(subs) == 2
    assert all(".invalid/" in s.endpoint for s in subs)
    assert {bool(s.last_sent_at) for s in subs} == {True, False}


def test_the_seeded_assistant_chats_open_for_the_dev_staff_login(api, db):
    # The preview has no LLM key, so these are the only answers it ever shows:
    # they must load through the real endpoints, chart and table intact.
    seed(db, now=NOW)
    seed_assistant(db, now=NOW)
    staff = api.as_("owner")  # the dev "Staff" button is the owner account
    chats = api.get("/assistant/chats", headers=staff).json()
    assert [c["title"] for c in chats] == ["Report on the squadron's size by flight", "How many NCOs are there?",
                                           "Who's missing parades?", "Which cadets have a WHT expiring?"]
    # One in its last week before deletion (the warning shows), one protected.
    by_title = {c["title"]: c for c in chats}
    due = datetime.fromisoformat(by_title["Who's missing parades?"]["deletes_at"])
    assert timedelta(0) < due - NOW <= timedelta(days=7)
    assert by_title["Which cadets have a WHT expiring?"]["protected"] is True
    assert by_title["Which cadets have a WHT expiring?"]["deletes_at"] is None
    report = api.get(f"/assistant/chats/{chats[0]['id']}", headers=staff).json()
    answer = report["messages"][1]
    [chart] = answer["charts"]
    assert sum(chart["series"][0]["values"]) == CADET_COUNT
    assert answer["tables"][0]["rows"] and all(r[3] >= 17 for r in answer["tables"][0]["rows"])
    # The other chat is the backup-model case.
    other = api.get(f"/assistant/chats/{chats[1]['id']}", headers=staff).json()
    assert other["messages"][1]["fallback"] is True
    # Pinned, rated and linked, so each of those shows in the preview.
    assert chats[0]["pinned"] is True and answer["feedback"] == 1
    assert [c["name"] for c in answer["cadets"]] == [r[0] for r in answer["tables"][0]["rows"]]
    # The endpoint looks back from the real clock but the seed sits at the fixed
    # NOW, so the window is widened by however long ago NOW was; the default 30
    # days made this test fail once the calendar moved on.
    days = (datetime.now() - NOW).days + 30
    usage = api.get(f"/assistant/usage?days={days}", headers=staff).json()
    assert usage["thumbs_down"] == 1 and usage["rated_down"][0]["question"] == "How many NCOs are there?"


def test_the_seeded_programme_covers_every_parade_night_and_shows_turnout(api, db):
    # Without it the stats page's programme section and the assistant's
    # programme tool have nothing to show in any preview.
    from datetime import date as date_type

    from database.models import ProgrammeNight

    seed(db, now=NOW)
    seed_programme(db, now=NOW)
    nights = {n.date for n in db.query(ProgrammeNight)}
    assert {d.date() for d in _parade_nights(NOW, PARADE_NIGHTS)} <= nights
    assert any(d > NOW.date() for d in nights)  # written ahead, like the doc
    stats = api.get("/programme/stats", headers=api.as_("staff")).json()
    keys = {c["key"] for c in stats["categories"]}
    assert {"drill", "classifications", "social"} <= keys
    assert all(0 <= c["rate"] <= 100 for c in stats["categories"])
    assert stats["activities"] and all(isinstance(n["date"], str) for n in stats["nights"])
    assert date_type.fromisoformat(stats["nights"][-1]["date"]) <= NOW.date()


def test_the_task_bank_has_runnable_short_retired_and_unlinked_to_show(api, db):
    staff = api.as_("staff")
    seed(db, now=NOW)
    seed_session_bank(api, staff, now=NOW)
    tasks = api.get("/session-planner/tasks?include_retired=true", headers=staff).json()
    assert any(t["kit_short"] for t in tasks), "a task the kit can't cover"
    assert any(not t["active"] for t in tasks), "a retired task"
    assert any(t["led_count"] for t in tasks) and any(not t["led_count"] for t in tasks if t["active"])
    assert {t["kind"] for t in tasks} >= {"leadership", "radio"}
    # Old free-text sheets the bank can't place give the linking list rows; a
    # third belongs to a cadet who holds the badge and is left out.
    assert len(api.get("/session-planner/unlinked-assessments", headers=staff).json()) == 2
    # The form's picker has a cadet with a pass, a fail and tasks still to lead.
    first = sorted(c["cin"] for c in api.get("/cadets", headers=staff).json())[1]
    led = {t["led"] for t in api.get(f"/assessments/leadership/tasks?cin={first}", headers=staff).json()}
    assert led == {"passed", "failed", None}


def test_the_qr_codes_page_has_an_added_section_subject_and_a_retired_one(api, db):
    staff = api.as_("staff")
    seed(db, now=NOW)
    seed_theory_custom(api, staff)
    names = [r["name"] for r in api.get("/cadets/theory/sections", headers=staff).json()]
    assert names[-1] == "Fieldcraft"
    subjects = api.get("/cadets/theory/subjects", headers=staff).json()
    assert {s["active"] for s in subjects} == {True, False}
    assert any(s["category"] == "Badges" for s in subjects)
    assert any(s["used"] for s in subjects), "a subject cadets have started"


def test_the_seeded_nco_notes_show_every_state_the_page_draws(api, db):
    # Waiting and used notes, spoken and typed, mine and someone else's, an
    # edited one, and an NCO with none: each is drawn differently on /nco-notes.
    seed(db, now=NOW)
    staff = api.as_("staff")
    seed_nco_notes(api, staff, db, now=NOW)
    overview = api.get("/nco-notes", headers=staff).json()
    waiting = [n["open_notes"] for n in overview["ncos"][:5]]
    assert waiting[0] == 3 and waiting[4] == 0 and all(waiting[:4])

    first = api.get(f"/nco-notes/ncos/{overview['ncos'][0]['cin']}", headers=staff).json()
    assert len(first["appraisals"]) == 1 and first["open_notes"] == 3
    assert {n["appraisal_id"] is None for n in first["notes"]} == {True, False}
    notes = overview["recent"]
    assert {n["source"] for n in notes} == {"typed", "voice"}
    assert {n["is_mine"] for n in notes} == {True, False}
    assert any(n["updated_at"] for n in notes)
    assert {n["author_name"] for n in notes if not n["is_mine"]} == {"Sarah Hughes"}


def test_the_seeded_discipline_log_shows_every_state_the_page_draws(api, db):
    # An entry still waiting for an action, ones dealt with, an edited one, a
    # cadet with two, and one by someone else (read-only to the dev login).
    seed(db, now=NOW)
    staff = api.as_("staff")
    seed_nco_notes(api, staff, db, now=NOW)  # adds the second member of staff
    seed_discipline(api, staff, db, now=NOW)
    entries = api.get("/discipline", headers=staff).json()["entries"]
    assert len(entries) == 4
    assert {e["action_taken"] is None for e in entries} == {True, False}
    assert any(e["updated_at"] for e in entries)
    assert {e["can_change"] for e in entries} == {True, False}
    cins = [e["cadet_cin"] for e in entries]
    assert any(cins.count(c) > 1 for c in cins)


def test_the_training_pages_have_links_in_every_state_and_a_night_grouped_from_the_door(api, db):
    # Without it the Training nights, links and catch-ups pages are empty in
    # every preview.
    _seed_everything(api, db)
    staff = api.as_("staff")
    states = {r["state"] for r in api.get("/training/links", headers=staff).json()}
    assert states == {"linked", "not_lesson", "suggested"}
    tonight = api.get(f"/training/nights/{NOW.date()}", headers=staff).json()
    assert tonight["checked_in"] and len(tonight["sessions"]) == 4
    nav = tonight["sessions"][0]
    assert nav["planning_with"] == "checked_in" and nav["counts"]["scanned"] >= 1 and nav["groups"]
    from database.models import TrainingNightSession
    ahead = next(d for (d,) in db.query(TrainingNightSession.date).distinct() if d != NOW.date())
    assert ahead > NOW.date()
    planned = api.get(f"/training/nights/{ahead}", headers=staff).json()
    assert planned["programme"] and planned["sessions"]
    assert all(s["planning_with"] == "expected" for s in planned["sessions"])
    assert api.get("/training/catch-ups", headers=staff).json(), "a linked lesson with cadets to catch up"


def test_on_a_parade_night_the_planned_ahead_night_is_never_tonight(api, db):
    # On a Monday the programme already has tonight in it; starting "next
    # week" from it once landed on tonight and doubled up its sessions.
    monday = datetime(2026, 11, 9, 18, 0)
    staff = api.as_("staff")
    seed(db, now=monday)
    seed_programme(db, now=monday)
    seed_theory_custom(api, staff)
    seed_check_ins(api, staff, db, now=monday)
    seed_training(api, staff, db, now=monday)
    tonight = api.get(f"/training/nights/{monday.date()}", headers=staff).json()
    assert [s["title"] for s in tonight["sessions"]] == ["Map Reading 2", "Drill", "Intro to Drill", "Leadership tasks"]
