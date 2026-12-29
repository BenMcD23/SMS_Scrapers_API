"""Run the API locally on a seeded SQLite database: no Postgres, no Google, no
cluster access. For previewing the 317 SMS site (or the cadet portal) with
realistic data, e.g. from a cloud Claude session that can't reach the cluster.

    python app/scripts/dev_server.py            # http://localhost:8000
    python app/scripts/dev_server.py --reset    # throw the database away first
    python app/scripts/dev_server.py --port 8001 --db /tmp/other.db
    python app/scripts/dev_server.py --host 0.0.0.0   # in a container (the cluster's previews)

The database (data/dev.db by default, gitignored) is seeded on first run and
kept after that, so anything clicked into the UI survives a restart. Sign in
with the site's dev buttons (AUTH_DEV_BYPASS=1): "Staff" is the owner account,
"SNCO" and "NCO" are cadets on the seeded roster, and the portal's "Cadet" is
an ordinary cadet (Cdt Kian Ashworth) with no NCO role.

With DEMO_PEOPLE_FILE set it runs a demo instead: the people in that file sign
in by name with a passcode, and the dev buttons stop working (docs/demo.md).

The seed is deterministic, so a screenshot taken today matches one taken next
week. It never touches a database that already has cadets in it.
"""

import argparse
import base64
import io
import os
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "data" / "dev.db"

# Everything that makes this local and offline. Applied before the app is
# imported, because config and the database engine are read at import time.
# Without Google service-account keys the group lookup returns None rather than
# calling out, and the dev token (DEV_FAKE_AUTH) decides the role instead.
DEV_ENV = {
    # Required alongside DEV_FAKE_AUTH: config refuses to start with the bypass
    # on unless ENV=dev.
    "ENV": "dev",
    "DEV_FAKE_AUTH": "1",
    "CORS_ALLOW_LOCALHOST": "true",
    "SCHEDULER_ENABLED": "false",
    "EMAIL_DISABLED": "true",
    # The OC dashboard (leaving process, parent emails) is OC-only; make the dev
    # owner login the OC, and give "request removal" somewhere to point.
    "OC_EMAIL": "ci.mcdonald@317atc.co.uk",
    "ADJUTANT_EMAIL": "adjutant@example.com",
    "DB_BACKUP_ENABLED": "false",
    # Recruits' joining-form links point at the website's local dev server.
    "RECRUIT_FORM_URL": "http://localhost:5173/enrol",
    # A throwaway key: the seed stores nothing secret, it just has to import.
    "ENCRYPTION_KEY": "5-6ZgtVJdBRAJfCPIhLdyUFqGgb0ChZfBGB4fL0jTOo=",
}

FIRST_NAMES = [
    "Amelia", "Oliver", "Isla", "Noah", "Ava", "Leo", "Mia", "Jack", "Freya", "Harry",
    "Zara", "Aoife", "Sienna", "Kai", "Ruby", "Theo", "Lily", "Finn", "Grace", "Arlo",
    "Chloé", "Mohammed", "Priya", "Josh", "Zoë", "Ollie", "Maya", "Reuben",
]
LAST_NAMES = [
    "Smith", "Jones", "Taylor", "Brown", "Williams", "Wilson", "Patel", "Khan",
    "O'Neill", "Murphy", "Evans", "Walker", "Wright", "Hughes", "Nowak", "Ó Briain",
]
# Weighted like a real squadron: mostly cadets, a handful of each NCO rank.
RANKS = ["Cadet"] * 10 + ["Cpl"] * 3 + ["Sgt"] * 2 + ["FS", "CWO"]
FLIGHTS = ["A", "B", "C"]
UNIT = "317 (Failsworth) Sqn"
CADET_COUNT = 60
FIRST_CIN = 2_100_000
PARADE_NIGHTS = 16
# Indexes of cadets who haven't paraded for LAPSED_WEEKS+ weeks (so the leaving
# process lists them).
LAPSED_CADETS = (20, 21, 22)
LAPSED_WEEKS = 9
# Days from now each first aid expiry lands, taken in turn: one expired, two in
# the record page's 60-day warning, the rest fine.
FIRST_AID_EXPIRY_DAYS = [-20, 25, 50, 150, 300, 420]


def _qual_name(level) -> str:
    """A name this rung counts — its first audit pattern. Not the Bader dropdown
    text: some of those ("Methods of Instruction(Training)") aren't what the
    scraper reads back, and wouldn't count toward the dashboard badge."""
    return level.patterns[0]


def _parade_nights(today: datetime, count: int) -> list[datetime]:
    """The last `count` Mondays before today, oldest first."""
    last = today - timedelta(days=(today.weekday() or 7))
    return [last - timedelta(weeks=w) for w in reversed(range(count))]


def seed(db, now: datetime | None = None) -> bool:
    """Fill an empty database with a squadron's worth of roster data. Returns
    False, changing nothing, if there are already cadets — a dev database
    someone has been clicking around in is never overwritten."""
    # Imported here, not at the top: the models pull in the engine, which must
    # only be built after main() has pointed DATABASE_URL at the dev file.
    import core.security as security
    from core.qualifications import BADGE_TYPES
    from core.theory_lessons import CLASSIFICATION_ORDER
    from database.models import (
        Cadet,
        CadetAttendance,
        CadetDietary,
        CadetMedical,
        CadetQualification,
        CadetWht,
        Staff,
    )

    if db.query(Cadet).count():
        return False

    rng = random.Random(317)
    now = now or datetime.now()
    nights = _parade_nights(now, PARADE_NIGHTS)

    expiry_days = iter(FIRST_AID_EXPIRY_DAYS * CADET_COUNT)
    cadets = []
    for i in range(CADET_COUNT):
        age = rng.randint(12, 18)
        cadets.append(Cadet(
            cin=FIRST_CIN + i,
            first_name=rng.choice(FIRST_NAMES),
            last_name=rng.choice(LAST_NAMES),
            email=f"cadet{i}@example.com",
            # Ofcom's drama range: real-looking, never anyone's phone.
            phone_number=f"07700900{i:03d}",
            # Every third cadet has none, so "missing" shows; 9 and 10 are
            # siblings sharing one address, so the BCC de-duplicates.
            parent_emails=None if i % 3 == 2 else (
                "shared.parent@example.com" if i in (9, 10) else f"parent{i}@example.com"),
            date_of_birth=datetime(now.year - age, rng.randint(1, 12), rng.randint(1, 28)),
            rank=rng.choice(RANKS),
            flight=rng.choice(FLIGHTS),
            classification=rng.choice([None, *CLASSIFICATION_ORDER[1:]]),
        ))
    # The dev SNCO/NCO logins are cadets on the roster, as real ones are, so
    # pages that look the signed-in NCO up by email find them.
    cadets[0].rank, cadets[0].email = "Sgt", security._dev_fake_email("snco")
    cadets[1].rank, cadets[1].email = "Cpl", security._dev_fake_email("nco")
    # The portal's plain-cadet login. The name matches the portal's DEV_USERS.
    cadets[2].first_name, cadets[2].last_name = "Kian", "Ashworth"
    cadets[2].rank, cadets[2].email = "Cadet", security._dev_fake_email("cadet")
    cadets[7].banned = True
    # One the scraper stopped finding on SMS, so the overview's banner shows.
    cadets[22].missing_since = now - timedelta(days=9)
    db.add_all(cadets)

    # WHTs last six months. Cadet i passed weapon k (i + k) * 20 days ago, so
    # the WHT audit gets current, expired and never-tested cells; every fifth
    # cadet also has an older lapsed test, and every fourth none at all.
    weapons = ("L98A2", "Scorpion (magazine fed)", "Scorpion (single shot)")
    for i, c in enumerate(cadets):
        if i % 4 == 3:
            continue
        for k, weapon in enumerate(weapons[: i % 3 + 1]):
            passed = (now - timedelta(days=(i + k) * 20)).date()
            db.add(CadetWht(cadet_id=c.cin, weapon=weapon, date_passed=passed,
                            date_expires=passed + timedelta(days=182),
                            awarded_by=None if k == 2 else "Doherty, S Flt Lt"))
            if i % 5 == 0:
                db.add(CadetWht(cadet_id=c.cin, weapon=weapon, date_passed=passed - timedelta(days=400),
                                date_expires=passed - timedelta(days=218), awarded_by="WO K. Duffy (AC/07333)"))

    # Cadets who stopped coming: no parade in the last LAPSED_WEEKS weeks, so
    # the OC dashboard's leaving process has someone to list.
    lapsed = {cadets[i].cin for i in LAPSED_CADETS}
    for c in cadets:
        for night in nights:
            if c.cin in lapsed and night > nights[-1] - timedelta(weeks=LAPSED_WEEKS):
                continue
            status = rng.choice(["Present Correctly Dressed"] * 6 + ["Present Incorrectly Dressed", "Absent"])
            db.add(CadetAttendance(cadet_id=c.cin, date=night, register_type="Parade Night",
                                   status=status, unit=UNIT))
        for badge in rng.sample(BADGE_TYPES, k=rng.randint(0, 4)):
            level = rng.choice(badge.levels)
            achieved = now - timedelta(days=rng.randint(30, 700))
            # First aid lapses, so the record page and the stats "expiring"
            # list get expired, soon and fine examples.
            expires = now + timedelta(days=next(expiry_days)) if badge.key == "first_aid" else None
            db.add(CadetQualification(cadet_id=c.cin, qual_type=_qual_name(level), status="true",
                                      date_achieved=achieved, date_expires=expires, has_attachment=True))

    seed_portal(db, cadets, rng, now)
    seed_flying_paperwork(db, cadets, now)
    seed_contacts(db, cadets, now)

    db.add(CadetMedical(cadet_id=cadets[3].cin, allergy_name="Peanuts", auto_injector="Yes",
                        severity="Severe", details="Carries two pens"))
    db.add(CadetMedical(cadet_id=cadets[9].cin, allergy_name="Asthma", details="Blue inhaler"))
    db.add(CadetDietary(cadet_id=cadets[5].cin, name="Vegetarian"))
    db.add(CadetDietary(cadet_id=cadets[12].cin, name="Halal"))

    staff = [
        # The dev "Staff" login is the owner, so it gets a staff record too —
        # otherwise Settings says the account isn't linked to the roster.
        ("Dev", "Owner", "CI", security.OWNER_EMAIL),
        ("Sarah", "Hughes", "Sgt", "s.hughes@example.com"),
        ("Tom", "Clark", "Fg Off", "t.clark@example.com"),
        ("Jane", "Doe", "CI", "j.doe@example.com"),
        ("Priya", "Shah", "Flt Lt", "p.shah@example.com"),
    ]
    for i, (first, last, rank, email) in enumerate(staff):
        db.add(Staff(cin=3_000 + i, first_name=first, last_name=last, rank=rank, email=email,
                     phone_number=f"07700901{i:03d}",
                     attendance={n.strftime("%Y-%m"): rng.randint(1, 4) for n in nights}))
    # After the staff: some cadets' final-report assessor is a staff member.
    seed_activity_logs(db, cadets, now)

    db.commit()
    return True


def _methods(phone: str | None = None, email: str | None = None, bader: str | None = None) -> list[dict]:
    """Contact methods as the scraper stores them, in Bader's names."""
    return [m for m in (
        {"method": "Mobile Phone", "detail": phone} if phone else None,
        {"method": "Personal Account (Bader)", "detail": bader} if bader else None,
        {"method": "Primary Email", "detail": email} if email else None,
    ) if m]


def seed_contacts(db, cadets, now: datetime) -> None:
    """Bader contact details for the contact audit, with every way to fail it:
    most cadets pass with two parents; others have no phone, a parent's phone
    or email, one parent missing an email, no contacts at all, or haven't been
    scraped since the contacts were added (so "Not checked" shows)."""
    from database.models import CadetContact

    for i, c in enumerate(cadets):
        if i % 11 == 10:
            continue  # contact_methods and contacts_checked_at stay None
        last, low = c.last_name, f"{c.first_name}.{c.last_name}".lower()
        mum = (f"07700902{i:03d}", f"{last.lower()}.mum{i}@example.com")
        dad = (f"07700903{i:03d}", f"{last.lower()}.dad{i}@example.com")
        own_phone, own_email = f"07700904{i:03d}", f"{low}{i}@example.com"
        if i % 7 == 1:
            own_phone = mum[0].replace("07700", "+447700")  # the same phone, written the other way
        elif i % 7 == 3:
            own_phone = None
        elif i % 7 == 6:
            own_email = dad[1].upper()
        c.contact_methods = _methods(own_phone, own_email, f"{low}{i}@rafac.mod.gov.uk")
        c.contacts_checked_at = now - timedelta(days=i % 5)

        if i % 9 == 5:
            continue  # read, and nobody listed
        contacts = [("Mother", "Mrs", f"Sarah {last}", _methods(*mum), True)]
        if i % 7 == 4:
            contacts = [("Grandparent", "Mrs", f"Joan {last}", _methods(phone=mum[0]), True)]
        elif i % 3 != 0:
            contacts.append(("Father", "Mr", f"David {last}", _methods(*dad), False))
        db.add_all([
            CadetContact(cadet_id=c.cin, position=n, name=name, title=title, relation=relation,
                         next_of_kin=nok, contact_methods=methods)
            for n, (relation, title, name, methods, nok) in enumerate(contacts)
        ])


def ensure_dev_cadet(db, now: datetime | None = None) -> bool:
    """Give a database seeded before the portal's plain-cadet login existed
    that cadet, so it signs in to a real roster record with DofE switched on
    (Bronze, no sections yet) without a --reset. Returns whether it added one."""
    from sqlalchemy import func

    import core.security as security
    from database.models import ActivityLogEnrolment, Cadet

    email = security._dev_fake_email("cadet")
    if db.query(Cadet).filter(func.lower(Cadet.email) == email).count():
        return False
    now = now or datetime.now()
    cin = (db.query(func.max(Cadet.cin)).scalar() or FIRST_CIN) + 1
    db.add(Cadet(cin=cin, first_name="Kian", last_name="Ashworth", email=email, rank="Cadet", flight="A",
                 phone_number="07700900999", date_of_birth=datetime(now.year - 15, 3, 14)))
    db.add(ActivityLogEnrolment(cadet_id=cin, level="Bronze", enabled_at=now - timedelta(weeks=2)))
    db.commit()
    return True


# DofE activity logs: (cadet index, section, months, weeks since start, weeks
# skipped). The dev NCO is part-way through two sections with a gap to catch
# up and one still to set up; the dev SNCO isn't switched on, so the portal's
# other path (no Activity Log link) shows too. Index 2 is up to date on all
# three, index 4 has finished all three (so its final report is due) and
# index 6 hasn't started and index 7 finished and had their report ticked off.
ACTIVITY_LOGS = [
    (1, "volunteering", 3, 10, (3, 7)),
    (1, "skills", 6, 5, ()),
    (2, "physical", 3, 6, ()),
    (2, "skills", 3, 6, (5,)),
    (2, "volunteering", 3, 6, ()),
    (3, "volunteering", 6, 8, (4, 5, 6, 8)),
    (4, "volunteering", 3, 13, ()),
    (4, "skills", 3, 13, ()),
    (4, "physical", 3, 13, ()),
    (5, "skills", 3, 2, (0, 1)),
    (7, "skills", 3, 13, ()),
    (7, "volunteering", 3, 13, ()),
    (7, "physical", 3, 13, ()),
]
ACTIVITY_LOG_CADETS = (1, 2, 3, 4, 5, 6, 7)


def seed_activity_logs(db, cadets, now: datetime) -> None:
    """Written directly, like the roster: the API would refuse back-dated
    starts relative to the real today, and these are relative to ``now``."""
    from core.activity_log import SECTIONS, progress, week_start
    from database.models import ActivityLog, ActivityLogEnrolment, ActivityLogEntry

    today = now.date()
    from database.models import Staff

    staff = db.query(Staff).filter(Staff.email == "s.hughes@example.com").first()
    # A mix: a staff assessor, a typed outside name, and none.
    assessors = {
        1: (staff.first_name + " " + staff.last_name if staff else None, staff.cin if staff else None),
        2: ("Pat Outsider", None),
        4: (staff.first_name + " " + staff.last_name if staff else None, staff.cin if staff else None),
        7: ("Pat Outsider", None),
    }
    for i in ACTIVITY_LOG_CADETS:
        name, staff_cin = assessors.get(i, (None, None))
        db.add(ActivityLogEnrolment(cadet_id=cadets[i].cin, level="Bronze", enabled_at=now - timedelta(weeks=14),
                                    enabled_by="s.hughes@example.com",
                                    dofe_number=f"DE{1000 + i}" if i != 3 else None,
                                    assessor_name=name, assessor_staff_cin=staff_cin,
                                    **({"report_done_at": now - timedelta(days=1),
                                        "report_done_by": "s.hughes@example.com"} if i == 7 else {})))
    what = {"volunteering": ("Helping at the charity shop", "Learn to run the till on my own", "Shop manager"),
            "skills": ("Learning the guitar", "Play three songs all the way through", "Music teacher"),
            "physical": ("Swimming", "Swim 1km without stopping", "Swimming coach")}
    for i, section, months, weeks_ago, skipped in ACTIVITY_LOGS:
        activity, goal, role = what[section]
        start = week_start(today) - timedelta(weeks=weeks_ago)
        log = ActivityLog(cadet_id=cadets[i].cin, section=section, level="Bronze", activity=activity, goal=goal,
                          assessor_name="Sarah Hughes", assessor_role=role, duration_months=months,
                          start_date=start, created_at=now - timedelta(weeks=weeks_ago),
                          updated_at=now - timedelta(weeks=weeks_ago))
        for week in range(weeks_ago + 1):
            day = start + timedelta(weeks=week, days=2)
            if week in skipped or day > today:
                continue
            log.entries.append(ActivityLogEntry(
                date=day, description=f"{activity} ({SECTIONS[section].lower()})", minutes=60 + 15 * (week % 3),
                created_at=datetime.combine(day, datetime.min.time()) + timedelta(hours=19),
                created_by=cadets[i].email,
                # Older weeks signed off, the last fortnight still waiting.
                **({"signed_off_initials": "SH", "signed_off_by": "s.hughes@example.com",
                    "signed_off_at": datetime.combine(day, datetime.min.time()) + timedelta(days=7)}
                   if day < today - timedelta(weeks=2) else {})))
        if progress(log, today)["complete"]:
            log.completed_at = now - timedelta(days=1)
        db.add(log)


def seed_flying_paperwork(db, cadets, now: datetime) -> None:
    """What the event scraper would have tracked: an upcoming AEF day part
    ticked off, a gliding day nobody's started, and a finished one kept open
    because it has ticks."""
    from database.models import FlyingEvent, FlyingPaperwork
    from scripts.flying_paperwork import FLYING_CATEGORIES

    aef, gliding = FLYING_CATEGORIES
    events = [
        ("90001", "11 AEF Flying Day", aef, 12, True, cadets[2:8]),
        ("90002", "632 VGS Gliding Induction", gliding, 26, True, cadets[10:14]),
        ("90003", "11 AEF Flying Day (September)", aef, -20, False, cadets[20:23]),
    ]
    for i, (event_id, title, category, days, on_bader, on_event) in enumerate(events, start=1):
        start = (now + timedelta(days=days)).replace(hour=8, minute=0, second=0, microsecond=0)
        fe = FlyingEvent(bader_event_id=event_id, title=title, category=category, date_from=start,
                         date_to=start.replace(hour=17), on_bader=on_bader,
                         created_at=now - timedelta(days=30), last_seen_at=now if on_bader else start)
        for n, cadet in enumerate(on_event):
            started = i != 2  # the gliding day is untouched
            fe.cadets.append(FlyingPaperwork(cadet_id=cadet.cin, on_event=not (i == 1 and n == 0),
                                             tg21=started and n % 2 == 0, tg23=started and n % 3 == 0,
                                             av_med=started and n < 2))
        db.add(fe)


# What a Volunteer Portal sync would have filled in: join and classification
# dates, flights (so Blue Flying has every stage state), passed exams.
FLYING_MIX = ["none", "none", "ptt", "flight", "both", "both"]

# The Blue and Bronze fieldcraft lessons as the portal lists them (lessonId,
# reference, title), from prod. A quarter of cadets have no fieldcraft record
# (never synced); the rest are part-way through Blue, done with Blue, or into Bronze.
FIELDCRAFT = {
    "Blue": [(1, "Intro", "Introduction to Fieldcraft and Tactics"),
             (2, "Lesson 2", "Preparation and packing of personal equipment"), (3, "Lesson 3", "Why things are seen"),
             (4, "Lesson 7", "Organisation of the section"), (6, "Lesson 8A", "Maintaining Clothing and Equipment"),
             (9, "Lesson 9", "The two-person shelter"), (10, "Lesson 11", "Observation"),
             (47, "Assessment", "Blue Fieldcraft assessment")],
    "Bronze": [(12, "Lesson 4", "Moving with or without personal weapons"), (13, "Lesson 5", "Field signals"),
               (14, "Lesson 6", "Elementary night movement"), (21, "Lesson 14", "Range Cards"),
               (48, "Assessment", "Bronze Fieldcraft assessment")],
}


def seed_fieldcraft(db, cadets, rng, now: datetime) -> None:
    from database.models import CadetPortalData

    for c in cadets:
        if rng.random() < 0.25:
            continue
        blue, bronze = FIELDCRAFT["Blue"], FIELDCRAFT["Bronze"]
        done = rng.choice([blue[:rng.randint(0, len(blue) - 1)], blue, blue + bronze[:rng.randint(1, len(bronze))]])
        completions = [
            {"lessonId": i, "badgeLevel": "Blue" if (i, ref, title) in blue else "Bronze", "reference": ref,
             "title": title, "deliveredBy": rng.choice(["Sgt Morris", "FS Ó Briain", None]),
             # One in ten migrated from old SMS without a date, as some are in prod.
             "completedDate": "0001-01-01T00:00:00" if rng.random() < 0.1
             else (now - timedelta(days=rng.randint(10, 500))).strftime("%Y-%m-%dT00:00:00")}
            for i, ref, title in done
        ]
        db.add(CadetPortalData(cadet_id=c.cin, dataset="fieldcraft", data={"completions": completions},
                               synced_at=now - timedelta(days=15)))


def seed_portal(db, cadets, rng, now: datetime) -> None:
    from core.portal_data import EXAM_LESSON_KEYWORDS
    from core.theory_lessons import BADGES, CLASSIFICATION_ORDER, LEADING, SENIOR_MASTER, THEORY_LESSONS
    from database.models import (
        CadetFlight,
        CadetPortalData,
        CadetQualification,
        CadetTheoryLesson,
        CadetTheoryProgress,
    )

    today = now.date()
    seed_fieldcraft(db, cadets, rng, now)
    for c in cadets:
        c.joined_on = today - timedelta(days=rng.randint(20, 1500))
        # Classification dates climb from joining, a few months a step.
        reached = CLASSIFICATION_ORDER.index(c.classification) if c.classification else 0
        when, dates = c.joined_on, {}
        for name in CLASSIFICATION_ORDER[1:reached + 1]:
            when = min(when + timedelta(days=rng.randint(60, 300)), today)
            dates[name] = when.isoformat()
        c.classification_dates = dates or None
        # Badge theory for anyone, so Theory progress has lessons on it: a
        # third of cadets part-way or done with each, Blue Space's four too.
        for lesson in THEORY_LESSONS:
            if lesson.category == BADGES and rng.random() < 0.33:
                had = rng.randint(1, lesson.parts)
                for part in range(1, had + 1):
                    db.add(CadetTheoryLesson(cadet_id=c.cin, lesson_key=lesson.key, part=part,
                                             attended_at=now - timedelta(days=7 * part), recorded_by="QR check-in"))
                if had == lesson.parts:  # every lesson in is taught, as recording keeps it
                    db.add(CadetTheoryProgress(cadet_id=c.cin, lesson_key=lesson.key,
                                               completed_at=now - timedelta(days=7), recorded_by="QR check-in"))
        if not reached:
            continue

        # Blue aviation comes with First Class training (unless the main seed
        # already gave it them: one row per qualification).
        if not db.query(CadetQualification.id).filter_by(cadet_id=c.cin, qual_type="Blue ATP Ground School").first():
            db.add(CadetQualification(cadet_id=c.cin, qual_type="Blue ATP Ground School", status="true",
                                      date_achieved=datetime.fromisoformat(dates["First Class Cadet"])))
        mix = rng.choice(FLYING_MIX)
        if mix in ("ptt", "both"):
            db.add(CadetFlight(cadet_id=c.cin, date=today - timedelta(days=rng.randint(30, 600)),
                               activity="simulator", aircraft="PTT", category="PTT", duty="Blue ATP", unit="AEF"))
        if mix in ("flight", "both"):
            glider = rng.random() < 0.4
            db.add(CadetFlight(
                cadet_id=c.cin, date=today - timedelta(days=rng.randint(10, 700)),
                activity="gliding" if glider else "powered", aircraft="Viking" if glider else "Tutor",
                category="VGS" if glider else "AEF", duty="GIF" if glider else "Blue ATP",
                sortie="Gliding Induction Flight" if glider else "Sortie 1 - AEF",
                unit="645 VGS (RAF Topcliffe)" if glider else "11 AEF (RAF Leeming)",
                minutes=rng.randint(10, 30)))

        # All of a set of exams passed once the classification they lead to is
        # reached (Leading's at Leading, Senior/Master's at Master); about half
        # for the cadets still working through them.
        # A third of those still working through them have had their next lesson
        # but not sat its exam, so the classification day planner has exams to give.
        # Another third are part-way through a subject's lessons, some checked in
        # by QR, so the Classifications page shows lessons 1 and 2 of 3.
        taught_next = rng.random() < 0.33
        partway = not taught_next and rng.random() < 0.5
        for lesson in THEORY_LESSONS:
            working, done = {LEADING: ((1,), 2), SENIOR_MASTER: ((2, 3), 4)}.get(lesson.category, ((), 99))
            if reached >= done or (reached in working and rng.random() < 0.5):
                db.add(CadetTheoryProgress(cadet_id=c.cin, lesson_key=lesson.key,
                                           completed_at=now - timedelta(days=rng.randint(5, 300)),
                                           recorded_by="Volunteer Portal"))
            elif reached in working and (taught_next or partway):
                had = lesson.parts if taught_next else rng.randint(1, lesson.parts - 1)
                by = "staff@example.com" if taught_next else rng.choice(["staff@example.com", "QR check-in"])
                for part in range(1, had + 1):
                    db.add(CadetTheoryLesson(cadet_id=c.cin, lesson_key=lesson.key, part=part,
                                             attended_at=now - timedelta(days=7 * (had - part + 1)),
                                             recorded_by=by))
                if taught_next:
                    db.add(CadetTheoryProgress(cadet_id=c.cin, lesson_key=lesson.key,
                                               completed_at=now - timedelta(days=7), recorded_by=by))
                    # The Training board's exam box: a third enrolled on the
                    # portal, a third failed and due a resit, the rest not yet.
                    exam = rng.choice(["enrolled", "failed", None])
                    if exam:
                        course = {k: p for p, k in reversed(EXAM_LESSON_KEYWORDS)}[lesson.key].title()
                        db.add(CadetPortalData(cadet_id=c.cin, dataset="exams", synced_at=now - timedelta(days=2),
                                               data={"enrolments": [{"courseName": course, "enrolled": True}],
                                                     "results": [{"courseName": f"{course} Exam", "status": 3}]
                                                     if exam == "failed" else []}))
                taught_next = partway = False


def seed_catalogue(client, headers: dict) -> None:
    """Edits to the uniform and badge catalogue through the Catalogue endpoints,
    so the page shows each state it has: a stock level set on one item and empty
    on the rest, a custom item and category, and a retired one of each."""
    def call(method, path, body=None):
        res = getattr(client, method)(path, json=body, headers=headers) if body is not None \
            else getattr(client, method)(path, headers=headers)
        assert res.status_code < 300, f"{path}: {res.status_code} {res.text}"
        return res.json() if res.content else None

    items = {i["name"]: i for i in call("get", "/catalogue/uniform")}
    call("patch", f"/catalogue/uniform/{items['Jumper']['id']}", {"lowStockLevel": 6})
    call("post", "/catalogue/uniform", {
        "name": "Fleece", "gender": "unisex", "sizes": ["XS", "S", "M", "L", "XL"],
        "sizingFields": ["chest"], "onOrderList": False,
    })
    retired = call("post", "/catalogue/uniform", {"name": "Cravat", "noSize": True})
    call("patch", f"/catalogue/uniform/{retired['id']}", {"active": False})

    call("post", "/catalogue/badges", {
        "name": "Band Badges", "prefix": "Band", "levels": ["Blue", "Bronze", "Silver"], "gainedWhere": False,
    })
    old = call("post", "/catalogue/badges", {"name": "Old Scheme", "items": ["Bandsman", "Drum Major"]})
    call("patch", f"/catalogue/badges/{old['id']}", {"active": False})


def seed_stores(client, headers: dict) -> None:
    """Shelves, stock and a few open orders, added through the real endpoints so
    they always pass the API's own validation, sized from /reference so they
    never name an item or size the site doesn't offer."""
    seed_catalogue(client, headers)
    ref = client.get("/reference", headers=headers).json()["uniform"]
    sized = [t for t in ref["itemTypes"] if t not in ref["noSizeItems"] and ref["sizes"].get(t)]

    def post(path, body):
        res = client.post(path, json=body, headers=headers)
        assert res.status_code < 300, f"{path}: {res.status_code} {res.text}"
        return res.json()

    for box in ("A", "B", "C"):
        post("/stores/structure", {"action": "add-box", "box": box})
        for section in ("1", "2"):
            post("/stores/structure", {"action": "add-section", "box": box, "section": section})

    for i, item in enumerate(sized):
        sizes = ref["sizes"][item]
        for size in sizes[len(sizes) // 3: len(sizes) // 3 + 2]:
            post("/stores/stock", {"itemType": item, "size": size, "box": "ABC"[i % 3],
                                   "section": str(i % 2 + 1), "quantity": 2 + i % 4})

    # Polos are stock-only (never ordered), so they're seeded here and not in `sized`.
    for size in ref["sizes"]["Polo"][1:4]:
        post("/stores/stock", {"itemType": "Polo", "size": size, "box": "A", "section": "1", "quantity": 3})

    # Two stock numbers the logs form doesn't list, taught as the Book in page
    # does (made-up numbers: a polo has no NSN on the form), then a few scans so
    # the stock history shows bookings in. One taught number stays unscanned.
    for number, item, size in (("8415-99-000-0001", "Polo", ref["sizes"]["Polo"][2]),
                               ("8415-99-000-0002", "Polo", ref["sizes"]["Polo"][3])):
        res = client.put(f"/stores/nsns/{number}", json={"itemType": item, "size": size}, headers=headers)
        assert res.status_code == 200, res.text
    for number in ("8405-99-845-6634", "8405-99-845-6634", "8405-99-127-8130", "8415-99-000-0001"):
        post("/stores/stock/book-in", {"nsn": number, "box": "B", "section": "2"})

    for n, cin in enumerate((FIRST_CIN + 4, FIRST_CIN + 11, FIRST_CIN + 18, FIRST_CIN + 25)):
        item = sized[n % len(sized)]
        post("/stores/orders", {"cadetCin": cin, "items": [
            {"itemType": item, "size": ref["sizes"][item][0]},
            {"itemType": ref["noSizeItems"][0], "size": ""},
            {"itemType": sized[(n + 1) % len(sized)], "needSizing": True, "sizingDetails": "Growing fast"},
        ]})
    post("/stores/badges/orders", {"cadetCin": FIRST_CIN + 4, "items": [
        {"badgeName": "ATC"},
        {"badgeName": "MOI Lanyard", "gainedWhere": "on_sqn", "gainedDateFrom": "2026-10-28", "gainedDateTo": "2026-10-28"},
    ]})
    # Badges at each stage short of given, so the dashboard's "to give out"
    # list has something in every state.
    order = post("/stores/badges/orders", {"cadetCin": FIRST_CIN + 11, "items": [
        {"badgeName": "Leadership – Blue"}, {"badgeName": "Radio – Bronze"}, {"badgeName": "First Class"},
        {"badgeName": "Shooting – Bronze"},
    ]})
    _, radio, first_class, shooting = (i["id"] for i in order["items"])
    entry = post("/stores/badges/order-lists/entries", {"orderItemId": radio})
    post(f"/stores/badges/order-lists/entries/{entry['id']}/mark-ordered", {})
    # One already in from the supplier, so the order list shows a received row.
    entry = post("/stores/badges/order-lists/entries", {"orderItemId": shooting})
    post(f"/stores/badges/order-lists/entries/{entry['id']}/mark-ordered", {})
    post(f"/stores/badges/order-lists/entries/{entry['id']}/mark-received", {})
    post(f"/stores/badges/orders/{order['id']}/items/{first_class}/mark-ready", {})

    # What each of those cadets was last given, so the orders page's Sizes
    # popover and the record's Uniform tab have history to show.
    for n, cin in enumerate((FIRST_CIN + 4, FIRST_CIN + 11, FIRST_CIN + 18)):
        given = []
        for item in sized[n::2]:
            sizes = ref["sizes"][item]
            given.append({"itemType": item, "sizeGiven": sizes[min(n + 2, len(sizes) - 1)],
                          "lastGiven": f"2025-{n + 3:02d}-14"})
        post(f"/stores/issuances/{cin}", {"givenBy": "Dev Owner", "items": given})


def seed_stores_history(client, headers: dict, db, now: datetime | None = None) -> None:
    """A year and a bit of handed-out uniform, so the stores insights page has
    demand to rank. Orders go through the real endpoint; only their dates and
    "given" stamps are then written directly, because the API always stamps now.
    Sizes cluster around the middle of each range, as real cadets' do."""
    from database.models import StoresOrder

    now = now or datetime.now()
    rng = random.Random(317)
    ref = client.get("/reference", headers=headers).json()["uniform"]
    # Shirts and berets wear out or are outgrown far more than belts.
    weights = {"Beret": 5, "Jumper": 4, "Wedgewood Male": 4, "Wedgewood Female": 3, "Trousers": 4,
               "Slacks": 3, "Working Blue Male": 2, "Working Blue Female": 1, "Tie": 3, "Belt": 1,
               "Brassard": 1, "Skirt": 1}
    types = [t for t in ref["itemTypes"] if t in weights]
    for n in range(70):
        picked = rng.sample(types, k=rng.randint(1, 3), counts=[weights[t] for t in types])
        items = []
        for item in dict.fromkeys(picked):
            sizes = ref["sizes"].get(item) or [""]
            centre = len(sizes) / 2
            idx = min(len(sizes) - 1, max(0, int(rng.triangular(0, len(sizes), centre))))
            items.append({"itemType": item, "size": "" if item in ref["noSizeItems"] else sizes[idx]})
        res = client.post("/stores/orders", json={"cadetCin": FIRST_CIN + n % 50, "items": items},
                          headers=headers)
        assert res.status_code == 201, res.text
        order = db.get(StoresOrder, int(res.json()["id"]))
        order.created_at = now - timedelta(days=rng.randint(20, 450))
        order.completed = True
        for oi in order.order_items:
            oi.given_at = order.created_at + timedelta(days=rng.randint(0, 21))
            oi.given_by = "Dev Owner"
        # Commit per order: the next API call writes through its own
        # connection, and SQLite won't let it while this one holds the lock.
        db.commit()
    seed_issuance_history(client, headers, db, now)


def seed_issuance_history(client, headers: dict, db, now: datetime) -> None:
    """Uniform history the Uniform tab and the stores History page can show: a
    give made against an open order (linked to it), a give that was taken
    back (undone, so the record steps back to the one before), and an adult's
    own kit, which is recorded against their account rather than a CIN."""
    from database.models import User

    def post(path, body):
        res = client.post(path, json=body, headers=headers)
        assert res.status_code < 300, f"{path}: {res.status_code} {res.text}"
        return res.json()

    recent = (now - timedelta(days=7)).date().isoformat()
    cin = FIRST_CIN + 32
    order = post("/stores/orders", {"cadetCin": cin, "items": [{"itemType": "Beret", "size": "56"}]})
    item = order["items"][0]
    post(f"/stores/issuances/{cin}", {"givenBy": "Dev Owner", "items": [
        {"itemType": "Beret", "sizeGiven": "56", "orderItemId": item["id"], "lastGiven": recent}]})

    # FIRST_CIN + 4 already has a 2025 record from seed_stores; give them a
    # bigger one by mistake and take it back, so both show in the history.
    wrong = post(f"/stores/issuances/{FIRST_CIN + 4}", {"givenBy": "Dev Owner", "items": [
        {"itemCategory": "Jumper", "sizeGiven": "XL", "lastGiven": recent}]})
    post(f"/stores/issuances/{wrong[0]['id']}/undo", {})

    adult = db.query(User).filter(User.google_id == "dev-seed-adult").first()
    if not adult:
        adult = User(google_id="dev-seed-adult", email="flt.lt.morgan@317atc.co.uk",
                     first_name="Rhian", last_name="Morgan")
        db.add(adult)
        db.commit()
    post(f"/stores/issuances/user/{adult.id}", {"givenBy": "Dev Owner", "items": [
        {"itemCategory": "Tie", "lastGiven": "2025-09-04"},
        {"itemCategory": "Beret", "sizeGiven": "57", "lastGiven": recent}]})

    # The stock history gets a line taken for an order and a line deleted,
    # alongside the adds the seed already made.
    stock = client.get("/stores/stock", headers=headers).json()
    beret = next(s for s in stock if s["itemType"] == "Beret" and s["quantity"] > 1)
    post(f"/stores/orders/{order['id']}/items/{item['id']}/stock", {"action": "remove", "stockItemId": beret["id"]})
    res = client.delete(f"/stores/stock/{stock[-1]['id']}", headers=headers)
    assert res.status_code == 204, res.text

    # A small badge grid, so Badges > Stock has something on it and its
    # stock changes fold-out has lines (an add, a recount, one taken for an
    # order) and gives (one standing, one given and taken back).
    grid = client.patch("/stores/badges/config", json={"numRows": 2, "numCols": 2}, headers=headers).json()
    cells = sorted(grid["cells"], key=lambda c: (c["row"], c["col"]))
    client.patch(f"/stores/badges/cells/{cells[0]['id']}", json={"label": "Core"}, headers=headers)
    atc = post(f"/stores/badges/cells/{cells[0]['id']}/items", {"name": "ATC", "quantity": 6})
    post(f"/stores/badges/cells/{cells[1]['id']}/items", {"name": "Radio – Bronze", "quantity": 3})
    client.patch(f"/stores/badges/items/{atc['id']}", json={"quantity": 5}, headers=headers)
    badges = post("/stores/badges/orders", {"cadetCin": FIRST_CIN + 33, "items": [
        {"badgeName": "ATC"}, {"badgeName": "Radio – Bronze"}]})
    atc_item, radio_item = (i["id"] for i in badges["items"])
    base = f"/stores/badges/orders/{badges['id']}/items"
    post(f"{base}/{atc_item}/stock", {"action": "remove", "itemId": atc["id"]})
    post(f"{base}/{atc_item}/mark-given", {})
    post(f"{base}/{radio_item}/mark-given", {})
    post(f"{base}/{radio_item}/undo-given", {})
    # On the order list, ordered by mistake and taken back, so the undo shows.
    entry = post("/stores/badges/order-lists/entries", {"orderItemId": radio_item})
    post(f"/stores/badges/order-lists/entries/{entry['id']}/mark-ordered", {})
    post(f"/stores/badges/order-lists/entries/{entry['id']}/undo-ordered", {})


INSPECTION_NIGHTS = 8
# Each flight gets a pattern for the inspection audit to find: B's shoes are a
# persistent fault that gets worse, A's berets get better, C's hair is spread
# thin. The texts vary on purpose, as real inspectors' do: typos and stray
# punctuation the quick-pick list folds together by itself, and different
# wordings of the same fault for the sheet's "Tidy up" (and the audit's AI)
# to merge.
INSPECTION_PATTERNS = {
    "A": ("Beret / Headdress", ["badge not over left eye", "beret not shaped", "Beret badge off centre",
                                "Beret not shapped", "Beret badly shaped."],
          lambda night: 0.6 if night < INSPECTION_NIGHTS // 2 else 0.1),
    "B": ("Shoes", ["not bulled", "dull toecaps", "shoes need polishing", "Scuffed heels",
                     "scuffed heals"],
          lambda night: 0.3 if night < INSPECTION_NIGHTS // 2 else 0.6),
    "C": ("Hair / Face", ["hair over collar", "hair not in a bun", "loose hair"], lambda night: 0.25),
}
OCCASIONAL_FAULTS = [
    ("Trousers", "creases not sharp"), ("Jumper / Shirt / Tie", "tie knot loose"),
    ("Jumper / Shirt / Tie", "shirt not ironed"), ("Trousers", "fluff on trousers"),
]
INSPECTION_POSITIVES = [("Shoes", "excellent bulling"), ("Beret / Headdress", "well shaped beret"),
                        ("Trousers", "sharp creases")]


def seed_inspections(client, headers: dict, now: datetime | None = None) -> None:
    """Weekly inspection sheets for the last INSPECTION_NIGHTS parade nights,
    through the real submit endpoint so AWOLs and flight scores are worked out
    the way the site's own submissions are. Every fourth night is MTP."""
    rng = random.Random(1317)
    nights = _parade_nights(now or datetime.now(), PARADE_NIGHTS)[-INSPECTION_NIGHTS:]
    left = FIRST_CIN + 7  # the banned cadet
    lapsed = {FIRST_CIN + i for i in LAPSED_CADETS}
    roster = [c for c in client.get("/cadets", headers=headers).json() if c["cin"] != left]

    for n, night in enumerate(nights):
        mtp = n % 4 == 3
        marks = []
        for c in roster:
            if c["cin"] in lapsed or rng.random() < 0.08:
                marks.append({"cin": c["cin"], "absent": True})
                continue
            comments = []
            region, texts, chance = INSPECTION_PATTERNS[c["flight"]]
            if mtp and region == "Shoes":
                region = "Boots"
            if rng.random() < chance(n):
                comments.append({"type": "fault", "region": region, "text": rng.choice(texts)})
            if not mtp and rng.random() < 0.15:
                where, text = rng.choice(OCCASIONAL_FAULTS)
                comments.append({"type": "fault", "region": where, "text": text})
            if rng.random() < 0.12:
                where, text = rng.choice(INSPECTION_POSITIVES)
                comments.append({"type": "positive", "region": where, "text": text})
            faults = sum(1 for x in comments if x["type"] == "fault")
            score = max(3.0, min(10.0, 8.5 - 1.5 * faults + rng.choice([-0.5, 0, 0.5, 1])))
            marks.append({"cin": c["cin"], "score": score, "comments": comments})
        res = client.post("/inspections", headers=headers, json={
            "date": night.date().isoformat(), "uniform": "mtp" if mtp else "blues", "marks": marks,
        })
        assert res.status_code < 300, f"/inspections: {res.status_code} {res.text}"

    # One tidy-up already done: A's two wordings of the same beret fault are
    # one entry in the quick-pick list, while the saved sheets keep both.
    res = client.post("/inspections/comments/merge", headers=headers, json={
        "uniform": "blues",
        "merges": [{"region": "Beret / Headdress", "type": "fault", "into": "Beret not shaped",
                    "merge": ["Beret badly shaped."]}],
    })
    assert res.status_code < 300, f"/inspections/comments/merge: {res.status_code} {res.text}"

    # Tonight's sheet half-marked and saved as a draft, as if the page had been
    # reloaded partway through, so the preview shows it coming back. One
    # scored with a fault, one scored clean, one marked absent by hand.
    flight_a = [c for c in roster if c["flight"] == "A" and c["cin"] not in lapsed][:3]
    today = (now or datetime.now()).date().isoformat()
    draft_marks = {
        str(flight_a[0]["cin"]): {"score": "7.5", "comments": [
            {"id": "seed-1", "region": "Shoes", "type": "fault", "text": "Toes not bulled"}]},
        str(flight_a[1]["cin"]): {"score": "9", "comments": []},
        str(flight_a[2]["cin"]): {"score": "", "comments": [], "absent": True},
    }
    res = client.put("/assessment-drafts/inspection", headers=headers, json={
        "data": {"date": today, "uniform": "blues", "marks": draft_marks,
                 "order": [c["cin"] for c in reversed(flight_a)]},
        "saved_at": f"{today}T19:45:00.000Z",
    })
    assert res.status_code < 300, f"/assessment-drafts/inspection: {res.status_code} {res.text}"

    # A radio assessment started and left, saved before the page sent its
    # clock: the empty saved_at a draft from an older page has.
    cadet = flight_a[1]
    res = client.put("/assessment-drafts/radio", headers=headers, json={"data": {
        "cadetCin": cadet["cin"], "cadetName": f"{cadet['first_name']} {cadet['last_name']}",
        "criteria": {"callsigns": True, "auth_1a": True}, "cyberSecDate": "", "comments": "Clear voice procedure, rushed the phonetics.",
        "assessorName": "", "assessorRole": "", "date": today,
    }})
    assert res.status_code < 300, f"/assessment-drafts/radio: {res.status_code} {res.text}"


_RECRUIT_ADDRESS = {"property": "14", "street": "Oldham Road", "town": "Failsworth",
                    "county": "Greater Manchester", "postcode": "M35 0AA", "mobile": "07700900900"}
# A finished joining form, with a health declaration so both PDFs have something on them.
RECRUIT_COMPLETE = {
    "cadet": {"fullName": "Erin Walsh", "dob": "2013-04-12", "religion": "Christian", "gender": "female",
              "pronoun": "she", "ethnicity": "white_irish", "externalAgency": False},
    "contact": {**_RECRUIT_ADDRESS, "email": "erin.walsh@example.com"},
    "history": {"atc": False, "acf": False, "bbgg": True, "ccf": False, "scc": False, "scouts": True, "vcc": False},
    "nok": {**_RECRUIT_ADDRESS, "hasParentalResponsibility": True, "title": "Mrs", "fullName": "Siobhán Walsh",
            "relationship": "Mother", "email": "siobhan.walsh@example.com"},
    "consent": {"photo": True, "flyingLight": True, "flyingSolo": True, "flyingPassenger": True,
                "flyingOther": False, "marksmanship": True, "strenuous": True, "lowerRisk": True,
                "medicalInform": True, "accommodation": True, "accommodationTypes": ["female", "single"],
                "transport": True, "medicalTreatment": True, "shareContact": True},
    "medical": {"has": True, "conditions": ["asthma"], "ehcPlan": False,
                "details": [{"condition": "asthma", "name": "Asthma", "severity": "mild", "soughtAdvice": True,
                             "routine": "None", "strenuous": "Can get short of breath on long runs",
                             "control": "Yes, with her blue inhaler", "medication": "Salbutamol",
                             "dosage": "2 puffs when needed", "storage": "Carried by Erin"}],
                "allergies": {"nut": {"autoInjector": True, "severity": "severe"}}, "diet": ["vegetarian"]},
    "about": {"school": "Failsworth School", "heardFrom": "Her friend is a cadet",
              "reason": "Wants to fly and do Duke of Edinburgh"},
    "signer": {"forename": "Siobhán", "surname": "Walsh"},
}


def _signature_png() -> str:
    """A pen-like squiggle as a signature pad would send it."""
    import base64
    import io

    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (600, 160), (0, 0, 0, 0))
    ImageDraw.Draw(img).line([(30, 120), (110, 40), (170, 115), (260, 50), (350, 120), (430, 60), (560, 90)],
                             fill=(10, 20, 70, 255), width=5)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def seed_audit(client, headers: dict, db, now: datetime | None = None) -> None:
    """A few rows in the audit trail, so a preview has reads and sends to show.
    The medical read goes through the real endpoint, which records itself. A
    parade-night text can't be sent from a preview, so its row is written
    directly, the way the send handler would."""
    from database.models import AuditEvent

    client.get("/cadets/audit/medical", headers=headers)
    db.add(AuditEvent(occurred_at=(now or datetime.now()) - timedelta(days=6), actor_email="s.hughes@example.com",
                      actor_role="staff", action="send", resource="parade_message", resource_id="1",
                      detail={"sent": 41, "failed": 2}))
    db.commit()
    # Every seeding call so far was counted in memory; write the counts now so
    # the usage page has rows before the background flush first runs.
    from core import usage

    usage.flush()


def seed_nco_chart(db, now: datetime | None = None) -> None:
    """The OC's changes to the NCO organisation chart: one NCO shown in another
    flight, and drawn stand-in photos for about two in three, so the page shows
    both a photo and the initials it falls back to."""
    from PIL import Image, ImageDraw

    from core.ranks import chart_rank
    from database.models import Cadet, NcoChartEntry

    now = now or datetime.now()
    ncos = [c for c in db.query(Cadet).order_by(Cadet.cin) if chart_rank(c.rank)]
    for i, c in enumerate(ncos):
        if i % 3 == 2 and i != 2:
            continue
        entry = NcoChartEntry(cadet_id=c.cin)
        if i == 2:  # moved, with no photo of their own
            entry.flight = "NCO"
        else:
            img = Image.new("RGB", (300, 400), (92, 158, 206))
            draw = ImageDraw.Draw(img)
            draw.ellipse((95, 90, 205, 225), fill=(224, 186, 160))
            draw.rectangle((90, 80, 210, 122), fill=(28, 36, 60))
            draw.ellipse((35, 240, 265, 560), fill=(44, 58, 92))
            buf = io.BytesIO()
            img.save(buf, "WEBP", quality=80)
            entry.photo, entry.photo_at = buf.getvalue(), now - timedelta(days=i)
        db.add(entry)
    db.commit()


def seed_push(db, now: datetime | None = None) -> None:
    """Two colleagues' devices signed up for notifications, so the table isn't
    empty: a phone that has had a message and a laptop that hasn't. Written
    directly, because a real sign-up needs a browser's PushManager keys. The
    endpoints are .invalid, which isn't a push service, so a send from the
    preview drops them rather than delivering anything (core/push.py). The dev login has none: its settings page shows
    the "turn on" state, which is the one worth looking at."""
    from database.models import PushSubscription

    now = now or datetime.now()
    db.add_all([
        PushSubscription(email="s.hughes@example.com", endpoint="https://push.example.invalid/phone-1",
                         p256dh="dev-p256dh-1", auth="dev-auth-1", topics=["orders", "session_plans"],
                         user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)",
                         created_at=now - timedelta(days=20), last_sent_at=now - timedelta(days=2)),
        PushSubscription(email="s.hughes@example.com", endpoint="https://push.example.invalid/laptop-1",
                         p256dh="dev-p256dh-2", auth="dev-auth-2", topics=[], created_at=now - timedelta(days=3)),
    ])
    db.commit()


def seed_assistant(db, now: datetime | None = None) -> None:
    """Saved assistant chats for the dev staff login, so /assistant opens
    with a chat list (one pinned, one protected, one nearly due for deletion) and a rated answer with a chart, a table and
    linked cadets rather than empty, and the owner's usage view has data.
    Written directly: a real answer needs an LLM key the preview doesn't have.
    The numbers are the seed's own, read the way the assistant reads them."""
    import core.security as security
    from core import dashboard_query
    from core.assistant_tools import FindCadetsArgs, find_cadets
    from database.models import AssistantChat, AssistantMessage

    now = now or datetime.now()
    by_flight = dashboard_query.run(db, dashboard_query.QuerySpec(
        dataset="cadets", group_by=[dashboard_query.GroupBy(field="flight")]))["rows"]
    labels = [r["keys"][0] or "None" for r in by_flight]
    counts = [r["value"] for r in by_flight]
    oldest = sorted((c for c in find_cadets(db, FindCadetsArgs(min_age=17), True)["cadets"]),
                    key=lambda c: c["date_of_birth"])[:5]

    def _uk_date(iso):
        # As the prompt asks the model to write them.
        day = date.fromisoformat(iso)
        return f"{day.day} {day:%b %Y}"

    def chat(title, ago, turns, pinned=False, protected=False):
        when = now - ago
        c = AssistantChat(email=security.OWNER_EMAIL.lower(), title=title, pinned=pinned,
                          protected=protected, created_at=when, updated_at=when)
        for question, answer, extra, feedback in turns:
            c.messages.append(AssistantMessage(role="user", content=question, created_at=when))
            c.messages.append(AssistantMessage(role="assistant", content=answer, extra=extra,
                                               feedback=feedback, created_at=when))
        db.add(c)

    chat("Report on the squadron's size by flight", timedelta(hours=2), [(
        "Report on the squadron's size by flight",
        f"There are **{sum(counts)} cadets** across {len(labels)} flights. "
        f"{labels[counts.index(max(counts))]} flight is the largest.",
        {"charts": [{"type": "bar", "title": "Cadets by flight", "labels": labels,
                     "series": [{"name": "Cadets", "values": counts}], "unit": ""}],
         "tables": [{"title": "Oldest cadets", "columns": ["Name", "Flight", "Date of birth", "Age"],
                     "rows": [[c["name"], c["flight"], _uk_date(c["date_of_birth"]), c["age"]]
                              for c in oldest]}],
         "follow_ups": ["Show parade turnout by month", "Who turns 18 this year?"],
         "calls": [{"tool": "aggregate", "args": {"dataset": "cadets", "group_by": [{"field": "flight"}]},
                    "ok": True},
                   {"tool": "find_cadets", "args": {"min_age": 17}, "ok": True}],
         "cadets": [{"cin": c["cin"], "name": c["name"]} for c in oldest],
         "model": "nvidia/nemotron-3-ultra-550b-a55b"},
        1,
    )], pinned=True)
    chat("How many NCOs are there?", timedelta(days=3), [(
        "How many NCOs are there?",
        "I couldn't check that just now. Try asking again in a minute.",
        {"charts": [], "tables": [], "follow_ups": [], "calls": [], "model": "openai/gpt-oss-120b"},
        -1,  # so the owner's usage page has a thumbs-down to show
    )])
    # One protected, one in its last week before the 30-day cleanup, so the
    # list shows both and opening the second shows the deletion warning.
    chat("Which cadets have a WHT expiring?", timedelta(days=45), [(
        "Which cadets have a WHT expiring?",
        "None in the next three months.",
        {"charts": [], "tables": [], "follow_ups": [], "calls": [{"tool": "expiring", "args": {}, "ok": True}],
         "model": "nvidia/nemotron-3-ultra-550b-a55b"},
        None,
    )], protected=True)
    chat("Who's missing parades?", timedelta(days=26), [(
        "Who's missing parades?",
        "Nobody has missed more than two in a row.",
        {"charts": [], "tables": [], "follow_ups": [], "calls": [{"tool": "attendance", "args": {}, "ok": True}],
         "model": "nvidia/nemotron-3-ultra-550b-a55b"},
        None,
    )])
    db.commit()


# The doc's own wording, cycled over the seeded parade nights: (C Flight,
# A Flight, B Flight) per period. A tuple of one is the whole squadron; two
# is C apart and A with B; an "X / Y" is a flight split between two things.
PROGRAMME_WEEKS = [
    (("Intro to Drill\nFS Gill", "Flight Time\nFlight Commander", "Flight Time\nFlight Commander"),
     ("History of the RAF\nSgt Malik", "Classifications (Leading/Senior/Master)\nFg Off Barker / MOI Cadets")),
    (("History of the ATC\nFS Gill", "Volleyball / Band\nSgt Lloyd Morris / FS Wimbury", "Drill\nSgt Mack"),
     ("Rank System\nSgt Mack", "No.2 SD Inspection\nSgt Lloyd Morris", "DofE Physical\nFS Beverley")),
    (("Remembrance Parade Practice\nFS Gill",),
     ("Map Reading 1\nSgt Davies", "Inter Flight STEM Exercise\nFg Off Barker & CI McDonald")),
    (("Flying Ops 1\nCpl Sawczuk", "Cadets Own Session\nCdt Warner", "Essential First Aid\nFS Wimbury"),
     ("Drill\nSgt Davies", "HIG Chats\nFlight NCOs", "Classifications (POF)\nSgt Brice")),
    (("Halloween Extravaganza\nSNCOs",), ("Halloween Extravaganza\nSNCOs",)),
    (("IET Pt 1\nFS Wimbury", "Fieldcraft\nSgt Lloyd Morris", "Fieldcraft\nSgt Lloyd Morris"),
     ("Map Reading 2\nSgt Davies", "Band / Inter Flight Sports\nFS Mullery / CI Stone", "Drill\nSgt Hall")),
]
UNIFORMS = ["No.3 SD", "No.2c SD", "Sports Kit", "No.3 SD", "Fancy Dress", "MTP"]


def seed_programme(db, now: datetime | None = None) -> None:
    """The programme for every seeded parade night, plus the next few weeks
    (the doc is written ahead), so the stats page's programme section and the
    assistant's programme tool show real-looking turnout. Imported through
    core.programme with the rules, as a preview has no LLM key."""
    from core import programme

    now = now or datetime.now()
    nights = _parade_nights(now, PARADE_NIGHTS) + [
        _parade_nights(now, 1)[0] + timedelta(weeks=w) for w in (1, 2, 3)]
    by_month: dict = {}
    for i, night in enumerate(nights):
        week = PROGRAMME_WEEKS[i % len(PROGRAMME_WEEKS)]
        sessions = []
        for period, cells in enumerate(week, start=1):
            if len(cells) == 1:
                sessions.append({"period": period, "flights": ["C", "A", "B"], "text": cells[0], "split": False})
            elif len(cells) == 2:
                sessions += [{"period": period, "flights": ["C"], "text": cells[0], "split": False},
                             {"period": period, "flights": ["A", "B"], "text": cells[1], "split": False}]
            else:
                sessions += [{"period": period, "flights": [f], "text": t, "split": False}
                             for f, t in zip("CAB", cells, strict=True)]
        # Rooms as the old docs' roomings page gave them, for most sessions.
        for j, session in enumerate(sessions):
            session["room"] = SEED_ROOMS[(i + j) % len(SEED_ROOMS)]
        by_month.setdefault((night.month, night.year), []).append({
            "date": night, "uniform": UNIFORMS[i % len(UNIFORMS)], "dnco": f"Cpl {LAST_NAMES[i % len(LAST_NAMES)]}",
            "sessions": sessions})
    for (month, year), month_nights in by_month.items():
        programme.import_month(db, month, year, use_ai=False, nights=month_nights)


SEED_ROOMS = ["Main Parade Hall", "Range", "Hangar", None, "Outside"]
PROGRAMME_ROOMS = [
    {"name": "Main Parade Hall", "capacity": 80},
    {"name": "Range", "capacity": 20, "notes": "Shooting, and a normal room for lessons"},
    {"name": "Hangar", "capacity": 40, "notes": "Indoor drill, archery"},
    {"name": "Flight Sim Room", "capacity": 6, "notes": "Small: fine for a small lesson"},
    {"name": "Outside"},
    {"name": "Old radio room", "capacity": 8, "active": False},
]
PROGRAMME_BANK = [
    {"title": "Map Reading 1", "category": "lessons", "subject_key": "acp_32_2", "part": 1, "room": "Range"},
    {"title": "Map Reading 2", "category": "lessons", "subject_key": "acp_32_2", "part": 2, "room": "Range"},
    {"title": "Map Reading 3", "category": "lessons", "subject_key": "acp_32_2", "part": 3, "room": "Range"},
    {"title": "Principles of Flight 1", "category": "classifications", "subject_key": "acp_33_2", "part": 1,
     "room": "Flight Sim Room"},
    {"title": "Principles of Flight 2", "category": "classifications", "subject_key": "acp_33_2", "part": 2,
     "room": "Flight Sim Room"},
    {"title": "Flight Sim", "category": "stem", "room": "Flight Sim Room", "instructor": "CI Doe",
     "notes": "Six at a time: rotate every 10 minutes"},
    {"title": "Inter Flight Sports Night", "category": "sport", "whole_night": True, "room": "Main Parade Hall",
     "instructor": "PTI"},
    {"title": "Christmas Social", "category": "social", "whole_night": True, "room": "Main Parade Hall"},
    {"title": "Heartstart Course", "category": "courses", "room": "Flight Sim Room", "instructor": "1st Aid Team"},
]
# A kind staff added, coloured like the old doc's blue courses, and one hidden.
PROGRAMME_KINDS = [{"label": "Courses", "colour": "#4a86e8"}, {"label": "Recruiting", "hidden": True}]


def seed_programme_builder(client, headers: dict, nco_headers: dict, db, now: datetime | None = None) -> None:
    """The programme builder with something in every part of it: rooms, a
    bank (some from the record's history), this month started from the
    record and published, and next month filled from the suggestions with a
    clash, a room too small and a run of comment threads between staff and
    the dev NCO: a mention, an assigned action, a reply, an edit and a
    resolved thread. Through the real endpoints, so it all passes validation."""
    from database.models import Cadet, Staff

    now = now or datetime.now()

    def ok(res, what):
        assert res.status_code < 300, f"programme builder seed: {what}: {res.status_code} {res.text}"
        return res.json()

    base = "/programme-builder"
    for kind in PROGRAMME_KINDS:
        ok(client.post(f"{base}/kinds", headers=headers, json=kind), "kind")
    rooms = {}
    for room in PROGRAMME_ROOMS:
        rooms[room["name"]] = ok(client.post(f"{base}/rooms", headers=headers, json=room), "room")["id"]
    history = ok(client.get(f"{base}/bank/history", headers=headers), "history")
    ok(client.post(f"{base}/bank/import", headers=headers, json={"titles": [h["title"] for h in history[:14]]}),
       "import")
    for item in PROGRAMME_BANK:
        body = {k: v for k, v in item.items() if k != "room"}
        ok(client.post(f"{base}/bank", headers=headers, json={**body, "room_id": rooms[item["room"]]}), "bank")
    drill = next((b for b in ok(client.get(f"{base}/bank", headers=headers), "bank") if b["title"] == "Drill"), None)
    if drill:
        ok(client.put(f"{base}/bank/{drill['id']}", headers=headers, json={
            **{k: drill[k] for k in ("title", "category", "whole_night", "subject_key", "part", "active")},
            "room_id": rooms["Main Parade Hall"], "people": [f"staff:{3_001}"], "notes": "Bring the drill cards"}),
           "drill")

    this_month = f"{now:%Y-%m}"
    following = (now.replace(day=1) + timedelta(days=32)).strftime("%Y-%m")
    current = ok(client.post(f"{base}/months", headers=headers, json={"month": this_month, "start": "record"}),
                 "this month")
    if any(n["slots"] for n in current["nights"]):
        ok(client.post(f"{base}/months/{this_month}/publish", headers=headers,
                       json={"website": False, "record": True}), "publish")

    ok(client.post(f"{base}/months", headers=headers, json={"month": following, "start": "empty"}), "next month")
    ok(client.patch(f"{base}/months/{following}", headers=headers, json={
        "notes": "Remembrance and Christmas plans to follow from the OC.",
        "key_dates": [{"when": "1st", "what": "Staff Meeting"}, {"when": "8-9th", "what": "Wing Training Weekend"},
                      {"when": "14th", "what": "Sunday Parade"}, {"when": "21st", "what": "Region 5-a-Side"}]}),
       "notes")
    programme = ok(client.post(f"{base}/months/{following}/fill", headers=headers, json={}), "fill")["programme"]
    nights = programme["nights"]
    snco = db.query(Cadet).filter(Cadet.cin == FIRST_CIN).one()
    nco = db.query(Cadet).filter(Cadet.cin == FIRST_CIN + 1).one()
    sarah = db.query(Staff).filter(Staff.cin == 3_001).one()
    for i, night in enumerate(nights):
        ok(client.patch(f"{base}/nights/{night['id']}", headers=headers, json={
            "uniform": UNIFORMS[i % len(UNIFORMS)] if i < len(nights) - 1 else None,
            # The doc's two duty names, the cadet then the adult, on some nights.
            "duty_nco": (f"Cpl {LAST_NAMES[i % len(LAST_NAMES)]}" + (" / Sgt Hughes" if i % 2 else "")) if i else None,
            **({"notes": "Parents' evening in the classroom block from 20:00"} if i == 1 else {})}), "night")
    first = nights[0]
    slots = first["slots"]
    if len(slots) >= 2:
        # Sgt Hughes on two things in the same half, and a whole flight in the sim room.
        a, b = slots[0], next((s for s in slots[1:] if s["period"] == slots[0]["period"]), slots[1])
        ok(client.patch(f"{base}/slots/{a['id']}", headers=headers, json={
            "people": [f"staff:{sarah.cin}", f"cadet:{nco.cin}"], "notes": "Squad drill, then the 5x5 test"}),
           "people")
        ok(client.patch(f"{base}/slots/{b['id']}", headers=headers, json={
            "people": [f"staff:{sarah.cin}"], "room_id": rooms["Flight Sim Room"]}), "clash")
    if len(nights) > 1:
        ok(client.post(f"{base}/months/{following}/slots", headers=headers, json={
            "night_id": nights[1]["id"], "period": None, "flights": [],
            "title": "Squadron Christmas Quiz", "category": "social", "instructor": "SNCOs",
            "people": [f"cadet:{snco.cin}"]}), "whole night")

    def mention(person, key):
        return f"@[{person.rank} {person.first_name} {person.last_name}]({key})"

    if slots:
        thread = ok(client.post(f"{base}/months/{following}/comments", headers=headers, json={
            "body": f"{mention(nco, f'cadet:{nco.cin}')} can you take the junior squad for this one?",
            "slot_id": slots[0]["id"], "assign": True}), "thread")["comments"][0]
        ok(client.post(f"{base}/months/{following}/comments", headers=nco_headers, json={
            "body": "Yes, happy to. Can I have the drill hall end by the stage?", "parent_id": thread["id"]}),
           "reply")
    night_thread = ok(client.post(f"{base}/months/{following}/comments", headers=nco_headers, json={
        "body": f"{mention(sarah, f'staff:{sarah.cin}')} is this the night of the band concert? A few of B "
                "Flight will be away.", "night_id": nights[-1]["id"]}), "night thread")
    own = next(c for c in night_thread["comments"] if c["night_id"] == nights[-1]["id"])
    ok(client.patch(f"{base}/comments/{own['id']}", headers=nco_headers, json={
        "body": own["body"] + " (about six of them)"}), "edit")
    done = ok(client.post(f"{base}/months/{following}/comments", headers=headers, json={
        "body": "Uniform for the first night should be No.2s, not 3s."}), "general")["comments"]
    general = next(c for c in done if c["slot_id"] is None and c["night_id"] is None)
    ok(client.post(f"{base}/comments/{general['id']}/resolve", headers=headers), "resolve")


def seed_check_ins(client, headers: dict, db, now: datetime | None = None) -> None:
    """Tonight's door list part-filled, so the check-in page and the session
    planner have ticks to show: most cadets in by the QR code or NFC tag, a few
    ticked in by an NCO, the rest not here yet. The last parade night gets a
    full door too, for a planner looking back. The squadron code goes through
    the real endpoint, made new once so the page says who changed it."""
    from database.models import Cadet, CadetCheckIn

    now = now or datetime.now()
    res = client.post("/check-ins/code", headers=headers)
    assert res.status_code == 200, f"check-in code: {res.status_code} {res.text}"
    cins = [cin for (cin,) in db.query(Cadet.cin).order_by(Cadet.cin)]
    tonight = now.replace(hour=19, minute=0, second=0, microsecond=0)
    for i, cin in enumerate(cins[:24]):
        db.add(CadetCheckIn(cadet_id=cin, date=tonight.date(), checked_in_at=tonight + timedelta(minutes=i % 15),
                            checked_in_by="Nina Corporal" if i % 6 == 5 else None))
    last = _parade_nights(now, 1)[0].replace(hour=19)
    for i, cin in enumerate(cins[:40]):
        db.add(CadetCheckIn(cadet_id=cin, date=last.date(), checked_in_at=last + timedelta(minutes=i % 20),
                            checked_in_by=None))
    db.commit()


def seed_oc_dashboard(client, headers: dict) -> None:
    """A custom OC dashboard for the dev OC login, so /oc/custom shows panels
    to drag and resize rather than the empty starting state. Saved through the
    real endpoint, so every panel passes the query allowlist. ``headers`` must
    be the OC: layouts are per user, and this is the account that signs in."""
    def panel(pid, title, viz, x, y, w, h, **query):
        return {"id": pid, "title": title, "viz": viz, "x": x, "y": y, "w": w, "h": h, "query": query}

    res = client.put("/oc/custom-dashboard", headers=headers, json={"range_days": 90, "panels": [
        panel("cadets", "Cadets", "stat", 0, 0, 3, 2, dataset="cadets"),
        panel("turnout", "Parade turnout", "stat", 3, 0, 3, 2, dataset="cadet_attendance", measure="turnout",
              filters=[{"field": "register_type", "op": "eq", "value": "Parade Night"}]),
        panel("by-flight", "Cadets by flight", "bar", 6, 0, 6, 4, dataset="cadets",
              group_by=[{"field": "flight"}]),
        panel("trend", "Turnout by week", "line", 0, 2, 6, 4, dataset="cadet_attendance", measure="turnout",
              group_by=[{"field": "date", "grain": "week"}]),
        panel("quals", "Qualifications", "table", 0, 6, 12, 4, dataset="qualifications",
              group_by=[{"field": "qual_type"}], sort="value_desc"),
    ]})
    res.raise_for_status()


def seed_recruits(client, headers: dict, db) -> None:
    """Recruits at each stage of the joining form, through the real endpoints:
    one submitted (so the PDFs open), one part-way, one never opened, and one
    whose link has run out (backdated directly — nothing in the API does that),
    plus one who signed up on the recruitment-evening page."""
    from database.models import RecruitApplication

    def add(first, last, parent, email):
        res = client.post("/recruits", headers=headers, json={
            "cadetFirstName": first, "cadetLastName": last, "parentName": parent, "parentEmail": email})
        assert res.status_code == 201, f"/recruits: {res.status_code} {res.text}"
        return res.json()["id"], res.json()["link"].rsplit("/", 1)[1]

    _, token = add("Erin", "Walsh", "Siobhán Walsh", "siobhan.walsh@example.com")
    res = client.post(f"/recruit-form/{token}/submit", json={"data": RECRUIT_COMPLETE,
                                                             "parentSignature": _signature_png()})
    assert res.status_code == 200, f"submit: {res.status_code} {res.text}"

    _, token = add("Kian", "Ahmed", "Farah Ahmed", "farah.ahmed@example.com")
    partial = {k: RECRUIT_COMPLETE[k] for k in ("contact", "history")}
    partial["cadet"] = {**RECRUIT_COMPLETE["cadet"], "fullName": "Kian Ahmed", "gender": "male",
                        "pronoun": "he", "ethnicity": "pakistani"}
    client.get(f"/recruit-form/{token}")
    client.put(f"/recruit-form/{token}", json={"data": partial})

    add("Maisie", "Clarke", "Dan Clarke", "dan.clarke@example.com")

    expired_id, _ = add("Oscar", "Lee", "Mei Lee", "mei.lee@example.com")
    db.get(RecruitApplication, expired_id).expires_at = datetime.now() - timedelta(days=2)
    db.commit()

    # The recruitment-evening sign-up page, open (until midnight, so a preview
    # started later shows it shut, the normal state), with one family signed up.
    res = client.put("/recruits/sign-up", headers=headers, json={"open": True})
    assert res.status_code == 200, f"/recruits/sign-up: {res.status_code} {res.text}"
    res = client.post("/recruit-signup", json={
        "cadetFirstName": "Ruby", "cadetLastName": "O'Neill", "cadetDob": "2013-03-14",
        "parentName": "Gráinne O'Neill", "parentEmail": "grainne.oneill@example.com",
        "parentMobile": "07700 900456", "poloSize": "M"})
    assert res.status_code == 201, f"/recruit-signup: {res.status_code} {res.text}"


def seed_applications(client, headers: dict, db) -> None:
    """Applications through the real endpoints: the oldest cadet part-way
    through the staff cadet checklist (the rest 17½ and over stay on the
    nearing-18 list), an SNCO applicant at the Wing board, an officer
    applicant just starting, with a note on one, and an SNCO appointed before
    SMS tracked it, marked complete straight away."""
    from database.models import Cadet

    def tick(app_id, *keys):
        for key in keys:
            res = client.put(f"/applications/{app_id}/steps/{key}", headers=headers, json={"done": True})
            assert res.status_code == 200, f"tick {key}: {res.status_code} {res.text}"

    oldest = (db.query(Cadet).filter(Cadet.date_of_birth.isnot(None), Cadet.cin >= FIRST_CIN + 3)
              .order_by(Cadet.date_of_birth).first())
    res = client.post("/applications/staff-cadets", headers=headers, json={"cin": oldest.cin})
    assert res.status_code == 201, f"/applications/staff-cadets: {res.status_code} {res.text}"
    app_id = res.json()["id"]
    tick(app_id, "bpss", "dbs_requested", "dbs_id", "form_5_01_p2", "code_of_conduct")
    client.patch(f"/applications/{app_id}", headers=headers, json={"notes": "MOI assessment booked for next month."})

    for name, route, done in (("Daniel Okafor", "snco", ("pers_1_10", "hmrc", "oc_narrative", "emailed",
                                                         "wing_arranged")),
                              ("Rachel Kowalski", "cfc", ("pers_1_10",))):
        res = client.post("/applications/uniformed", headers=headers, json={"name": name, "route": route})
        assert res.status_code == 201, f"/applications/uniformed: {res.status_code} {res.text}"
        tick(res.json()["id"], *done)

    res = client.post("/applications/uniformed", headers=headers,
                      json={"name": "Grace Mensah", "route": "snco", "complete": True})
    assert res.status_code == 201, f"/applications/uniformed: {res.status_code} {res.text}"
    client.patch(f"/applications/{res.json()['id']}", headers=headers,
                 json={"notes": "Appointed in 2024, before applications were tracked here."})


# The session planner's kit list: (name, quantity, notes). One item is all out
# of action (0), so the bank shows a task that can't run.
SESSION_KIT = [
    ("Plank (2 m)", 4, ""),
    ("Oil drum", 2, ""),
    ("Rope (10 m)", 6, ""),
    ("Cargo net", 1, "Kept in the blue container"),
    ("Tarpaulin", 2, ""),
    ("Blindfold", 8, ""),
    ("Cone", 20, ""),
    ("Tennis ball", 12, ""),
    ("Hand-held radio", 6, "Two need new batteries"),
    ("First aid manikin", 0, "Both away for repair"),
]
# (kind, number, name, minutes, smallest, largest, active, [(kit, quantity)])
SESSION_TASKS = [
    ("leadership", "1", "Bridge the Gap", 15, 4, 6, True, [("Plank (2 m)", 2), ("Oil drum", 2)]),
    ("leadership", "2", "Spider's Web", 15, 5, 8, True, [("Rope (10 m)", 2)]),
    ("leadership", "3", "Toxic Barrel", 20, 4, 6, True, [("Oil drum", 1), ("Rope (10 m)", 4)]),
    ("leadership", "4", "Minefield", 15, 4, 8, True, [("Blindfold", 4), ("Cone", 12)]),
    ("leadership", "5", "Over the Wall", 20, 5, 7, True, [("Cargo net", 1), ("Tarpaulin", 1)]),
    ("leadership", "6", "Ball Run", 10, 4, 6, True, [("Tennis ball", 6), ("Cone", 6)]),
    ("leadership", None, "Stretcher Carry", 20, 6, 8, True, [("Tarpaulin", 1), ("Rope (10 m)", 2)]),
    ("leadership", "7", "Pipeline", 15, 4, 6, False, []),  # retired
    ("radio", "1", "Net Check-in", 20, 3, 6, True, [("Hand-held radio", 4)]),
    ("radio", "2", "Phonetic Relay", 15, 4, 6, True, [("Hand-held radio", 2)]),
    ("first_aid", None, "Casualty Scenario", 25, 3, 5, True, [("First aid manikin", 1)]),
    ("general", None, "Kit Inspection Relay", 10, None, None, True, []),
]
# Leadership sheets: (cadet index, task, passed, weeks ago). A task given as a
# number is picked from the bank (task_id); as a pair it's an old free-text
# sheet, some of which match the bank and some don't, so "Unlinked" has rows.
SESSION_LEADS = [
    (0, "1", True, 10), (0, "2", True, 6),
    (1, "1", False, 9), (1, "3", True, 5),
    (2, ("4", "Minefield"), True, 14),          # old sheet, matches on its number
    (3, ("", "spiders web"), False, 12),       # old sheet, matches on its name
    (3, "5", True, 3),
    (4, ("", "Swamp crossing"), True, 15),     # old sheet the bank can't place
    (5, ("9", "Egg drop"), False, 13),         # nor this one, but its cadet holds the badge, so it's hidden
    (7, ("", "Rope bridge"), True, 11),        # another the bank can't place, for a cadet without the badge
    (6, "6", True, 2), (6, "4", True, 1),
    (8, "Stretcher Carry", True, 4),
]


def seed_session_bank(client, headers: dict, now: datetime | None = None) -> None:
    """The session planner's kit list and task bank, and leadership sheets
    against them, through the real endpoints so the bank's lead counts and the
    assessment form's "already led" marks come out of the same code."""
    now = now or datetime.now()

    def ok(res, what):
        assert res.status_code < 300, f"{what}: {res.status_code} {res.text}"
        return res.json()

    kit = {}
    for name, quantity, notes in SESSION_KIT:
        kit[name] = ok(client.post("/session-planner/kit", headers=headers,
                                   json={"name": name, "quantity": quantity, "notes": notes}), "kit")["id"]
    tasks = {}
    for kind, number, name, minutes, smallest, largest, active, needs in SESSION_TASKS:
        task = ok(client.post("/session-planner/tasks", headers=headers, json={
            "kind": kind, "number": number, "name": name, "duration_minutes": minutes,
            "min_group": smallest, "max_group": largest, "active": active,
            "brief": f"{name}: get the whole team across using only the kit listed." if kind == "leadership" else "",
            "kit": [{"kit_id": kit[k], "quantity": q} for k, q in needs],
        }), "task")
        if kind == "leadership":
            tasks[number or name] = task["id"]

    roster = ok(client.get("/cadets", headers=headers), "cadets")
    roster.sort(key=lambda c: c["cin"])
    for i, task, passed, weeks in SESSION_LEADS:
        cadet = roster[i]
        scores = {str(q): 3 for q in range(1, 11)}
        if not passed:
            scores["4"] = 1
        body = {
            "cadet_cin": cadet["cin"], "scores": scores,
            "date": (now - timedelta(weeks=weeks)).date().isoformat(),
            "debriefing_notes": "Clear brief; check understanding before starting." if passed
            else "Lost control of the team halfway; re-assess on another exercise.",
        }
        if isinstance(task, tuple):
            body["exercise_no"], body["exercise_name"] = task
        else:
            body["task_id"] = tasks[task]
        ok(client.post("/assessments/leadership/add-assessment", headers=headers, json=body), "leadership")

    # One cadet's Blue Leadership is complete (uploaded to Bader), so the
    # bank's counts include sheets that can no longer be edited.
    ok(client.post(f"/assessments/{roster[0]['cin']}/Blue Leadership/mark-complete", headers=headers,
                   json={"completed": True}), "mark complete")

    # An MOI with its lesson plan attached, so every Assessment_Sheets column
    # has something in it.
    from assessment_builders.pdf_utils import merge_pdfs

    lesson_plan = "data:application/pdf;base64," + base64.b64encode(merge_pdfs([])).decode()
    ok(client.post("/assessments/moi/add-assessment", headers=headers, json={
        "cadet_cin": roster[9]["cin"], "scores": {str(q): 3 for q in range(1, 14)},
        "date": (now - timedelta(weeks=2)).date().isoformat(), "section_comments": {},
        "strengths_summary": "Confident delivery", "improvements_summary": "More questions",
        "general_comments": "A good first lesson", "lesson_plan_pdf": lesson_plan,
        "lesson_plan_filename": "Lesson plan – navigation.pdf",
    }), "moi")


def seed_theory_custom(client, headers: dict) -> None:
    """A section and QR subjects staff have added beside the built-in syllabus:
    a two-lesson subject part-done by a cadet, a one-lesson one under Badges,
    and a retired one, so the QR codes and progress pages show each."""
    def ok(res, what):
        assert res.status_code < 300, f"{what}: {res.status_code} {res.text}"
        return res.json()

    ok(client.post("/cadets/theory/sections", headers=headers, json={"name": "Fieldcraft"}), "section")
    shelter = ok(client.post("/cadets/theory/subjects", headers=headers,
                             json={"name": "Shelter Building", "section": "Fieldcraft", "parts": 2}), "subject")
    ok(client.post("/cadets/theory/subjects", headers=headers,
                   json={"name": "Map Symbols", "section": "Badges", "parts": 1}), "subject")
    ok(client.post("/cadets/theory/subjects", headers=headers,
                   json={"name": "Camp Cooking", "section": "Fieldcraft", "parts": 1, "active": False}), "subject")
    roster = sorted(c["cin"] for c in ok(client.get("/cadets", headers=headers), "cadets"))
    ok(client.post("/cadets/theory/mark", headers=headers, json={
        "cadet_cins": roster[:6], "lessons": [{"key": shelter["key"], "part": 1}],
    }), "mark")


def seed_nco_notes(client, headers: dict, db, now: datetime | None = None) -> None:
    """Staff notes about the NCOs, and one appraisal drafted from some of them,
    so /nco-notes shows NCOs with notes waiting, one with none, a profile split
    into "since the last appraisal" and "used in it", spoken and typed notes,
    an edited one, and notes by another staff member (no edit or delete).
    Written through the real endpoints; only the other author and the email
    stamp are set directly, as the preview has one login and sends no email."""
    from database.models import NcoAppraisal, NcoStaffNote, User

    now = now or datetime.now()
    ncos = client.get("/nco-notes", headers=headers).json()["ncos"]
    if len(ncos) < 5:
        return

    def night(days_ago: int) -> str:
        return (now - timedelta(days=days_ago)).strftime("%Y-%m-%d")

    def note(cin, body, days_ago, source="typed"):
        res = client.post("/nco-notes", headers=headers, json={
            "cadet_cin": cin, "body": body, "note_date": night(days_ago), "source": source})
        res.raise_for_status()
        return res.json()["id"]

    first = ncos[0]["cin"]
    used = [
        note(first, "Ran the junior drill lesson on her own and kept the pace up.", 190),
        note(first, "Let two cadets talk through the brief without saying anything.", 176, "voice"),
        note(first, "Volunteered for the Remembrance parade detail.", 160),
    ]
    appraisal = client.post("/nco-appraisals", headers=headers, json={
        "cadet_id": first,
        "appraisal_date": night(130),
        "general_observations": "A reliable NCO who leads by example and volunteers readily.",
        "effectiveness_in_role": "Delivers drill confidently; needs to step in sooner when standards slip.",
        "strengths": "Drill instruction - runs a lesson unaided and keeps cadets engaged.",
        "weaknesses": "Assertiveness - reluctant to correct peers' cadets mid-brief.",
        "targets": "Correct low-level behaviour on the spot during the next term's briefs.",
        "next_review_months": 6,
        "generated_by": "gemini-3.8-flash",
        "note_ids": used,
    })
    appraisal.raise_for_status()

    note(first, "Pulled a cadet up on their dress in front of the flight, calmly and fairly.", 21, "voice")
    note(first, "Led the colour party practice; clear words of command.", 14)
    edited = note(first, "Late tonight, but let the duty SNCO know beforehand.", 7)
    client.put(f"/nco-notes/{edited}", headers=headers, json={
        "body": "Late tonight, but let the duty SNCO know beforehand and caught up quickly.",
    }).raise_for_status()

    note(ncos[1]["cin"], "Quiet with his section again — needs to speak up on the parade square.", 14, "voice")
    note(ncos[1]["cin"], "Good first aid demo for the new recruits; knew the material cold.", 7)
    note(ncos[2]["cin"], "Organised the kit for the field day without being asked.", 7, "voice")
    by_other = [
        note(ncos[3]["cin"], "Spent the evening chatting with friends rather than with her section.", 14),
        note(ncos[2]["cin"], "Helped a new cadet with their uniform after parade.", 0),
    ]
    # ncos[4] is left without notes, so the "nothing noted yet" state shows.

    # A second member of staff who has pinned a few pages (Users.nav_pins); the
    # dev accounts start with none chosen, so the preview shows the defaults.
    other = User(google_id="dev-staff-hughes", email="s.hughes@example.com",
                 first_name="Sarah", last_name="Hughes",
                 nav_pins=["/stores/uniform/orders", "/stores/badges/orders", "/nco-notes"])
    db.add(other)
    db.flush()
    db.query(NcoStaffNote).filter(NcoStaffNote.id.in_(by_other)).update(
        {NcoStaffNote.author_id: other.id})
    row = db.get(NcoAppraisal, appraisal.json()["id"])
    row.emailed_at, row.emailed_to = now - timedelta(days=128), "nco@example.com"
    db.commit()


def seed_discipline(client, headers: dict, db, now: datetime | None = None) -> None:
    """A few discipline matters, so /discipline shows one with the action
    still blank, one dealt with and since edited, a cadet with more than one,
    and an entry by another member of staff (read-only to the dev login).
    Written through the real endpoint; only the other author is set directly,
    as the preview has one login."""
    from database.models import Cadet, DisciplineEntry, User

    now = now or datetime.now()
    cadets = db.query(Cadet).filter(Cadet.rank == "Cadet").order_by(Cadet.cin).limit(3).all()
    if len(cadets) < 3:
        return

    def day(days_ago: int) -> str:
        return (now - timedelta(days=days_ago)).strftime("%Y-%m-%d")

    def log(cin, description, days_ago, action=None):
        res = client.post("/discipline", headers=headers, json={
            "cadet_cin": cin, "description": description, "incident_date": day(days_ago),
            "action_taken": action})
        res.raise_for_status()
        return res.json()["id"]

    log(cadets[0].cin, "Phone out twice during the classification lesson after being asked to put it away.",
        42, "Spoken to after parade; phone handed in at the start of lessons for a month.")
    edited = log(cadets[0].cin, "Late back from the NAAFI break and missed the start of drill.", 14)
    client.put(f"/discipline/{edited}", headers=headers, json={
        "description": "Late back from the NAAFI break and missed the start of drill.",
        "action_taken": "Reminded of timings; parents told at pick-up.",
    }).raise_for_status()
    log(cadets[1].cin, "Unkind comments to a new cadet in the crew room.", 7)
    by_other = log(cadets[2].cin, "Left the parade square without permission during inspection.", 21,
                   "Apologised to the flight sergeant; no further action.")

    other = db.query(User).filter(User.google_id == "dev-staff-hughes").first()
    if other:
        db.query(DisciplineEntry).filter(DisciplineEntry.id == by_other).update(
            {DisciplineEntry.author_id: other.id})
        db.commit()


def seed_training(client, headers: dict, db, now: datetime | None = None) -> None:
    """Training nights: programme activities linked to lessons (accepted
    suggestions, staff's own links, one marked not a lesson and some still
    waiting), next week's night started from its programme for planning
    ahead, and tonight set up by hand against the door list, with a few
    cadets already scanned in to the map reading lesson. Through the real
    endpoints, with the rules rather than a model (a preview has no LLM key)."""
    from database.models import Cadet, CadetCheckIn, CadetTheoryLesson, ProgrammeNight

    def ok(res, what):
        assert res.status_code < 300, f"{what}: {res.status_code} {res.text}"
        return res.json()

    now = now or datetime.now()
    ok(client.post("/training/links/suggest?use_ai=false", headers=headers), "suggest")
    ok(client.post("/training/links/accept", headers=headers,
                   json={"activities": ["IET Pt 1", "Flying Ops 1", "History of the RAF"]}), "accept")
    # The rules call these a new "Map Reading" subject; it's the syllabus's.
    for activity, part in (("Map Reading 1", 1), ("Map Reading 2", 2)):
        ok(client.put("/training/links", headers=headers,
                      json={"activity": activity, "subject_key": "acp_32_2", "part": part}), "link")
    ok(client.put("/training/links", headers=headers,
                  json={"activity": "Inter Flight STEM Exercise", "subject_key": None, "part": None}), "not a lesson")

    # The next programme night after tonight, so planning ahead never lands
    # on the night set up by hand below.
    ahead = min(d for (d,) in db.query(ProgrammeNight.date) if d > now.date())
    ok(client.post(f"/training/nights/{ahead}/from-programme", headers=headers), "from programme")

    tonight = now.date()
    for body in (
        {"title": "Map Reading 2", "period": 1, "subject_key": "acp_32_2", "part": 2, "flights": ["A", "B"],
         "include": "need", "grouping": "need", "max_group": 8, "instructor": "Sgt Davies"},
        {"title": "Drill", "period": 1, "flights": ["A", "B"], "grouping": "flight", "instructor": "Sgt Hall"},
        {"title": "Intro to Drill", "period": 1, "flights": ["C"], "instructor": "FS Gill"},
        {"title": "Leadership tasks", "period": 2, "pool": "checked_in", "grouping": "mixed", "group_count": 3,
         "instructor": "Fg Off Barker", "notes": "Command tasks on the field if it's dry, the hall if not."},
    ):
        ok(client.post(f"/training/nights/{tonight}/sessions", headers=headers, json=body), body["title"])

    here = {cin for (cin,) in db.query(CadetCheckIn.cadet_id).filter(CadetCheckIn.date == tonight)}
    had = {cin for (cin,) in db.query(CadetTheoryLesson.cadet_id).filter_by(lesson_key="acp_32_2", part=2)}
    scanning = [c.cin for c in db.query(Cadet).filter(Cadet.flight.in_(["A", "B"])).order_by(Cadet.cin)
                if c.cin in here and c.cin not in had][:3]
    at = now.replace(hour=19, minute=40, second=0, microsecond=0)
    for cin in scanning:
        db.add(CadetTheoryLesson(cadet_id=cin, lesson_key="acp_32_2", part=2, attended_at=at,
                                 recorded_by="QR check-in"))
    db.commit()


def seed_drill(client, headers: dict, db, now: datetime | None = None) -> None:
    """The drill syllabus (the migration's starter list, which create_all doesn't
    run) and cadets at every point on it: not started, part taught, ready for a
    stage test, failed it once, and through to the last stage. Stage 1 has a
    pass mark so a score decides; the rest leave it to the tester."""
    from core.drill import STARTER_MAX_SCORE, STARTER_SYLLABUS, STARTER_TEST
    from database.models import Cadet

    def ok(res, what):
        assert res.status_code < 300, f"{what}: {res.status_code} {res.text}"
        return res.json()

    now = now or datetime.now()
    stages = []
    for i, (name, lessons) in enumerate(STARTER_SYLLABUS):
        stage = ok(client.post("/drill/stages", headers=headers, json={
            "name": name, "test_name": STARTER_TEST, "max_score": STARTER_MAX_SCORE,
            "pass_mark": 15 if i == 0 else None}), name)
        stage["lessons"] = [ok(client.post(f"/drill/stages/{stage['id']}/lessons", headers=headers,
                                           json={"name": lesson}), lesson)["id"] for lesson in lessons]
        stages.append(stage)
    colour = ok(client.post("/drill/stages", headers=headers, json={"name": "Colour party"}), "untested stage")
    colour_lesson = ok(client.post(f"/drill/stages/{colour['id']}/lessons", headers=headers,
                                   json={"name": "Carrying the colour"}), "colour lesson")["id"]

    cins = [c for (c,) in db.query(Cadet.cin).order_by(Cadet.cin)]
    one, two, three = stages[0], stages[1], stages[2]
    tested = (now - timedelta(days=14)).date().isoformat()

    def mark(lesson, group, passed):
        ok(client.post(f"/drill/lessons/{lesson}/mark", headers=headers,
                       json={"cins": group, "passed": passed}), "mark")

    def test(cin, stage, **body):
        ok(client.post(f"/cadets/{cin}/drill/tests", headers=headers,
                       json={"stage_id": stage["id"], "tested_on": tested, **body}), "test")

    # Cadets 0-29 are through stage 1: lessons passed and the 5x5 passed.
    for lesson in one["lessons"]:
        mark(lesson, cins[:30], passed=True)
    for i, cin in enumerate(cins[:30]):
        if i % 7 == 3:  # a few failed first time, then passed
            test(cin, one, score=11, notes="Turns rushed; practise the pause")
        test(cin, one, score=17 + i % 8)
    # 0-14 have passed stage 2 too (the tester's call, no pass mark).
    for lesson in two["lessons"]:
        mark(lesson, cins[:20], passed=False)
        mark(lesson, cins[:15], passed=True)
    for cin in cins[:12]:
        test(cin, two, score=20, passed=True)
    # 12-14 are ready for the stage 2 test; 15-19 part way through it.
    # 0-5 have started stage 3.
    mark(three["lessons"][0], cins[:6], passed=True)
    mark(three["lessons"][1], cins[:3], passed=False)
    # 30-39 are part taught on stage 1; 40+ haven't started.
    mark(one["lessons"][0], cins[30:40], passed=False)
    # 0 and 1 have done the lot, colour party included.
    for stage in stages[2:]:
        for lesson in stage["lessons"]:
            mark(lesson, cins[:2], passed=True)
        for cin in cins[:2]:
            test(cin, stage, score=22, passed=True)
    mark(colour_lesson, cins[:2], passed=True)


def seed_staff_compliance(db, now: datetime | None = None) -> None:
    """Portal DBS, BPSS and mandatory training for the seeded staff, in the
    raw shapes the sync stores: one all clear, one DBS lapsed (already
    emailed), one due soon, one with BPSS and a module not done, and Priya
    never synced, so the page shows each state."""
    from database.models import StaffComplianceAlert, StaffPortalData

    now = now or datetime.now()

    def day(days):
        return (now + timedelta(days=days)).strftime("%Y-%m-%dT00:00:00")

    def tracker(*modules):
        return {"passedAllMandatory": all(e is not None and e > 0 for _, e in modules), "mandatoryTraining": [
            {"criteriaId": n, "displayName": name, "mandatory": True, "statusValue": 1,
             "dateAchieved": day(-500) if expires is not None else "0001-01-01T00:00:00",
             "dateExpires": day(expires) if expires is not None else "0001-01-01T00:00:00"}
            for n, (name, expires) in enumerate(modules, 1)
        ]}

    people = {
        3_000: {"dbs": {"dateValidFrom": day(-300)}, "bpss": [{"checkDate": day(-900)}],
                "training": tracker(("Safeguarding", 40), ("Prevent", 500), ("Data protection", 700))},
        3_001: {"dbs": [{"dateValidFrom": day(-1_120)}], "bpss": [{"checkDate": day(-1_500)}],
                "training": tracker(("Safeguarding", 200), ("Prevent", 300), ("Data protection", 400))},
        3_002: {"dbs": {"items": [{"dateOfCheck": day(-200)}]}, "bpss": [],
                "training": tracker(("Safeguarding", 250), ("Prevent", None), ("Data protection", 90))},
        3_003: {"dbs": {"dateValidFrom": day(-100)}, "bpss": [{"checkDate": day(-100)}],
                "training": tracker(("Safeguarding", 600), ("Prevent", 650), ("Data protection", 700))},
    }
    synced = now - timedelta(days=3)
    for cin, data in people.items():
        for dataset, raw in data.items():
            db.add(StaffPortalData(staff_id=cin, dataset=dataset, data=raw, synced_at=synced))
    lapsed = (now - timedelta(days=1_120)).date()
    db.add(StaffComplianceAlert(staff_id=3_001, item="dbs", expires_on=lapsed.replace(year=lapsed.year + 3),
                                stage="expired", sent_at=now - timedelta(days=2)))
    db.commit()


REPORT_NIGHTS = 10


def seed_parade_reports(db, now: datetime | None = None) -> None:
    """Parade reports for the last REPORT_NIGHTS parade nights, switched on, with the
    dev SNCO on the list and the dev NCO not, so the reports page shows both a
    listed reader and the "not on the list" state. A few marks on those nights
    become authorised absences first: the main seed only marks present or
    absent, and the report's middle section would otherwise be empty."""
    import core.security as security
    from core import parade_report
    from database.models import CadetAttendance, ParadeReportRecipient, ParadeReportSettings, User

    now = now or datetime.now()

    def dev_user(role: str) -> User:
        sub = "dev-fake-sub" if role == "staff" else f"dev-fake-sub-{role}"
        user = db.query(User).filter(User.google_id == sub).first()
        if not user:
            user = User(google_id=sub, email=security._dev_fake_email(role), first_name="Dev",
                        last_name="Owner" if role == "staff" else role.upper())
            db.add(user)
            db.flush()
        return user

    owner, snco = dev_user("staff"), dev_user("snco")
    dev_user("nco")  # signed in once, so staff can pick them from the list
    db.add(ParadeReportSettings(enabled=True, user_id=owner.id, updated_by=owner.email,
                                updated_at=now - timedelta(days=20)))
    db.add(ParadeReportRecipient(email=snco.email.lower(), added_by=owner.email,
                                 added_at=now - timedelta(days=20)))
    db.add(ParadeReportRecipient(email=owner.email.lower(), added_by=owner.email,
                                 added_at=now - timedelta(days=20)))

    nights = _parade_nights(now, REPORT_NIGHTS)
    for n, night in enumerate(nights):
        day_start = datetime(night.year, night.month, night.day)
        absent = (
            db.query(CadetAttendance)
            # The day, not the exact time: main() takes `now` again after seed()
            # did, so the seeded nights sit a few seconds off this one.
            .filter(CadetAttendance.date >= day_start, CadetAttendance.date < day_start + timedelta(days=1),
                    CadetAttendance.status == "Absent")
            .order_by(CadetAttendance.cadet_id)
            .all()
        )
        for record in absent[: n % 3 + 1]:
            record.status = "Authorised Absence"
        db.commit()
        report = parade_report.build_report(db, night.date(), "schedule")
        if report is None:
            continue
        report.generated_at = night.replace(hour=22, minute=10)
        # The newest is "built by hand, not emailed", the others went out.
        if n < len(nights) - 1:
            report.emailed_at = night.replace(hour=22, minute=11)
            report.emailed_to = [owner.email.lower(), snco.email.lower()]
        else:
            report.generated_by = owner.email
    db.commit()


STATS_WEEKS = 52


def seed_stats_history(db, now: datetime | None = None) -> bool:
    """A year of weekly stats snapshots, so the stats page's trends have lines.
    Worked out from the dates already on the roster (joining, classifications,
    badges, flights) rather than made up, so the last point agrees with the
    live numbers. False if there's history already."""
    from collections import defaultdict
    from types import SimpleNamespace

    from core.qualifications import qual_names_with_flights
    from core.theory_lessons import CLASSIFICATION_ORDER
    from database.models import Cadet, CadetFlight, CadetQualification, StatsSnapshot
    from routers.stats import add_snapshot, stats_of

    if db.query(StatsSnapshot.id).first():
        return False
    now = now or datetime.now()
    cadets = db.query(Cadet).all()
    quals, flights = defaultdict(list), defaultdict(list)
    for q in db.query(CadetQualification).all():
        quals[q.cadet_id].append(q)
    for f in db.query(CadetFlight).all():
        flights[f.cadet_id].append(f)

    def classification_on(c, day):
        if not c.classification_dates:
            return c.classification
        passed = [name for name, when in c.classification_dates.items() if when <= day.isoformat()]
        return max(passed, key=CLASSIFICATION_ORDER.index, default=None)

    for week in range(STATS_WEEKS, -1, -1):
        at = now - timedelta(weeks=week)
        day = at.date()
        # Copies, as the classification is the one they had then.
        then = [
            SimpleNamespace(cin=c.cin, first_name=c.first_name, last_name=c.last_name, flight=c.flight, rank=c.rank,
                            date_of_birth=c.date_of_birth, joined_on=c.joined_on,
                            classification=classification_on(c, day))
            for c in cadets if c.joined_on is None or c.joined_on <= day
        ]
        held = {
            c.cin: qual_names_with_flights(
                [q.qual_type for q in quals[c.cin] if q.date_achieved is None or q.date_achieved <= at],
                [f for f in flights[c.cin] if f.date is None or f.date <= day])
            for c in then
        }
        add_snapshot(db, at, stats_of(then, held, day), then, held)
    db.commit()
    return True


def ensure_demo_people(db, people, now: datetime | None = None) -> int:
    """Put the demo's people on the roster, so the pages that look the signed-in
    person up by email find them, and staff can pick them from lists. Returns
    how many were added; anyone already there is left as they are.

    NCOs and SNCOs go on the parade report list too, or the reports page only
    tells them they aren't on it. No email goes out: the demo has it off.

    They get attendance and nothing else. Discipline, appraisals and the like
    stay on the made-up cadets: these are real names on a shared screen."""
    from sqlalchemy import func

    from core import security
    from database.models import Cadet, CadetAttendance, ParadeReportRecipient, Staff, User

    now = now or datetime.now()
    nights = _parade_nights(now, PARADE_NIGHTS)
    added = 0
    for i, person in enumerate(people):
        if db.query(User).filter(User.email == person.email).count():
            continue
        added += 1
        name = {"first_name": person.first_name, "last_name": person.last_name}
        # The same row their first sign-in would make (demo.identity's sub).
        db.add(User(google_id=f"demo-{person.id}", email=person.email, **name))
        model = Staff if person.role == "staff" else Cadet
        cin = (db.query(func.max(model.cin)).scalar() or FIRST_CIN) + 1
        if model is Staff:
            months = [n.strftime("%Y-%m") for n in nights]
            db.add(Staff(cin=cin, rank=person.rank, email=person.email,
                         attendance={m: months.count(m) for m in months}, **name))
        else:
            db.add(Cadet(cin=cin, rank=person.rank, email=person.email, flight=FLIGHTS[i % len(FLIGHTS)],
                         classification="Leading Cadet", date_of_birth=datetime(now.year - 16, 6, 15), **name))
            # Flushed before its attendance, which points at it.
            db.flush()
            db.add_all([CadetAttendance(cadet_id=cin, date=night, register_type="Parade Night",
                                        status="Present Correctly Dressed", unit=UNIT) for night in nights])
            db.add(ParadeReportRecipient(email=person.email.lower(), added_by=security.OWNER_EMAIL, added_at=now))
        db.flush()
    db.commit()
    return added


def schema_is_stale(engine, base) -> bool:
    """True if a table the models have is missing, or an existing one lacks a
    column. A missing table would be made empty by create_all and never
    seeded, since seeding only runs on a database with no cadets."""
    from sqlalchemy import inspect

    insp = inspect(engine)
    if not insp.get_table_names():
        return False  # a new database: create_all builds it and it's seeded
    for table in base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            return True
        have = {c["name"] for c in insp.get_columns(table.name)}
        if not {c.name for c in table.columns} <= have:
            return True
    return False


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    # Loopback by default: the bypass signs anyone in as the owner. The
    # cluster's preview stacks pass 0.0.0.0, where the pod is reachable only
    # from the tailnet (k3s-homelab, ADR 0010).
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite file (default: data/dev.db)")
    ap.add_argument("--reset", action="store_true", help="delete the database first")
    return ap.parse_args(argv)


def main() -> None:
    args = parse_args()

    db_path = args.db.resolve()
    if args.reset:
        db_path.unlink(missing_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    os.environ.update(DEV_ENV)
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    sys.path.insert(0, str(ROOT / "app"))
    demo_file = None
    if os.environ.get("DEMO_PEOPLE_FILE"):
        from core import demo

        # Read before anything is seeded, so a mistake in it shows at once.
        demo_file = demo.load(os.environ["DEMO_PEOPLE_FILE"])
    # Push on with a throwaway key pair, so the settings page shows its toggles.
    # A new pair each run: a device signed up last time just turns it on again.
    if not os.environ.get("VAPID_PRIVATE_KEY"):
        from scripts.gen_vapid_keys import generate

        os.environ["VAPID_PUBLIC_KEY"], os.environ["VAPID_PRIVATE_KEY"] = generate()

    import uvicorn
    from fastapi.testclient import TestClient

    from api import app
    from database.database import Base, SessionLocal, engine

    # create_all, not Alembic: the migrations are written for PostgreSQL, and a
    # throwaway preview database has no history to migrate.
    if schema_is_stale(engine, Base):
        # create_all never adds columns to existing tables, so a database seeded
        # before a model change would 500. It's throwaway data: re-seed it.
        print(f"{db_path} is behind the models — re-seeding")
        engine.dispose()
        db_path.unlink()
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        fresh = seed(db)
    if fresh:
        client, headers = TestClient(app), {"Authorization": "Bearer dev-fake-token"}
        seed_stores(client, headers)
        with SessionLocal() as db:
            seed_stores_history(client, headers, db)
        seed_inspections(client, headers)
        with SessionLocal() as db:
            seed_recruits(client, headers, db)
        with SessionLocal() as db:
            seed_applications(client, headers, db)
        seed_oc_dashboard(client, headers)  # the dev staff login is the OC too (DEV_ENV)
        with SessionLocal() as db:
            seed_audit(client, headers, db)
        with SessionLocal() as db:
            seed_push(db)
        with SessionLocal() as db:
            seed_nco_chart(db)
        with SessionLocal() as db:
            seed_assistant(db)
        with SessionLocal() as db:
            seed_programme(db)
        with SessionLocal() as db:
            seed_programme_builder(client, headers, {"Authorization": "Bearer dev-fake-token:nco"}, db)
        seed_session_bank(client, headers)
        seed_theory_custom(client, headers)
        with SessionLocal() as db:
            seed_check_ins(client, headers, db)
        with SessionLocal() as db:
            seed_nco_notes(client, headers, db)
            seed_discipline(client, headers, db)
            seed_training(client, headers, db)
        with SessionLocal() as db:
            seed_drill(client, headers, db)
            seed_staff_compliance(db)
        print(f"seeded {db_path}")
    else:
        print(f"using existing {db_path} (--reset to start over)")
        with SessionLocal() as db:
            if ensure_dev_cadet(db):
                print("added the portal's dev cadet, Cdt Kian Ashworth")

    if demo_file:
        from core import security
        from routers import demo as demo_router

        with SessionLocal() as db:
            print(f"demo: {ensure_demo_people(db, demo_file.people)} people added")
        security.OC_EMAIL = ",".join([security.OC_EMAIL, *(p.email for p in demo_file.people if p.oc)])
        app.include_router(demo_router.router)
        # Last: the seeding above signs in with the dev token, which stops
        # working here.
        demo.enable(demo_file)
        print(f"demo sign-in on for {len(demo_file.people)} people")

    # After the demo's people, so they're on the reports and counted in the past
    # as they are now.
    with SessionLocal() as db:
        if fresh:
            seed_parade_reports(db)
        if seed_stats_history(db):
            print(f"seeded {STATS_WEEKS} weeks of stats history")

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
