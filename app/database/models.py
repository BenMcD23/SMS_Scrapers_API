from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import backref, relationship

from database.database import Base


class Cadet(Base):
    __tablename__ = "Cadets"

    cin         = Column(BigInteger, primary_key=True)  # CIN is the real ID, no autoincrement
    first_name  = Column(Text, nullable=False)
    last_name   = Column(Text, nullable=False)
    email       = Column(Text, nullable=True)
    # Mobile the cadet gets parade-night texts on. Owned by the cadet — they set
    # it themselves on the portal — so nothing scraped ever overwrites it.
    phone_number = Column(Text, nullable=True)
    # Parents'/guardians' addresses, ";"-separated. The cadet scraper adds
    # Bader's next-of-kin addresses; the OC can add more on the OC dashboard. It
    # only ever adds, so nothing the OC typed is lost.
    parent_emails = Column(Text, nullable=True)
    # The cadet's own contact methods as Bader lists them on their profile:
    # [{"method": "Mobile Phone", "detail": "07700900000"}, ...]. None until a
    # scrape has read them. Kept apart from email/phone_number above, which
    # come from Workspace and the cadet themselves; this is what Bader holds,
    # and that is what the contact audit checks.
    contact_methods = Column(JSON, nullable=True)
    # When the scraper last read the Contacts tab. None means never, so the
    # audit can say "not checked" rather than "no parent contacts".
    contacts_checked_at = Column(DateTime, nullable=True)

    date_of_birth = Column(DateTime, nullable=True)
    rank          = Column(Text, nullable=True)
    flight        = Column(Text, nullable=True)
    banned        = Column(Boolean, nullable=False, default=False, server_default="0")
    classification = Column(Text, nullable=True)  # highest classification passed, e.g. "Leading Cadet"
    # From the Volunteer Portal sync: when they joined this squadron, and the
    # date each classification was passed ({"Leading Cadet": "2025-07-16", ...}).
    joined_on            = Column(Date, nullable=True)
    classification_dates = Column(JSON, nullable=True)
    # When the quali scraper first ran without finding this cadet on SMS;
    # cleared when they're seen again. Nothing is deleted automatically (a
    # misread page must never cost a cadet their records): the overview flags
    # them and staff remove them (DELETE /cadets/{cin}).
    missing_since        = Column(DateTime, nullable=True)

    qualifications    = relationship("CadetQualification", back_populates="cadet")
    cadet_events      = relationship("CadetEvent",         back_populates="cadet")
    assessment_sheets = relationship("AssessmentSheet",    back_populates="cadet")
    stores_orders     = relationship("StoresOrder",        back_populates="cadet")
    item_issuances    = relationship("StoresItemIssuance", back_populates="cadet", cascade="all, delete-orphan")
    badge_orders      = relationship("BadgeOrder",         back_populates="cadet")
    medical           = relationship("CadetMedical",       back_populates="cadet", cascade="all, delete-orphan")
    dietary           = relationship("CadetDietary",       back_populates="cadet", cascade="all, delete-orphan")
    theory_progress   = relationship("CadetTheoryProgress", back_populates="cadet", cascade="all, delete-orphan")
    theory_lessons    = relationship("CadetTheoryLesson", back_populates="cadet", cascade="all, delete-orphan")
    absences          = relationship("CadetAbsence",         back_populates="cadet", cascade="all, delete-orphan")
    attendance        = relationship("CadetAttendance",      back_populates="cadet", cascade="all, delete-orphan")
    check_ins         = relationship("CadetCheckIn",         back_populates="cadet", cascade="all, delete-orphan")
    whts              = relationship("CadetWht",             back_populates="cadet", cascade="all, delete-orphan")
    leaving_process   = relationship("CadetLeavingProcess",  back_populates="cadet", uselist=False, cascade="all, delete-orphan")
    nco_chart_entry   = relationship("NcoChartEntry", back_populates="cadet", uselist=False,
                                     cascade="all, delete-orphan")
    appointment_application = relationship("AppointmentApplication", back_populates="cadet", uselist=False,
                                           cascade="all, delete-orphan")
    appraisals        = relationship("NcoAppraisal",          back_populates="cadet", cascade="all, delete-orphan")
    appraisal_reminders = relationship("NcoAppraisalReminder", back_populates="cadet", cascade="all, delete-orphan")
    portal_data       = relationship("CadetPortalData",       back_populates="cadet", cascade="all, delete-orphan")
    flights           = relationship("CadetFlight",           back_populates="cadet", cascade="all, delete-orphan",
                                     order_by="CadetFlight.date.desc()")
    activity_log_enrolment = relationship("ActivityLogEnrolment", back_populates="cadet", uselist=False,
                                          cascade="all, delete-orphan")
    activity_logs     = relationship("ActivityLog", back_populates="cadet", cascade="all, delete-orphan")
    drill_lessons     = relationship("CadetDrillLesson", back_populates="cadet", cascade="all, delete-orphan")
    drill_tests       = relationship("CadetDrillTest",   back_populates="cadet", cascade="all, delete-orphan")
    contacts          = relationship("CadetContact", back_populates="cadet", cascade="all, delete-orphan",
                                     order_by="CadetContact.position")

class RemovedCadet(Base):
    """A cadet staff removed after they left SMS. The quali scraper skips these
    CINs, so a cadet Bader still lists for a while isn't added straight back."""
    __tablename__ = "Removed_Cadets"

    cin        = Column(BigInteger, primary_key=True)
    first_name = Column(Text, nullable=True)
    last_name  = Column(Text, nullable=True)
    removed_at = Column(DateTime, nullable=False)
    removed_by = Column(Text, nullable=True)


class Staff(Base):
    """Squadron staff (CFAV) roster scraped from SMS (staff/default.aspx)."""
    __tablename__ = "Staff"

    cin        = Column(BigInteger, primary_key=True)  # CIN is the real ID
    first_name = Column(Text, nullable=False)
    last_name  = Column(Text, nullable=False)
    rank       = Column(Text, nullable=True)
    email      = Column(Text, nullable=True)
    address    = Column(Text, nullable=True)  # current address from SMS profile
    # Mobile for parade-night texts, set by the member themselves in Settings.
    # Not scraped — SMS doesn't carry it — so a scraper run never clears it.
    phone_number = Column(Text, nullable=True)
    attendance = Column(JSON, nullable=True)  # {"YYYY-MM": PC+PI} per month this year

    # Row-level register history, separate from the monthly `attendance` counts
    # above (which come from the unit-wide staff attendance report).
    attendance_records = relationship("StaffAttendance", back_populates="staff", cascade="all, delete-orphan")
    portal_data        = relationship("StaffPortalData", back_populates="staff", cascade="all, delete-orphan")
    compliance_alerts  = relationship("StaffComplianceAlert", back_populates="staff", cascade="all, delete-orphan")


QUALIFICATION_TYPES = (
    "duke_of_edinburgh", "first_aid", "leadership", "cyber", "radio",
    "road_marching", "space", "music", "flying_badge", "fieldcraft",
    "shooting", "presentation_skills", "moi", "swimming_proficiency",
    "climatic_injuries"
)

class CadetQualification(Base):
    __tablename__ = "Cadet_Qualifications"

    id      = Column(Integer, primary_key=True, autoincrement=True)
    cadet_id = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False)
    qual_type = Column(Text, nullable=False)  # one of QUALIFICATION_TYPES
    status   = Column(Text, nullable=False)   # "blue" | "bronze..." | "false, basic, intermediate... - for swimming" | "true/false"
    date_achieved = Column(DateTime, nullable=True)
    date_expires  = Column(DateTime, nullable=True)
    # None = never checked / not on the attachment watch list; set by the
    # cadet-quali scraper for watched quals (see Attachment_Check_Quals).
    has_attachment = Column(Boolean, nullable=True)
    # Set the first time this qualification is included in the 3-month pre-expiry
    # alert email, so each cadet+qualification is only ever notified once.
    expiry_alert_sent_at = Column(DateTime, nullable=True)

    cadet = relationship("Cadet", back_populates="qualifications")

    # One row per qualification: the scraper updates it in place. The unique
    # index also serves every "this cadet's qualifications" lookup.
    __table_args__ = (UniqueConstraint("cadet_id", "qual_type", name="uq_cadet_qualification"),)


class AttachmentCheckQual(Base):
    """A qualification name (exact Bader text) the cadet-quali scraper should
    check for proof attachments, e.g. "Blue Leadership"."""
    __tablename__ = "Attachment_Check_Quals"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    qual_name = Column(Text, nullable=False, unique=True)


class CadetMedical(Base):
    __tablename__ = "Cadet_Medical"

    id            = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id      = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    allergy_name  = Column(Text,       nullable=False)
    auto_injector = Column(Text,       nullable=False, default="No", server_default="No")
    severity      = Column(Text,       nullable=True)
    details       = Column(Text,       nullable=True)

    cadet = relationship("Cadet", back_populates="medical")


class CadetDietary(Base):
    __tablename__ = "Cadet_Dietary"

    id       = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    name     = Column(Text,       nullable=False)
    details  = Column(Text,       nullable=True)

    cadet = relationship("Cadet", back_populates="dietary")


class CadetContact(Base):
    """A parent, guardian or other contact from the Contacts tab of a cadet's
    Bader profile. Replaced wholesale each time the tab is read."""
    __tablename__ = "Cadet_Contacts"

    id           = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id     = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    position     = Column(Integer,    nullable=False, default=0)  # Bader's order
    name         = Column(Text,       nullable=False)
    title        = Column(Text,       nullable=True)
    # Named for Bader's column; the attribute can't be "relationship", which
    # would hide SQLAlchemy's relationship() in this class body.
    relation     = Column("relationship", Text, nullable=True)  # "Mother", "Grandparent", ...
    next_of_kin  = Column(Boolean,    nullable=False, default=False)
    # Same shape as Cadet.contact_methods.
    contact_methods = Column(JSON,    nullable=False, default=list)

    cadet = relationship("Cadet", back_populates="contacts")


class CadetTheoryProgress(Base):
    """Marks that a cadet has completed the *theory* element of a lesson but not
    necessarily the formal assessment/qualification yet — so part-finished
    progress is visible before it lands in the scraped Bader qualifications.

    ``lesson_key`` is one of ``core.theory_lessons.THEORY_LESSONS``. One row per
    cadet+lesson (enforced by the unique constraint); its presence means the
    theory is done.
    """
    __tablename__ = "Cadet_Theory_Progress"

    id           = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id     = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False)
    lesson_key   = Column(Text,       nullable=False)  # one of core.theory_lessons keys
    completed_at = Column(DateTime,   nullable=False)
    recorded_by  = Column(Text,       nullable=True)   # email of the staff member who marked it

    cadet = relationship("Cadet", back_populates="theory_progress")

    __table_args__ = (
        UniqueConstraint("cadet_id", "lesson_key", name="uq_theory_cadet_lesson"),
    )


class CadetTheoryLesson(Base):
    """One lesson of a subject that a cadet has had. ``part`` is 1 to the
    subject's ``parts`` in ``core.theory_lessons``.

    Once every part is in, ``core.theory_progress`` writes the subject's
    ``CadetTheoryProgress`` row, so everything that reads "subject taught" (the
    classification day planner, stats) keeps reading that one table.
    ``recorded_by`` is the staff member's email, or ``QR check-in`` when the
    cadet scanned the lesson's code."""
    __tablename__ = "Cadet_Theory_Lessons"

    id          = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id    = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False)
    lesson_key  = Column(Text,       nullable=False)
    part        = Column(Integer,    nullable=False)
    attended_at = Column(DateTime,   nullable=False)
    recorded_by = Column(Text,       nullable=True)

    cadet = relationship("Cadet", back_populates="theory_lessons")

    __table_args__ = (
        UniqueConstraint("cadet_id", "lesson_key", "part", name="uq_theory_lesson_cadet_part"),
    )


class TheorySection(Base):
    """A heading on the QR codes page that staff added, beside the built-in
    Badges, Leading and Senior/Master in core/theory_lessons.py. Its subjects
    store its name in ``TheorySubject.category``; renaming it renames theirs."""
    __tablename__ = "Theory_Sections"

    id         = Column(Integer,  primary_key=True, autoincrement=True)
    name       = Column(Text,     nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False)


class TheorySubject(Base):
    """A subject staff added, with a check-in QR code per lesson: anything
    taught over one or more lessons that cadets scan in to (a badge's theory, a
    squadron course). Merged with the built-in syllabus by
    core/theory_catalogue.py, so check-in, progress and recording treat both
    alike.

    ``key`` is what lesson rows store, so it never changes; ``parts`` only ever
    goes up, because a lesson's code may already be on a slide. A subject with
    lessons recorded is retired (``active``), not deleted."""
    __tablename__ = "Theory_Subjects"

    id         = Column(Integer,  primary_key=True, autoincrement=True)
    key        = Column(Text,     nullable=False, unique=True)
    name       = Column(Text,     nullable=False)
    category   = Column(Text,     nullable=False)  # "Badges" or a TheorySection name
    parts      = Column(Integer,  nullable=False, default=1)
    active     = Column(Boolean,  nullable=False, default=True, server_default="1")
    created_at = Column(DateTime, nullable=False)
    created_by = Column(Text,     nullable=True)


class TheoryLessonCode(Base):
    """The check-in code for one lesson of a staff-added subject. Generated once
    and kept for good, like the built-in ones in core/lesson_codes.py: it's on
    someone's slides. Unique across both sets.

    Not the ``Theory_Lesson_Codes`` table migration u1q2r3c4o5d6 dropped: that
    held the built-in codes, which moved to source so no restore could change
    them. These live here because staff make them at run time."""
    __tablename__ = "Theory_Subject_Codes"

    id          = Column(Integer,  primary_key=True, autoincrement=True)
    subject_key = Column(Text,     nullable=False)
    part        = Column(Integer,  nullable=False)
    code        = Column(Text,     nullable=False, unique=True)
    created_at  = Column(DateTime, nullable=False)

    __table_args__ = (UniqueConstraint("subject_key", "part", name="uq_theory_subject_code_part"),)


class CadetAbsence(Base):
    """A booked absence scraped from Bader's unit absences page. The scraper
    full-replaces this table each run, so it only ever holds current + future
    absences (the ones Bader still shows). A cadet is "absent" for an inspection
    date D when some row has date_from <= D <= date_to."""
    __tablename__ = "Cadet_Absences"

    id         = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id   = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    date_from  = Column(DateTime,   nullable=False)
    date_to    = Column(DateTime,   nullable=False)
    reason     = Column(Text,       nullable=True)
    scraped_at = Column(DateTime,   nullable=False)

    cadet = relationship("Cadet", back_populates="absences")


class CadetAttendance(Base):
    """One row of a cadet's Bader attendance register (Service Record →
    Attendance), scraped by the cadet-quali scraper. Bader's history is
    append-only, so the scraper full-replaces a cadet's rows each run rather
    than merging — no dedup or update logic needed."""
    __tablename__ = "Cadet_Attendance"

    id            = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id      = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    date          = Column(DateTime,   nullable=False)
    register_type = Column(Text,       nullable=True)  # e.g. "Parade Night"
    status        = Column(Text,       nullable=True)  # e.g. "Present Correctly Dressed", "Absent"
    unit          = Column(Text,       nullable=True)  # unit attended

    cadet = relationship("Cadet", back_populates="attendance")


class CadetCheckIn(Base):
    """A cadet marked in on a night before the Bader register is done: they
    scanned the squadron's check-in QR code or tapped its NFC tag on the
    portal, or an NCO ticked them in on the SMS site.

    Kept apart from CadetAttendance on purpose. That table is Bader's register,
    full-replaced by the scraper; this is only a head count for the night (the
    session planner ticks these cadets), and the scraped register stays the
    record of who attended."""
    __tablename__ = "Cadet_Check_Ins"
    __table_args__ = (UniqueConstraint("cadet_id", "date", name="uq_cadet_check_in_night"),)

    id            = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id      = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    date          = Column(Date,       nullable=False, index=True)  # the UK night
    checked_in_at = Column(DateTime,   nullable=False)              # UK local time, naive like the rest
    # Name of the NCO or staff member who ticked them in; None when the cadet
    # checked themselves in with the code.
    checked_in_by = Column(Text,       nullable=True)

    cadet = relationship("Cadet", back_populates="check_ins")


class CheckInSettings(Base):
    """The squadron's check-in code: what the printed QR code and the NFC tag
    on the door open (the portal's /check-in/<code>). One row, made on first
    use. Staff change it if it gets passed round, which retires every printed
    copy at once."""
    __tablename__ = "Check_In_Settings"

    id         = Column(Integer,  primary_key=True, autoincrement=True)
    code       = Column(Text,     nullable=False)
    changed_at = Column(DateTime, nullable=False)
    changed_by = Column(Text,     nullable=True)  # email of the staff member who last made a new one


class CadetWht(Base):
    """One weapon handling test from the cadet's Bader profile (Qualifications &
    Awards → Weapon Handling Tests), scraped by the cadet-quali scraper. Every
    test is kept, expired ones too, so the audit can show who has lapsed. Like
    attendance, a cadet's rows are full-replaced on each run that reads any."""
    __tablename__ = "Cadet_WHTs"

    id           = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id     = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    weapon       = Column(Text,       nullable=False)  # e.g. "L98A2", "Scorpion (single shot)"
    date_passed  = Column(Date,       nullable=False)
    date_expires = Column(Date,       nullable=True)
    awarded_by   = Column(Text,       nullable=True)

    cadet = relationship("Cadet", back_populates="whts")


class CadetPortalData(Base):
    """One Volunteer Portal data set for a cadet (flying history, fieldcraft, ...),
    exactly as the portal returned it — the import's raw copy. What the squadron
    uses is written into the normal tables from it (flights, theory progress,
    join and classification dates); see routers/volunteer_portal.py."""
    __tablename__ = "Cadet_Portal_Data"
    __table_args__ = (UniqueConstraint("cadet_id", "dataset"),)

    id        = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id  = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    dataset   = Column(Text,       nullable=False)  # one of volunteer_portal.DATASETS
    data      = Column(JSON,       nullable=False)
    synced_at = Column(DateTime,   nullable=False)

    cadet = relationship("Cadet", back_populates="portal_data")


class StaffPortalData(Base):
    """One Volunteer Portal data set for a staff member (DBS, BPSS, mandatory
    training), exactly as the portal returned it. core/staff_compliance.py
    reads what's due from it; nothing else is written from it."""
    __tablename__ = "Staff_Portal_Data"
    __table_args__ = (UniqueConstraint("staff_id", "dataset"),)

    id        = Column(Integer,    primary_key=True, autoincrement=True)
    staff_id  = Column(BigInteger, ForeignKey("Staff.cin", ondelete="CASCADE"), nullable=False, index=True)
    dataset   = Column(Text,       nullable=False)  # one of volunteer_portal.STAFF_DATASETS
    data      = Column(JSON,       nullable=False)
    synced_at = Column(DateTime,   nullable=False)

    staff = relationship("Staff", back_populates="portal_data")


class StaffComplianceAlert(Base):
    """That a staff member was emailed about one compliance item reaching a
    stage, so the weekly job tells them once per stage. Keyed on the expiry
    date too: renewing it gives a new date, and the next lapse is alerted afresh."""
    __tablename__ = "Staff_Compliance_Alerts"
    __table_args__ = (UniqueConstraint("staff_id", "item", "expires_on", "stage"),)

    id         = Column(Integer,    primary_key=True, autoincrement=True)
    staff_id   = Column(BigInteger, ForeignKey("Staff.cin", ondelete="CASCADE"), nullable=False, index=True)
    item       = Column(Text,       nullable=False)  # core.staff_compliance item key, e.g. "dbs"
    expires_on = Column(Date,       nullable=False)
    stage      = Column(Text,       nullable=False)  # "expiring" | "expired"
    sent_at    = Column(DateTime,   nullable=False)

    staff = relationship("Staff", back_populates="compliance_alerts")


class CadetFlight(Base):
    """One flight or simulator session from the cadet's Volunteer Portal flying
    record. Replaced wholesale on each sync that returns a record."""
    __tablename__ = "Cadet_Flights"

    id       = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    date     = Column(Date,       nullable=False)
    activity = Column(Text,       nullable=False)  # "powered" | "gliding" | "simulator"
    aircraft = Column(Text,       nullable=True)   # "Tutor", "Viking", "PTT", ...
    category = Column(Text,       nullable=True)   # portal's AEF category: "AEF", "VGS", "PTT", "Military"
    duty     = Column(Text,       nullable=True)   # "Blue ATP", "GIF", "AEF", ...
    sortie   = Column(Text,       nullable=True)
    unit     = Column(Text,       nullable=True)   # flying unit, e.g. "11 AEF (RAF Leeming)"
    minutes  = Column(Integer,    nullable=True)

    cadet = relationship("Cadet", back_populates="flights")


class NcoChartEntry(Base):
    """What the OC set by hand on the NCO organisation chart: a flight to show
    someone in that isn't the one on their record, and a photo for someone the
    website has none of. Kept off ``Cadets`` so the scraper never overwrites
    either, and so nothing else mistakes the chart's flight for the real one.
    No row means the chart is all automatic for that NCO.
    """
    __tablename__ = "Nco_Chart_Entries"

    cadet_id   = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"),
                        primary_key=True, autoincrement=False)
    flight     = Column(Text,        nullable=True)   # None follows the cadet's record
    photo      = Column(LargeBinary, nullable=True)   # webp; None falls back to the website's
    photo_at   = Column(DateTime,    nullable=True)   # when it was uploaded; versions its URL

    cadet = relationship("Cadet", back_populates="nco_chart_entry")


class CadetLeavingProcess(Base):
    """An open leaving process for a lapsed cadet.

    The OC emails the parents from their own mailbox (the site only supplies the
    addresses) and records it here; ``sent_at`` starts the two-week notice
    clock. One open row per cadet — the row's existence *is* the "parents
    notified" state, and deleting it is how the OC cancels when a cadet comes
    back. The status the UI shows (waiting / ready) is derived from ``sent_at``,
    never stored, so a countdown can't go stale.
    """
    __tablename__ = "Cadet_Leaving_Process"

    id        = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id  = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"),
                       nullable=False, unique=True)
    sent_at   = Column(DateTime,   nullable=False)   # when the OC said they'd sent the query
    sent_to   = Column(Text,       nullable=False)   # parent addresses at that moment
    reply_to  = Column(Text,       nullable=True)    # unused since the site stopped sending the query
    sent_by   = Column(Text,       nullable=True)    # OC email, for the audit trail
    # The adjutant is emailed once to remove the cadet; these record that.
    adj_requested_at = Column(DateTime, nullable=True)
    adj_requested_by = Column(Text,     nullable=True)
    adj_sent_to      = Column(Text,     nullable=True)

    cadet = relationship("Cadet", back_populates="leaving_process")


class AppointmentApplication(Base):
    """A staff cadet or uniformed adult staff application being walked through
    its checklist (``core.appointments`` defines the steps).

    A staff cadet application belongs to a cadet on the roster (one each). An
    adult applicant isn't on SMS until HQ appoints them, so theirs is just a
    name. ``steps`` maps each ticked step's key to ``{"at", "by"}``; an unticked
    step has no key. Completion is derived from it unless staff marked the
    application complete by hand (``completed_at``/``completed_by``): one that
    finished before SMS tracked it, or a step the Wing waived.
    """
    __tablename__ = "Appointment_Applications"

    id             = Column(Integer,    primary_key=True, autoincrement=True)
    kind           = Column(Text,       nullable=False)   # "staff_cadet" | "uniformed"
    cadet_id       = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"),
                            nullable=True, unique=True)
    applicant_name = Column(Text,       nullable=True)    # uniformed only
    route          = Column(Text,       nullable=True)    # uniformed only: "snco" | "cfc"
    notes          = Column(Text,       nullable=True)
    steps          = Column(JSON,       nullable=False, default=dict)
    started_at     = Column(DateTime,   nullable=False)
    started_by     = Column(Text,       nullable=True)
    completed_at   = Column(DateTime,   nullable=True)    # marked complete by hand
    completed_by   = Column(Text,       nullable=True)

    cadet = relationship("Cadet", back_populates="appointment_application")


class StaffAttendance(Base):
    """One row of a staff member's Bader attendance register (Service Record →
    Attendance). Full-replaced per person each run, same as CadetAttendance."""
    __tablename__ = "Staff_Attendance"

    id            = Column(Integer,    primary_key=True, autoincrement=True)
    staff_id      = Column(BigInteger, ForeignKey("Staff.cin", ondelete="CASCADE"), nullable=False, index=True)
    date          = Column(DateTime,   nullable=False)
    register_type = Column(Text,       nullable=True)
    status        = Column(Text,       nullable=True)
    unit          = Column(Text,       nullable=True)

    staff = relationship("Staff", back_populates="attendance_records")


class InspectionSheet(Base):
    """A submitted inspection marking sheet. ``data`` is the full per-cadet JSON
    (score, comments, absent flag, awol flag) as sent by the inspection page."""
    __tablename__ = "Inspection_Sheets"

    id           = Column(Integer,  primary_key=True, autoincrement=True)
    date         = Column(DateTime, nullable=False)  # the parade/inspection date
    submitted_by = Column(Text,     nullable=True)
    submitted_at = Column(DateTime, nullable=False)
    data         = Column(JSON,     nullable=False)


class InspectionCommentAlias(Base):
    """A tidy-up merge of the inspection quick-pick list: the comment typed as
    ``alias`` (normalised, see core.comment_text.normalise) is offered as
    ``into`` from now on. Saved sheets are never rewritten, so a completed
    inspection keeps the words that were typed on the night."""
    __tablename__ = "Inspection_Comment_Aliases"
    __table_args__ = (UniqueConstraint("uniform", "region", "type", "alias", name="uq_inspection_comment_alias"),)

    id      = Column(Integer, primary_key=True, autoincrement=True)
    uniform = Column(Text, nullable=False)
    region  = Column(Text, nullable=False)
    type    = Column(Text, nullable=False)  # "fault" | "positive"
    alias   = Column(Text, nullable=False)
    into    = Column(Text, nullable=False)


class AssessmentDraft(Base):
    """An assessment or inspection sheet someone is still filling in, one per
    person per kind of sheet. The sheets otherwise lived only in the browser,
    so a cleared cache, an iPhone home-screen app losing its storage or a
    different phone lost the work. ``data`` is the page's own form state, kept
    as it sends it and only read back by the same person. ``saved_at`` is the
    page's clock when it saved, compared against the phone's own copy."""
    __tablename__ = "Assessment_Drafts"
    __table_args__ = (UniqueConstraint("owner", "kind", name="uq_assessment_draft_owner_kind"),)

    id         = Column(Integer,  primary_key=True, autoincrement=True)
    owner      = Column(Text,     nullable=False)  # the assessor's email, lower-cased
    kind       = Column(Text,     nullable=False)  # "inspection", "leadership", "radio", "space", "moi"
    data       = Column(JSON,     nullable=False)
    saved_at   = Column(Text,     nullable=True)
    updated_at = Column(DateTime, nullable=False)


class Event317(Base):
    __tablename__ = "317_Events"

    id             = Column(Integer, primary_key=True, autoincrement=True)
    title          = Column(Text, nullable=False)
    reference      = Column(Text, nullable=False)
    adult_ic       = Column(Text, nullable=False)
    contact_number = Column(BigInteger, nullable=False)
    date_from      = Column(DateTime, nullable=False)
    date_to        = Column(DateTime, nullable=False)
    location_id    = Column(Integer, ForeignKey("Location.id"), nullable=False, index=True)
    cost           = Column(Float, nullable=False)
    dress          = Column(Text, nullable=False)
    description    = Column(Text, nullable=False)
    category       = Column(Text, nullable=True)  # Bader's activity category, e.g. "Road Marching"

    location = relationship("Location", back_populates="events")


class Location(Base):
    __tablename__ = "Location"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    first_line = Column(Text, nullable=False)
    postcode   = Column(Text, nullable=False)

    events = relationship("Event317", back_populates="location")


class AllEvent(Base):
    __tablename__ = "All_Events"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    title     = Column(Text, nullable=False)
    parent_id = Column(Integer, ForeignKey("All_Events.id", ondelete="CASCADE"), nullable=True, index=True)
    # Off the event's detail page, so only set on parent events; None when the
    # page couldn't be read this run.
    bader_event_id = Column(Text, nullable=True)
    category       = Column(Text, nullable=True)

    cadet_events = relationship("CadetEvent", back_populates="event")
    sub_apps     = relationship(
        "AllEvent",
        backref=backref("parent", remote_side=[id]),
        foreign_keys=[parent_id],
    )


class CadetEvent(Base):
    __tablename__ = "Cadet_Events"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    event_id  = Column(Integer, ForeignKey("All_Events.id", ondelete="CASCADE"), nullable=False, index=True)
    cadet_id  = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False)

    cadet = relationship("Cadet", back_populates="cadet_events")
    event = relationship("AllEvent", back_populates="cadet_events")

    __table_args__ = (UniqueConstraint("cadet_id", "event_id", name="uq_cadet_event"),)


class FlyingEvent(Base):
    """An AEF or gliding event whose paperwork (TG 21, TG 23, AV Med) is being
    tracked. Unlike All_Events this outlives the scrape: it's keyed on Bader's
    event id and only goes away on its own if nothing was ever ticked off;
    once something has, it stays until staff close it by hand."""
    __tablename__ = "Flying_Events"

    id             = Column(Integer,  primary_key=True, autoincrement=True)
    bader_event_id = Column(Text,     nullable=False, unique=True)
    title          = Column(Text,     nullable=False)
    category       = Column(Text,     nullable=False)
    date_from      = Column(DateTime, nullable=True)
    date_to        = Column(DateTime, nullable=True)
    on_bader       = Column(Boolean,  nullable=False, default=True)  # False once the scrape stops finding it
    created_at     = Column(DateTime, nullable=False)
    last_seen_at   = Column(DateTime, nullable=False)

    cadets = relationship("FlyingPaperwork", back_populates="event", cascade="all, delete-orphan")


class FlyingPaperwork(Base):
    """One cadet's paperwork for one flying event."""
    __tablename__ = "Flying_Paperwork"
    __table_args__ = (UniqueConstraint("flying_event_id", "cadet_id"),)

    id              = Column(Integer,    primary_key=True, autoincrement=True)
    flying_event_id = Column(Integer,    ForeignKey("Flying_Events.id", ondelete="CASCADE"), nullable=False, index=True)
    cadet_id        = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    on_event        = Column(Boolean,    nullable=False, default=True)  # False once Bader drops them from it
    tg21            = Column(Boolean,    nullable=False, default=False)
    tg23            = Column(Boolean,    nullable=False, default=False)
    av_med          = Column(Boolean,    nullable=False, default=False)
    updated_at      = Column(DateTime,   nullable=True)
    updated_by      = Column(Text,       nullable=True)

    event = relationship("FlyingEvent", back_populates="cadets")
    cadet = relationship("Cadet")


class BanNotification(Base):
    """One row per (banned cadet, event) we've already emailed staff about, so
    the same pairing is never alerted twice. Keyed on the event *title* rather
    than a Cadet_Events FK because those rows are wiped and recreated on every
    event scrape — the title is the only stable identity across runs."""
    __tablename__ = "Ban_Notifications"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    cadet_id    = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False)
    event_title = Column(Text, nullable=False)
    notified_at = Column(DateTime, nullable=False)

    __table_args__ = (
        UniqueConstraint("cadet_id", "event_title", name="uq_ban_notif_cadet_event"),
    )


# ─── Assessment ───────────────────────────────────────────────────────────────

ASSESSMENT_TYPES = ("Blue Leadership", "first_aid", "radio")

class AssessmentSheet(Base):
    """
    One row per completed assessment.

    `fields` stores the assessment-specific scores/results as a dict, e.g.:
        Leadership:  {"command_task": 4, "nav_ex": 3, "overall": "pass"}
        First Aid:   {"scenario_1": "pass", "bandaging": 3, "overall": "pass"}
        Radio:       {"voice_procedure": 4, "net_control": "pass"}

    Adding a new assessment type never requires a schema change.
    """
    __tablename__ = "Assessment_Sheets"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    assessment_type = Column(Text, nullable=False)   # "leadership" | "first_aid" | "radio"
    fields          = Column(JSON, nullable=False, default=dict)
    pdf_data        = Column(LargeBinary, nullable=True)   # generated PDF blob
    pdf_mime_type   = Column(Text, nullable=True, default="application/pdf")
    created_at      = Column(DateTime, nullable=False)
    uploaded        = Column(Boolean, nullable=False, default=False, server_default="0")
    uploaded_at     = Column(DateTime, nullable=True)

    # Optional supporting document (currently only used by MOI — the lesson
    # plan submitted for that lesson). Stored separately from `pdf_data` so
    # the rendered assessment sheet and the lesson plan stay independently
    # editable/replaceable; they're only concatenated at view/upload time.
    lesson_plan_pdf      = Column(LargeBinary, nullable=True)
    lesson_plan_filename = Column(Text, nullable=True)

    cadet_id  = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    assessor_id = Column(Integer, ForeignKey("Users.id"), nullable=False, index=True)  # the user who did it

    cadet    = relationship("Cadet", back_populates="assessment_sheets")
    assessor = relationship("User",  back_populates="assessment_sheets")


# ─── User tables ──────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "Users"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    google_id = Column(Text, unique=True, nullable=False, index=True)
    email     = Column(Text, nullable=False)
    first_name = Column(Text, nullable=True)
    last_name  = Column(Text, nullable=True)
    # The pages this person pinned to the top of the SMS site's menu and the
    # phone's bottom bar, in order (paths like "/stores/badges/orders"). On the
    # account rather than in a browser so they follow them to any device.
    # NULL means never chosen, so the site shows the role's defaults.
    nav_pins   = Column(JSON, nullable=True)

    bader_credentials  = relationship("BaderCredentials", back_populates="user",
                                       uselist=False, cascade="all, delete-orphan")
    signature          = relationship("UserSignature", back_populates="user",
                                       uselist=False, cascade="all, delete-orphan")
    assessment_sheets  = relationship("AssessmentSheet", back_populates="assessor")
    profile            = relationship("UserProfile", back_populates="user",
                                       uselist=False, cascade="all, delete-orphan")
    stores_orders      = relationship("StoresOrder",        back_populates="user")
    item_issuances     = relationship("StoresItemIssuance", back_populates="user", cascade="all, delete-orphan")
    committee_requests = relationship("CommitteeRequest",   back_populates="requester")
    session_plans      = relationship("SessionPlan",        back_populates="author",
                                       cascade="all, delete-orphan")
    nco_holidays       = relationship("NcoHoliday",         back_populates="user",
                                       cascade="all, delete-orphan")
    nco_appraisals     = relationship("NcoAppraisal",       back_populates="author")


class BaderCredentials(Base):
    __tablename__ = "Bader_Credentials"

    id               = Column(Integer, primary_key=True, autoincrement=True)
    user_id          = Column(Integer, ForeignKey("Users.id", ondelete="CASCADE"),
                               unique=True, nullable=False)
    role_username    = Column(Text, nullable=True)
    role_password    = Column(Text, nullable=True)
    personal_username = Column(Text, nullable=True)
    personal_password = Column(Text, nullable=True)

    user = relationship("User", back_populates="bader_credentials")


class UserSignature(Base):
    __tablename__ = "User_Signatures"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    user_id   = Column(Integer, ForeignKey("Users.id", ondelete="CASCADE"),
                        unique=True, nullable=False)
    image_data = Column(LargeBinary, nullable=False)
    mime_type  = Column(Text, nullable=False, default="image/png")

    user = relationship("User", back_populates="signature")

# For F1771e
class UserProfile(Base):
    __tablename__ = "User_Profiles"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    user_id     = Column(Integer, ForeignKey("Users.id", ondelete="CASCADE"),
                          unique=True, nullable=False)

    rank        = Column(Text, nullable=True)
    initials    = Column(Text, nullable=True)
    surname     = Column(Text, nullable=True)
    jpa_number  = Column(Text, nullable=True)
    appointment = Column(Text, nullable=True)
    sqn_vgs_no  = Column(Text, nullable=True)
    wing_ccf    = Column(Text, nullable=True)

    # Editable fields
    home_address  = Column(Text, nullable=True)
    car_reg       = Column(Text, nullable=True)
    assessor_name = Column(Text, nullable=True)

    # Bank details for committee-request reimbursements. Fernet-encrypted at rest
    # (see core.crypto), like Bader_Credentials — never returned outside the
    # owner's own /settings/user-profile response or the payment email body.
    bank_account_name   = Column(Text, nullable=True)
    bank_sort_code      = Column(Text, nullable=True)
    bank_account_number = Column(Text, nullable=True)

    user = relationship("User", back_populates="profile")


class DashboardLayout(Base):
    """One user's saved arrangement of a dashboard: the section order of the
    OC dashboard ("oc"), or the panels of the OC's custom dashboard
    ("oc-custom"). Per user, so one OC moving things round doesn't reshuffle
    another's; `dashboard` names the page so others can join later."""
    __tablename__ = "Dashboard_Layouts"
    __table_args__ = (
        UniqueConstraint("user_id", "dashboard", name="uq_dashboard_layout_user"),
    )

    id         = Column(Integer,  primary_key=True, autoincrement=True)
    user_id    = Column(Integer,  ForeignKey("Users.id", ondelete="CASCADE"), nullable=False)
    dashboard  = Column(Text,     nullable=False)
    sections   = Column(Text,     nullable=False, default="[]")  # JSON: section ids top first, or {"panels": [...]} for oc-custom
    updated_at = Column(DateTime, nullable=False)


# ─── Committee purchase requests ──────────────────────────────────────────────

# submitted ─(OC approves)→ sent_to_committee ─(committee approves)→ approved
#     │                            │                                    │
#     └─(OC rejects)→ rejected ←───┘(committee rejects)                 │
#                                                                       ▼
#                                              sent_for_payment ─(OC)→ paid
# The requester may withdraw from any non-terminal state → withdrawn.
# "Receipts uploaded" is not a status: it's derived from receipt count while the
# request sits in `approved`.
COMMITTEE_REQUEST_STATUSES = (
    "submitted", "sent_to_committee", "approved", "rejected",
    "sent_for_payment", "paid", "withdrawn",
)


class CommitteeRequest(Base):
    __tablename__ = "Committee_Requests"

    id            = Column(Integer, primary_key=True, autoincrement=True)
    year          = Column(Integer, nullable=False)          # e.g. 2026
    seq           = Column(Integer, nullable=False)          # per-year running number
    reference     = Column(Text, nullable=False, unique=True)  # "CR-2026-003"

    title         = Column(Text, nullable=False)
    justification = Column(Text, nullable=False, default="")
    items         = Column(JSON, nullable=False, default=list)  # [{"description", "cost"}]
    total         = Column(Float, nullable=False, default=0.0)

    status           = Column(Text, nullable=False, default="submitted")
    rejection_reason = Column(Text, nullable=True)

    # Generated once at submission and reused for every email + download.
    pdf_data      = Column(LargeBinary, nullable=True)

    requester_id  = Column(Integer, ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)

    # Audit trail — who did what, when (emails, since the actor may not be a User row).
    created_at           = Column(DateTime, nullable=False)
    sent_to_committee_at = Column(DateTime, nullable=True)
    sent_to_committee_by = Column(Text, nullable=True)
    decided_at           = Column(DateTime, nullable=True)
    decided_by           = Column(Text, nullable=True)
    sent_for_payment_at  = Column(DateTime, nullable=True)
    paid_at              = Column(DateTime, nullable=True)
    paid_marked_by       = Column(Text, nullable=True)
    withdrawn_at         = Column(DateTime, nullable=True)
    withdrawn_by         = Column(Text, nullable=True)

    requester = relationship("User", back_populates="committee_requests")
    receipts  = relationship(
        "CommitteeRequestReceipt", back_populates="request",
        cascade="all, delete-orphan", order_by="CommitteeRequestReceipt.uploaded_at",
    )

    __table_args__ = (
        UniqueConstraint("year", "seq", name="uq_committee_request_year_seq"),
    )


class CommitteeRequestReceipt(Base):
    __tablename__ = "Committee_Request_Receipts"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    request_id  = Column(Integer, ForeignKey("Committee_Requests.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    filename    = Column(Text, nullable=False)
    mime_type   = Column(Text, nullable=False)
    data        = Column(LargeBinary, nullable=False)
    uploaded_at = Column(DateTime, nullable=False)
    uploaded_by = Column(Text, nullable=True)

    request = relationship("CommitteeRequest", back_populates="receipts")


# ─── NCO session plans ────────────────────────────────────────────────────────

# draft ─(NCO submits)→ submitted ─(staff approves)→ approved
#   ▲                        │
#   │                        └─(staff requests changes)→ amendments_requested
#   └──────────────────────────────────(NCO edits and resubmits)──────┘
# `approved` is terminal — the plan is locked once staff sign it off.
SESSION_PLAN_STATUSES = ("draft", "submitted", "amendments_requested", "approved")

# The five parts of the "Section Plan" table on the paper session plan. Staff
# leave a comment against each one (the sheet's "Staff Check & Feedback" column),
# so the keys are shared between the model, the API and the review UI.
SESSION_PLAN_SECTIONS = (
    "situation", "mission", "execution", "any_questions", "check_understanding",
)


class SessionPlan(Base):
    """An NCO's plan for a session they're running, submitted to staff for
    approval. Mirrors the squadron's paper session plan: a header block, the
    five-part section plan, and an optional timetable/map."""
    __tablename__ = "Session_Plans"

    id = Column(Integer, primary_key=True, autoincrement=True)

    # Header block
    session_name = Column(Text,     nullable=False)
    session_ic   = Column(Text,     nullable=False, default="", server_default="")
    session_date = Column(DateTime, nullable=True)
    aim          = Column(Text,     nullable=False, default="", server_default="")
    participants = Column(Text,     nullable=False, default="", server_default="")  # rough numbers, free text
    rooming      = Column(Text,     nullable=False, default="", server_default="")
    equipment    = Column(Text,     nullable=False, default="", server_default="")

    # Section plan — one column per SESSION_PLAN_SECTIONS key
    situation           = Column(Text, nullable=False, default="", server_default="")
    mission             = Column(Text, nullable=False, default="", server_default="")
    execution           = Column(Text, nullable=False, default="", server_default="")
    any_questions       = Column(Text, nullable=False, default="", server_default="")
    check_understanding = Column(Text, nullable=False, default="", server_default="")

    # Extras
    timetable = Column(JSON, nullable=False, default=list)  # [{"timing", "event", "location"}]
    notes     = Column(Text, nullable=False, default="", server_default="")

    status = Column(Text, nullable=False, default="draft", server_default="draft")

    # Staff review. `feedback` is keyed by SESSION_PLAN_SECTIONS so a comment
    # sits next to the section it's about; `amendment_note` is the overall
    # "what to change" message sent back to the NCO.
    feedback       = Column(JSON, nullable=False, default=dict)
    amendment_note = Column(Text, nullable=True)

    author_id = Column(Integer, ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)

    created_at   = Column(DateTime, nullable=False)
    updated_at   = Column(DateTime, nullable=False)
    submitted_at = Column(DateTime, nullable=True)
    reviewed_at  = Column(DateTime, nullable=True)
    reviewed_by  = Column(Text,     nullable=True)  # email of the staff member who decided

    author      = relationship("User", back_populates="session_plans")
    attachments = relationship(
        "SessionPlanAttachment", back_populates="plan",
        cascade="all, delete-orphan", order_by="SessionPlanAttachment.uploaded_at",
    )
    comments = relationship(
        "SessionPlanComment", back_populates="plan",
        cascade="all, delete-orphan", order_by="SessionPlanComment.created_at",
    )


class SessionPlanAttachment(Base):
    """A supporting file on a session plan — usually the map the paper sheet
    leaves space for, but any image or PDF the NCO wants staff to see."""
    __tablename__ = "Session_Plan_Attachments"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    plan_id     = Column(Integer, ForeignKey("Session_Plans.id", ondelete="CASCADE"), nullable=False, index=True)
    filename    = Column(Text,       nullable=False)
    mime_type   = Column(Text,       nullable=False)
    data        = Column(LargeBinary, nullable=False)
    uploaded_at = Column(DateTime,   nullable=False)

    plan = relationship("SessionPlan", back_populates="attachments")


class NcoHoliday(Base):
    """A holiday an NCO books for themselves, mirrored onto the squadron's
    shared "NCO Holidays" Google Calendar as an all-day event.

    This table is the audit trail, so nothing is ever deleted from it —
    cancelling a holiday clears the calendar entry and stamps
    ``cancelled_at``/``cancelled_by_*``, leaving the original booking (and the
    date it was added) on record. Names and emails are snapshotted rather than
    only joined through ``user_id`` so a cancelled row still reads correctly
    once someone's account or name changes."""
    __tablename__ = "NCO_Holidays"

    id      = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)

    # Inclusive whole-day range — a one-day holiday has date_from == date_to.
    date_from = Column(DateTime, nullable=False)
    date_to   = Column(DateTime, nullable=False)
    reason    = Column(Text, nullable=False, default="", server_default="")

    booked_by_name  = Column(Text, nullable=False)
    booked_by_email = Column(Text, nullable=False)

    # Null when the booking saved but Google Calendar couldn't be reached —
    # the holiday is still real, it just isn't on the calendar yet.
    google_event_id = Column(Text, nullable=True)

    created_at = Column(DateTime, nullable=False)  # when the NCO added it

    cancelled_at       = Column(DateTime, nullable=True)
    cancelled_by_name  = Column(Text,     nullable=True)
    cancelled_by_email = Column(Text,     nullable=True)

    user = relationship("User", back_populates="nco_holidays")


class SessionPlanComment(Base):
    """A note anyone who can see the plan can leave on it. Distinct from the
    staff `feedback`/`amendment_note`, which are the approval decision — these
    are just NCOs and staff talking about the plan."""
    __tablename__ = "Session_Plan_Comments"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    plan_id    = Column(Integer, ForeignKey("Session_Plans.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id  = Column(Integer, ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)
    body       = Column(Text,     nullable=False)
    created_at = Column(DateTime, nullable=False)

    plan   = relationship("SessionPlan", back_populates="comments")
    author = relationship("User")


# ─── Session planner: task bank and kit ───────────────────────────────────────

class SessionKit(Base):
    """A piece of kit the squadron owns for running sessions (planks, barrels,
    radios), with how many there are. The planner only runs tasks side by side
    when their kit fits in what's here."""
    __tablename__ = "Session_Kit"

    id         = Column(Integer,  primary_key=True, autoincrement=True)
    name       = Column(Text,     nullable=False, unique=True)
    quantity   = Column(Integer,  nullable=False, default=1)
    notes      = Column(Text,     nullable=False, default="", server_default="")
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)

    uses = relationship("SessionTaskKit", back_populates="kit")


class SessionTask(Base):
    """One task in the bank: a leadership command task, a radio exercise or any
    other stand a session can run. Leadership assessments point at these
    (``fields.task_id``) so the planner can tell who has already led which.
    A task with assessments against it is retired (``active``), not deleted."""
    __tablename__ = "Session_Tasks"

    id               = Column(Integer,  primary_key=True, autoincrement=True)
    kind             = Column(Text,     nullable=False, index=True)  # SESSION_KINDS in core/session_tasks.py
    number           = Column(Text,     nullable=True)  # the squadron's own exercise number, e.g. "7"
    name             = Column(Text,     nullable=False)
    brief            = Column(Text,     nullable=False, default="", server_default="")
    duration_minutes = Column(Integer,  nullable=False)
    min_group        = Column(Integer,  nullable=True)
    max_group        = Column(Integer,  nullable=True)
    active           = Column(Boolean,  nullable=False, default=True, server_default="1")
    created_at       = Column(DateTime, nullable=False)
    updated_at       = Column(DateTime, nullable=False)

    kit = relationship(
        "SessionTaskKit", back_populates="task",
        cascade="all, delete-orphan", order_by="SessionTaskKit.kit_id",
    )


class SessionTaskKit(Base):
    """How much of one kit item a task needs."""
    __tablename__ = "Session_Task_Kit"

    task_id  = Column(Integer, ForeignKey("Session_Tasks.id", ondelete="CASCADE"), primary_key=True)
    # RESTRICT: deleting kit a task still needs would quietly make the task look
    # runnable alongside anything. The API refuses it with a 409 first.
    kit_id   = Column(Integer, ForeignKey("Session_Kit.id", ondelete="RESTRICT"), primary_key=True, index=True)
    quantity = Column(Integer, nullable=False, default=1)

    task = relationship("SessionTask", back_populates="kit")
    kit  = relationship("SessionKit", back_populates="uses")


# ─── NCO appraisals ───────────────────────────────────────────────────────────

# How far ahead the next review can be booked, in months. The appraisal form
# offers exactly these, and `next_review_date` is derived from the choice so the
# stored date and the printed "Next NCO Review" line can never disagree.
NEXT_REVIEW_MONTHS = (3, 6, 12)

# The five free-text sections of the appraisal, in the order they appear on the
# form and in the Word template. Shared by the model, the API, the document
# builders and the AI writer so a section is never named in two places.
APPRAISAL_SECTIONS = (
    "general_observations", "effectiveness_in_role", "strengths", "weaknesses",
    "targets",
)


class NcoAppraisal(Base):
    """A staff appraisal of one cadet NCO, mirroring the squadron's paper form.

    Written by staff, saved here, and printable as the Word template or a PDF.
    The header block (name/age/attendance) is *snapshotted* onto the row rather
    than recomputed on export: an appraisal is a record of what was true on the
    day, so re-opening one next year must not silently age the NCO up or move
    their attendance figure.
    """
    __tablename__ = "NCO_Appraisals"

    id        = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id  = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"),
                       nullable=False, index=True)
    # Nulled rather than cascaded if the staff account goes — the appraisal
    # itself outlives whoever typed it.
    author_id = Column(Integer,    ForeignKey("Users.id", ondelete="SET NULL"), nullable=True, index=True)

    appraisal_date = Column(DateTime, nullable=False)

    # Snapshot of the template's header row, as printed.
    nco_name   = Column(Text, nullable=False, default="", server_default="")
    age        = Column(Text, nullable=False, default="", server_default="")
    attendance = Column(Text, nullable=False, default="", server_default="")

    # One column per APPRAISAL_SECTIONS key.
    general_observations  = Column(Text, nullable=False, default="", server_default="")
    effectiveness_in_role = Column(Text, nullable=False, default="", server_default="")
    strengths             = Column(Text, nullable=False, default="", server_default="")
    weaknesses            = Column(Text, nullable=False, default="", server_default="")
    targets               = Column(Text, nullable=False, default="", server_default="")

    # Footer row of the form.
    next_review_months = Column(Integer,  nullable=False, default=12, server_default="12")
    next_review_date   = Column(DateTime, nullable=False)
    cause_for_concern  = Column(Boolean,  nullable=False, default=False, server_default="0")
    extend_probation   = Column(Boolean,  nullable=False, default=False, server_default="0")

    # Model id when the sections were drafted by the AI writer, so the UI can
    # say which model wrote it (and flag a fallback). Null when hand-written.
    generated_by = Column(Text, nullable=True)

    # Set once the PDF has been emailed to the NCO — staff can re-send, and the
    # last send is what's shown.
    emailed_at = Column(DateTime, nullable=True)
    emailed_to = Column(Text,     nullable=True)

    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)

    cadet  = relationship("Cadet", back_populates="appraisals")
    author = relationship("User",  back_populates="nco_appraisals")


class NcoAppraisalReminder(Base):
    """A "chase this one up" note for an NCO who has no appraisal yet.

    Everyone with an appraisal already has a next-review date, so they show up
    on the upcoming list on their own. This table covers the gap: an NCO who has
    never been appraised has nothing to sort by until staff put a date on them.

    Deleted — not archived — once an appraisal is saved for that cadet: the
    reminder's whole purpose was to get one written, and the appraisal it
    produced is the record worth keeping.
    """
    __tablename__ = "NCO_Appraisal_Reminders"

    id       = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"),
                      nullable=False, index=True)

    due_date = Column(DateTime, nullable=False)
    note     = Column(Text,     nullable=False, default="", server_default="")

    created_by_name  = Column(Text,     nullable=False)
    created_by_email = Column(Text,     nullable=False)
    created_at       = Column(DateTime, nullable=False)

    cadet = relationship("Cadet", back_populates="appraisal_reminders")


# ─── NCO quick comments ───────────────────────────────────────────────────────

class NcoComment(Base):
    """A short note an NCO (or staff member) drops about a cadet or about the
    squadron in general — the quick, in-the-moment observations that otherwise
    only ever get said out loud. Everyone who can see the page can reply, so a
    comment becomes a thread.

    `cadet_id` is nulled rather than cascaded when a cadet leaves (the quali
    scraper hard-deletes departed cadets), and `cadet_name` is snapshotted, so
    the note still reads correctly afterwards."""
    __tablename__ = "NCO_Comments"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    author_id = Column(Integer, ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)

    subject      = Column(Text,     nullable=False)
    body         = Column(Text,     nullable=False)
    comment_date = Column(DateTime, nullable=False)  # the day it's about, prefilled with today

    # Null on a general comment — that's what makes it general.
    cadet_id   = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="SET NULL"), nullable=True, index=True)
    cadet_name = Column(Text, nullable=False, default="", server_default="")

    created_at = Column(DateTime, nullable=False)

    author  = relationship("User")
    cadet   = relationship("Cadet")
    replies = relationship(
        "NcoCommentReply", back_populates="comment",
        cascade="all, delete-orphan", order_by="NcoCommentReply.created_at",
    )


class NcoCommentReply(Base):
    """A reply on an NcoComment's chain."""
    __tablename__ = "NCO_Comment_Replies"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    comment_id = Column(Integer, ForeignKey("NCO_Comments.id", ondelete="CASCADE"), nullable=False, index=True)
    author_id  = Column(Integer, ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)
    body       = Column(Text,     nullable=False)
    created_at = Column(DateTime, nullable=False)

    comment = relationship("NcoComment", back_populates="replies")
    author  = relationship("User")


NCO_NOTE_SOURCES = ("typed", "voice")


class NcoStaffNote(Base):
    """A staff observation about one cadet NCO, jotted on parade night.

    Staff-only, always: unlike NcoComment (which every NCO reads), these are
    what staff think of the NCOs themselves. Over a review period they build up
    into the NCO's profile, and the next appraisal is drafted from the ones it
    hasn't used yet — `appraisal_id` marks the appraisal that used a note, so
    the following one starts fresh.

    `cadet_id` is nulled rather than cascaded when the cadet leaves (the
    scraper hard-deletes them) and `cadet_name` is snapshotted, as on comments.
    `source` records whether it was spoken or typed: a transcription can mishear
    a name, which is worth knowing when a note reads oddly later."""
    __tablename__ = "NCO_Staff_Notes"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    cadet_id  = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="SET NULL"), nullable=True, index=True)
    cadet_name = Column(Text, nullable=False, default="", server_default="")
    # The note outlives the staff account that wrote it.
    author_id = Column(Integer, ForeignKey("Users.id", ondelete="SET NULL"), nullable=True, index=True)

    body      = Column(Text,     nullable=False)
    note_date = Column(DateTime, nullable=False)  # the parade night it's about
    source    = Column(Text,     nullable=False, default="typed", server_default="typed")

    appraisal_id = Column(Integer, ForeignKey("NCO_Appraisals.id", ondelete="SET NULL"),
                          nullable=True, index=True)

    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=True)  # set on an edit only

    author    = relationship("User")
    cadet     = relationship("Cadet")
    appraisal = relationship("NcoAppraisal")


# ─── Discipline Log ──────────────────────────────────────────────────────────

class DisciplineEntry(Base):
    """One discipline matter about a cadet: what happened and what was done.

    Staff-only (the adult SNCOs keep it): cadet NCOs and SNCOs never see it.
    `cadet_id` is nulled rather than cascaded when the cadet leaves (the
    scraper hard-deletes them) and `cadet_name` is snapshotted, so the record
    outlives the roster row, as with NCO staff notes."""
    __tablename__ = "Discipline_Log"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    cadet_id   = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="SET NULL"), nullable=True, index=True)
    cadet_name = Column(Text, nullable=False, default="", server_default="")
    author_id  = Column(Integer, ForeignKey("Users.id", ondelete="SET NULL"), nullable=True, index=True)

    incident_date = Column(DateTime, nullable=False)  # the day it happened
    description   = Column(Text,     nullable=False)
    action_taken  = Column(Text,     nullable=True)   # blank until something is done

    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=True)  # set on an edit only

    author = relationship("User")
    cadet  = relationship("Cadet")


# ─── Scraper Runs ─────────────────────────────────────────────────────────────

class ScraperRun(Base):
    """Records when each scraper last ran and whether it succeeded."""
    __tablename__ = "Scraper_Runs"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    scraper_id = Column(Text, nullable=False)   # e.g. "cadet-quali"
    ran_at     = Column(DateTime, nullable=False)
    success    = Column(Boolean, nullable=False, default=True)
    ran_by     = Column(Text, nullable=True)    # email of triggering user
    logs       = Column(Text, nullable=True)    # newline-joined run log buffer


class ScraperSchedule(Base):
    """Squadron-wide automatic run schedule for one named scraper.

    Scheduled runs use the Bader credentials of `user_id` — whoever last
    saved the schedule.
    """
    __tablename__ = "Scraper_Schedules"

    id           = Column(Integer, primary_key=True, autoincrement=True)
    scraper_id   = Column(Text, nullable=False, unique=True)  # one of the named scrapers
    enabled      = Column(Boolean, nullable=False, default=False, server_default="0")
    days_of_week = Column(Text, nullable=False, default="", server_default="")  # csv: "mon,wed,fri"
    hour         = Column(Integer, nullable=False, default=22, server_default="22")
    minute       = Column(Integer, nullable=False, default=0, server_default="0")
    user_id      = Column(Integer, ForeignKey("Users.id", ondelete="SET NULL"), nullable=True, index=True)
    updated_by   = Column(Text, nullable=True)
    updated_at   = Column(DateTime, nullable=True)

    user = relationship("User")


class ParadeReportSettings(Base):
    """The one row that switches the parade-night attendance report on.

    When enabled, core/parade_report.py runs the cadet-quali scraper at 21:30
    on Wednesdays and Fridays with `user_id`'s Bader credentials (whoever last
    switched it on, as with ScraperSchedule), then saves and emails the night's
    cadet register.
    """
    __tablename__ = "Parade_Report_Settings"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    enabled    = Column(Boolean, nullable=False, default=False, server_default="0")
    user_id    = Column(Integer, ForeignKey("Users.id", ondelete="SET NULL"), nullable=True, index=True)
    updated_by = Column(Text, nullable=True)
    updated_at = Column(DateTime, nullable=True)

    user = relationship("User")


class ParadeReportRecipient(Base):
    """An SMS user (staff, SNCO or NCO) who is emailed each parade report and
    may open past ones. Kept by email, the identity the API sees on a request."""
    __tablename__ = "Parade_Report_Recipients"

    id       = Column(Integer, primary_key=True, autoincrement=True)
    email    = Column(Text, nullable=False, unique=True)  # lower-cased
    added_by = Column(Text, nullable=True)
    added_at = Column(DateTime, nullable=False)


class ParadeReport(Base):
    """One parade night's cadet register, frozen when the report was made.

    The entries are a copy rather than a view of Cadet_Attendance, so a past
    report reads the way it did when it was sent even after Bader's register is
    corrected or a cadet leaves.
    """
    __tablename__ = "Parade_Reports"

    id           = Column(Integer, primary_key=True, autoincrement=True)
    parade_date  = Column(Date, nullable=False, unique=True)
    generated_at = Column(DateTime, nullable=False)
    generated_by = Column(Text, nullable=False)   # "schedule" or the staff member's email
    emailed_at   = Column(DateTime, nullable=True)  # NULL: not emailed (built by hand, or no one to send to)
    emailed_to   = Column(JSON, nullable=True)      # the addresses it went to

    entries = relationship("ParadeReportEntry", back_populates="report",
                           cascade="all, delete-orphan", order_by="ParadeReportEntry.id")


class ParadeReportEntry(Base):
    """One cadet's mark on a saved parade report. No foreign key to Cadets on
    purpose: a cadet who leaves stays on the nights they were marked for."""
    __tablename__ = "Parade_Report_Entries"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    report_id = Column(Integer, ForeignKey("Parade_Reports.id", ondelete="CASCADE"), nullable=False, index=True)
    cadet_cin = Column(BigInteger, nullable=False)
    name      = Column(Text, nullable=False)
    rank      = Column(Text, nullable=True)
    flight    = Column(Text, nullable=True)
    status    = Column(Text, nullable=True)   # Bader's wording, e.g. "Authorised Absence"
    state     = Column(Text, nullable=False)  # present / authorised / absent (core/attendance.py)

    report = relationship("ParadeReport", back_populates="entries")


# ─── Stats Snapshots ──────────────────────────────────────────────────────────

class StatsSnapshot(Base):
    """
    Periodic snapshot of squadron-wide stats (cadets, badges, etc.).
    Captured automatically after the cadet-quali scraper runs, or on demand.
    """
    __tablename__ = "Stats_Snapshots"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    captured_at = Column(DateTime, nullable=False)
    data        = Column(JSON, nullable=False)


class CadetSnapshot(Base):
    """One cadet as they stood in a stats snapshot: the per-cadet history behind
    drill-downs into the past, intake retention and time between classifications.

    Deliberately no foreign key to Cadets: departed cadets are deleted from
    there, and their history is exactly what retention needs to keep.
    """
    __tablename__ = "Cadet_Snapshots"

    id             = Column(Integer, primary_key=True, autoincrement=True)
    snapshot_id    = Column(Integer, ForeignKey("Stats_Snapshots.id", ondelete="CASCADE"), nullable=False, index=True)
    cin            = Column(BigInteger, nullable=False, index=True)
    name           = Column(Text, nullable=False)
    flight         = Column(Text, nullable=True)
    rank           = Column(Text, nullable=True)
    classification = Column(Text, nullable=True)
    junior         = Column(Boolean, nullable=False)
    # Portal join date, kept here because leavers are deleted from Cadets and
    # intake retention still needs to know when they joined.
    joined_on      = Column(Date, nullable=True)
    # Dashboard badge key -> held level label ("Bronze"); badges not held are absent.
    badges         = Column(JSON, nullable=False)


class StatsTarget(Base):
    """A squadron goal for a dashboard badge, e.g. 80% of non-juniors holding
    Blue or better First Aid by 1 July. Staff set them; the stats page charts
    progress and projects when the current trend gets there."""
    __tablename__ = "Stats_Targets"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    badge      = Column(Text, nullable=False)         # dashboard badge key, e.g. "first_aid"
    min_level  = Column(Text, nullable=True)          # "Blue" = Blue or better; None = any level
    flight     = Column(Text, nullable=True)          # None = whole squadron
    exclude_juniors = Column(Boolean, nullable=False, default=False, server_default="0")
    target_pct = Column(Integer, nullable=False)      # 1-100
    due        = Column(Date, nullable=False)
    created_by = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False)


# ─── Stores tables ────────────────────────────────────────────────────────────

# Maps item type → gender category stored in the DB
ITEM_GENDER_MAP: dict[str, str] = {
    "Jumper":             "unisex",
    "Trousers":           "male",
    "Slacks":             "female",
    "Skirt":             "female",
    "Wedgewood Male":     "male",
    "Wedgewood Female":   "female",
    "Working Blue Male":  "male",
    "Working Blue Female": "female",
    "Beret":              "unisex",
    "Tie":                "unisex",
    "Brassard":           "unisex",
    "Belt":               "unisex",
    "Polo":               "unisex",
}


class StoresBox(Base):
    __tablename__ = "Stores_Boxes"

    id             = Column(Integer, primary_key=True, autoincrement=True)
    label          = Column(Text,    nullable=False, unique=True)
    shelf_level    = Column(Integer, nullable=True,  default=1,      server_default='1')
    shelf_position = Column(Integer, nullable=True,  default=0,      server_default='0')
    box_width      = Column(Integer, nullable=True,  default=100,    server_default='100')
    top_end        = Column(Text,    nullable=True,  default='left', server_default='left')

    sections = relationship("StoresSection", back_populates="box", cascade="all, delete-orphan")
    items    = relationship("StoresItem",    back_populates="box", cascade="all, delete-orphan")


class StoresSection(Base):
    __tablename__ = "Stores_Sections"

    id       = Column(Integer, primary_key=True, autoincrement=True)
    box_id   = Column(Integer, ForeignKey("Stores_Boxes.id", ondelete="CASCADE"), nullable=False, index=True)
    label         = Column(Text,    nullable=False)
    position      = Column(Integer, nullable=True, default=0,   server_default='0')
    section_row   = Column(Integer, nullable=True, default=0,   server_default='0')
    section_width = Column(Integer, nullable=True, default=100, server_default='100')

    box   = relationship("StoresBox",    back_populates="sections")
    items = relationship("StoresItem",   back_populates="section", cascade="all, delete-orphan")


class StoresItem(Base):
    __tablename__ = "Stores_Items"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    item_type  = Column(Text,    nullable=False)
    size       = Column(Text,    nullable=False)
    quantity   = Column(Integer, nullable=False, default=0)
    gender     = Column(Text,    nullable=False)  # "male" | "female" | "unisex"
    box_id     = Column(Integer, ForeignKey("Stores_Boxes.id",    ondelete="CASCADE"), nullable=False, index=True)
    section_id = Column(Integer, ForeignKey("Stores_Sections.id", ondelete="CASCADE"), nullable=False, index=True)

    box     = relationship("StoresBox",    back_populates="items")
    section = relationship("StoresSection", back_populates="items")


class StoresOrder(Base):
    __tablename__ = "Stores_Orders"

    id         = Column(Integer,  primary_key=True, autoincrement=True)
    cadet_id   = Column(BigInteger,  ForeignKey("Cadets.cin", ondelete="SET NULL"), nullable=True, index=True)
    user_id    = Column(Integer,  ForeignKey("Users.id"),     nullable=True, index=True)
    created_at = Column(DateTime, nullable=False)
    completed  = Column(Boolean,  nullable=False, default=False, server_default="0")
    kitting    = Column(Boolean,  nullable=False, default=False, server_default="0")

    cadet       = relationship("Cadet",           back_populates="stores_orders")
    user        = relationship("User",            back_populates="stores_orders")
    order_items = relationship("StoresOrderItem", back_populates="order", cascade="all, delete-orphan")


class StoresOrderItem(Base):
    __tablename__ = "Stores_Order_Items"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    order_id        = Column(Integer, ForeignKey("Stores_Orders.id", ondelete="CASCADE"), nullable=False, index=True)
    item_type       = Column(Text,    nullable=False)
    size            = Column(Text,    nullable=False, default="")
    need_sizing     = Column(Boolean, nullable=False, default=False)
    sizing_details  = Column(Text,    nullable=False, default="")
    qm_notes        = Column(Text,    nullable=False, default="")  # JSON array of {id, content, timestamp, addedBy}
    given_at         = Column(DateTime, nullable=True)
    given_by         = Column(Text,     nullable=True)
    ready_to_collect = Column(DateTime, nullable=True)
    # Append-only log of stock removals/returns for this item, so the QM can see
    # who took the item off the shelf and when: JSON [{id, action, timestamp, by, ...}]
    stock_events     = Column(Text, nullable=False, default="[]", server_default="[]")
    # Append-only "given"/"undone" log (core/given_events.py); given_at/given_by above are the current state.
    given_events     = Column(Text, nullable=False, default="[]", server_default="[]")

    order = relationship("StoresOrder", back_populates="order_items")


ISSUANCE_ITEM_TYPE_MAP: dict[str, str] = {
    "Wedgewood Male":     "Wedgewood Shirt",
    "Wedgewood Female":   "Wedgewood Shirt",
    "Working Blue Male":  "Working Blue Shirt",
    "Working Blue Female": "Working Blue Shirt",
    "Trousers":           "Slacks/Trousers",
    "Slacks":             "Slacks/Trousers",
    "Skirt":             "Skirt",
    "Beret":              "Beret",
    "Jumper":             "Jumper",
    "Tie":                "Tie",
    "Brassard":           "Brassard",
    "Belt":               "Belt",
}

ISSUANCE_CATEGORIES = [
    "Beret",
    "Wedgewood Shirt",
    "Working Blue Shirt",
    "Jumper",
    "Slacks/Trousers",
    "Skirt",
    "Tie",
    "Brassard",
    "Belt",
]


class StoresItemIssuance(Base):
    __tablename__ = "Stores_Item_Issuances"

    id            = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id      = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=True, index=True)
    user_id       = Column(Integer,    ForeignKey("Users.id",   ondelete="CASCADE"), nullable=True, index=True)
    item_category = Column(Text,       nullable=False)
    last_given    = Column(DateTime,   nullable=False)
    size_given    = Column(Text,       nullable=True)

    cadet = relationship("Cadet", back_populates="item_issuances")
    user  = relationship("User",  back_populates="item_issuances")


class StoresIssuanceHistory(Base):
    """Every time uniform was recorded as given, newest last — never edited or
    deleted, only marked undone. StoresItemIssuance above is the "last issued"
    summary for each category, worked out from the newest entry here that
    hasn't been undone (core/issuance_history.py), so an undo steps back to the
    give before it instead of losing it."""
    __tablename__ = "Stores_Issuance_History"

    id            = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id      = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=True, index=True)
    user_id       = Column(Integer,    ForeignKey("Users.id",   ondelete="CASCADE"), nullable=True, index=True)
    item_category = Column(Text,       nullable=False)
    given_at      = Column(DateTime,   nullable=False)  # the date it was given (may be back-dated)
    size_given    = Column(Text,       nullable=True)
    recorded_at   = Column(DateTime,   nullable=False)  # when someone recorded it
    recorded_by   = Column(Text,       nullable=True)   # null for records from before this history
    # The order item it was handed out against, if any, so undoing that order
    # item undoes this entry (and the reverse).
    order_item_id = Column(Integer,    ForeignKey("Stores_Order_Items.id", ondelete="SET NULL"), nullable=True, index=True)
    undone_at     = Column(DateTime,   nullable=True)
    undone_by     = Column(Text,       nullable=True)


# ─── Badge Orders ─────────────────────────────────────────────────────────────

class BadgeOrder(Base):
    __tablename__ = "Badge_Orders"

    id         = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id   = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime,   nullable=False)
    completed  = Column(Boolean,    nullable=False, default=False, server_default="0")

    cadet       = relationship("Cadet",          back_populates="badge_orders")
    order_items = relationship("BadgeOrderItem", back_populates="order", cascade="all, delete-orphan")


class BadgeOrderItem(Base):
    __tablename__ = "Badge_Order_Items"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    order_id    = Column(Integer, ForeignKey("Badge_Orders.id", ondelete="CASCADE"), nullable=False, index=True)
    badge_name  = Column(Text,    nullable=False)
    replacement = Column(Boolean, nullable=False, default=False, server_default="0")  # replacements carry a £2 fee
    qm_notes    = Column(Text,    nullable=False, default="[]")  # JSON [{id, content, timestamp, addedBy}]
    given_at         = Column(DateTime, nullable=True)
    given_by         = Column(Text,     nullable=True)
    ready_to_collect = Column(DateTime, nullable=True)
    # See StoresOrderItem.stock_events — same append-only log, against the badge grid
    stock_events     = Column(Text, nullable=False, default="[]", server_default="[]")
    # Append-only "given"/"undone" log (core/given_events.py); given_at/given_by above are the current state.
    given_events     = Column(Text, nullable=False, default="[]", server_default="[]")
    # Where the badge was gained: "camp" | "sector_training_weekend" | "wing_training_weekend" | "on_sqn" | "other"
    gained_where        = Column(Text,     nullable=True)
    gained_where_detail = Column(Text,     nullable=True)  # free text when gained_where == "other"
    gained_date_from    = Column(DateTime, nullable=True)  # camp / sector training weekend dates
    gained_date_to      = Column(DateTime, nullable=True)

    order = relationship("BadgeOrder", back_populates="order_items")


class StoresStockChange(Base):
    """One change to a stock count, uniform shelf or badge grid: who, when, by
    how much and what it left. Stock rows themselves only hold the current
    count, so without this a wrong number can't be traced. Not linked by
    foreign key: the line it describes may since have been deleted."""
    __tablename__ = "Stores_Stock_Changes"

    id             = Column(Integer,  primary_key=True, autoincrement=True)
    kind           = Column(Text,     nullable=False)  # "uniform" | "badge"
    stock_item_id  = Column(Integer,  nullable=True, index=True)  # Stores_Items.id / Badge_Items.id at the time
    item_name      = Column(Text,     nullable=False)  # item type, or badge name
    size           = Column(Text,     nullable=True)
    location       = Column(Text,     nullable=True)   # "A / 1" (box / section) or the badge cell's label
    action         = Column(Text,     nullable=False)  # core/stock_changes.py ACTIONS
    change         = Column(Integer,  nullable=False, default=0)
    quantity_after = Column(Integer,  nullable=True)   # null once the line is gone
    note           = Column(Text,     nullable=True)
    order_id       = Column(Integer,  nullable=True)   # the order it went to or came back from
    changed_at     = Column(DateTime, nullable=False, index=True)
    changed_by     = Column(Text,     nullable=True)


# ─── Supplier order batches (Logs Form / badge order list) ───────────────────
# Entries snapshot item/cadet details at add-time so later order edits or
# deletions can't change a batch that has already been sent to RAFAC.

class StoresNsn(Base):
    """A stock number (NSN) staff have told us the meaning of, for labels the
    Logs Form 202 doesn't list: older contracts, polos, kit from elsewhere.
    Numbers on the form are read from the form itself (core/nsn.py) and are
    never stored here, so a new version of the form needs no data step."""
    __tablename__ = "Stores_Nsns"

    id        = Column(Integer,  primary_key=True, autoincrement=True)
    nsn       = Column(Text,     nullable=False, unique=True)  # 13 digits, no dashes
    item_type = Column(Text,     nullable=False)  # a catalogue item name
    size      = Column(Text,     nullable=False)  # as stock lines store it ("N/A" for unsized items)
    added_by  = Column(Text,     nullable=True)
    added_at  = Column(DateTime, nullable=False)


class LogsForm(Base):
    __tablename__ = "Logs_Forms"

    id         = Column(Integer,  primary_key=True, autoincrement=True)
    created_at = Column(DateTime, nullable=False)
    ordered_at = Column(DateTime, nullable=True)  # null = the current open batch

    entries = relationship("LogsFormEntry", back_populates="form", cascade="all, delete-orphan")


class LogsFormEntry(Base):
    __tablename__ = "Logs_Form_Entries"

    id            = Column(Integer,    primary_key=True, autoincrement=True)
    form_id       = Column(Integer,    ForeignKey("Logs_Forms.id", ondelete="CASCADE"), nullable=False, index=True)
    order_item_id = Column(Integer,    ForeignKey("Stores_Order_Items.id", ondelete="SET NULL"), nullable=True, unique=True)
    item_type     = Column(Text,       nullable=False)
    size          = Column(Text,       nullable=False, default="")  # Tie: "Short"/"Standard"
    cadet_name    = Column(Text,       nullable=False)
    cadet_cin     = Column(BigInteger, nullable=True)  # null for staff orders
    created_at    = Column(DateTime,   nullable=False)

    form = relationship("LogsForm", back_populates="entries")


class BadgeOrderListEntry(Base):
    """A single badge queued for the supplier order. Moves through its own
    queued → ordered → received stages, each stamped with who did it — so the
    QM order list doubles as an audit trail rather than just a checklist."""
    __tablename__ = "Badge_Order_List_Entries"

    id            = Column(Integer,  primary_key=True, autoincrement=True)
    order_item_id = Column(Integer,  ForeignKey("Badge_Order_Items.id", ondelete="SET NULL"), nullable=True, unique=True)
    badge_name    = Column(Text,     nullable=False)
    cadet_name    = Column(Text,     nullable=False)
    created_at    = Column(DateTime, nullable=False)
    added_by      = Column(Text,     nullable=True)
    ordered_at    = Column(DateTime, nullable=True)
    ordered_by    = Column(Text,     nullable=True)
    received_at   = Column(DateTime, nullable=True)
    received_by   = Column(Text,     nullable=True)
    # Every step and undo, oldest first: JSON [{id, action, timestamp, by}]
    # (routers/badges.py LIST_ACTIONS). The stamps above are the current state;
    # this keeps what an undo cleared.
    history       = Column(Text,     nullable=False, default="[]", server_default="[]")


# ─── Parade Night Texts ───────────────────────────────────────────────────────

class TextSettings(Base):
    """Squadron-wide settings for the parade-night texts. One row, ever —
    read through texts.settings.get_text_settings, which creates it on first
    use so nothing has to seed it.
    """
    __tablename__ = "Text_Settings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # Invite link for the squadron's WhatsApp community, shown to anyone who has
    # saved a number. Stored rather than configured in env because WhatsApp
    # invite links get reset, and staff shouldn't need a redeploy to fix one.
    whatsapp_invite_url = Column(Text, nullable=False, default="", server_default="")


class SmsRecipient(Base):
    """A parade-night text recipient with no account behind them.

    Numbers normally live on the Cadet/Staff row they belong to, where their
    owner keeps them up to date. This table is what's left over: parents and
    anyone else on the list who isn't on either roster.
    """
    __tablename__ = "Sms_Recipients"

    id           = Column(Integer, primary_key=True, autoincrement=True)
    rank         = Column(Text, nullable=False, default="")
    surname      = Column(Text, nullable=False, default="")
    phone_number = Column(Text, nullable=False)


class ParadeNightMessage(Base):
    """
    One row per parade night (Wed/Fri), generated from the programme doc.

    `*_raw` columns hold the text extracted from the programme table;
    `main_message` / `c_flight_message` are the AI-formatted (and staff-edited)
    versions that actually get sent.
    """
    __tablename__ = "Parade_Night_Messages"

    id               = Column(Integer, primary_key=True, autoincrement=True)
    parade_date      = Column(DateTime, nullable=False, unique=True)
    uniform          = Column(Text, nullable=False, default="")  # AI-formatted/edited, gets sent
    uniform_raw      = Column(Text, nullable=False, default="", server_default="")
    dnco             = Column(Text, nullable=False, default="")
    c_flight_raw     = Column(Text, nullable=False, default="")
    main_body_raw    = Column(Text, nullable=False, default="")
    main_message     = Column(Text, nullable=False, default="")
    c_flight_message = Column(Text, nullable=False, default="")
    status           = Column(Text, nullable=False, default="draft")  # "draft" | "ready" | "sent"
    generated_by     = Column(Text, nullable=True)  # model id that produced the text, e.g. "gemini-3.5-flash"
    generated_at     = Column(DateTime, nullable=False)
    sent_at          = Column(DateTime, nullable=True)
    send_results     = Column(JSON, nullable=True)  # [{phone, name, source, status, error?}]


# ─── Badge Grid ───────────────────────────────────────────────────────────────

class BadgeGridConfig(Base):
    __tablename__ = "Badge_Grid_Config"

    id       = Column(Integer, primary_key=True, autoincrement=True)
    num_rows = Column(Integer, nullable=False, default=1)
    num_cols = Column(Integer, nullable=False, default=1)


class BadgeGridCell(Base):
    __tablename__ = "Badge_Grid_Cells"

    id    = Column(Integer, primary_key=True, autoincrement=True)
    row   = Column(Integer, nullable=False)
    col   = Column(Integer, nullable=False)
    label = Column(Text,    nullable=True)

    items = relationship("BadgeItem", back_populates="cell", cascade="all, delete-orphan")


class BadgeItem(Base):
    __tablename__ = "Badge_Items"

    id       = Column(Integer, primary_key=True, autoincrement=True)
    cell_id  = Column(Integer, ForeignKey("Badge_Grid_Cells.id", ondelete="CASCADE"), nullable=False, index=True)
    name     = Column(Text, nullable=False)
    quantity = Column(Integer, nullable=False, default=1, server_default="1")

    cell = relationship("BadgeGridCell", back_populates="items")


# ─── Catalogue (editable by stores staff) ─────────────────────────────────────

class CatalogueItemType(Base):
    """A uniform item the stores can stock and order: its sizes, gender and how
    the stock insights treat it. Seeded from core/catalogue.py defaults on first
    read (core/catalogue_store.py), then edited on the Catalogue page.

    ``name`` is what stock rows and order items store, so it never changes after
    creation; an item no longer wanted is retired (``active`` false), which hides
    it from the pickers without touching anything already recorded against it.
    """
    __tablename__ = "Catalogue_Item_Types"

    id       = Column(Integer, primary_key=True, autoincrement=True)
    name     = Column(Text, nullable=False, unique=True)
    position = Column(Integer, nullable=False, default=0, server_default="0")
    gender   = Column(Text, nullable=False, default="unisex", server_default="unisex")  # male | female | unisex
    # Which line of a cadet's issuance record this item updates when given
    # ("Slacks" and "Trousers" share "Slacks/Trousers"). None = its own name.
    issuance_category = Column(Text, nullable=True)
    no_size  = Column(Boolean, nullable=False, default=False, server_default="0")
    # Held in stock but never ordered (polos): offered on the stock pages, left
    # out of the order forms and the cadet portal.
    stock_only = Column(Boolean, nullable=False, default=False, server_default="0")
    # Added to every new C Flight cadet's kitting order.
    kit_flight = Column(Boolean, nullable=False, default=False, server_default="0")
    # Whether the insights page puts it on the "what to order" list.
    on_order_list = Column(Boolean, nullable=False, default=True, server_default="1")
    # Shelf count below which the item shows as low. None = work it out from demand.
    low_stock_level = Column(Integer, nullable=True)
    sizes         = Column(Text, nullable=False, default="[]", server_default="[]")  # JSON list, display order
    sizing_fields = Column(Text, nullable=False, default="[]", server_default="[]")  # JSON list: chest, waist...
    active   = Column(Boolean, nullable=False, default=True, server_default="1")


class CatalogueBadgeCategory(Base):
    """A badge category the badge stock and order forms offer. Same life cycle
    as CatalogueItemType: seeded from defaults, edited by staff, retired not
    deleted once badges have been ordered under it."""
    __tablename__ = "Catalogue_Badge_Categories"

    id       = Column(Integer, primary_key=True, autoincrement=True)
    slug     = Column(Text, nullable=False, unique=True)  # stable id the frontends key on, e.g. "road-marching"
    name     = Column(Text, nullable=False)
    position = Column(Integer, nullable=False, default=0, server_default="0")
    # A category is either fixed named badges (items) or one badge per level
    # ("<prefix> – <level>"), never both.
    prefix   = Column(Text, nullable=True)
    levels   = Column(Text, nullable=False, default="[]", server_default="[]")  # JSON list
    items    = Column(Text, nullable=False, default="[]", server_default="[]")  # JSON list
    gained_where = Column(Boolean, nullable=False, default=True, server_default="1")
    active   = Column(Boolean, nullable=False, default=True, server_default="1")


# ─── Recruits ─────────────────────────────────────────────────────────────────

class RecruitApplication(Base):
    """A new recruit's joining paperwork (RAFAC 3822A + 3822H), filled in online
    by their parent from a link staff send them. Progress is saved here as they
    go; once submitted, the PDFs are drawn from ``data`` and the signatures on
    demand rather than stored. Kept as a holding area apart from Cadets: a
    recruit has no CIN yet, and nothing here is scraped.
    """
    __tablename__ = "Recruit_Applications"

    id               = Column(Integer,  primary_key=True, autoincrement=True)
    cadet_first_name = Column(Text,     nullable=False)
    cadet_last_name  = Column(Text,     nullable=False)
    parent_name      = Column(Text,     nullable=False)
    parent_email     = Column(Text,     nullable=False)
    # XS-XL, asked on the sign-up page so a polo can be ordered. None for a
    # recruit staff added by hand, or who signed up before it was asked.
    polo_size        = Column(Text,     nullable=True)
    # The link's secret. Stored as-is (not hashed) so staff can copy the link
    # again; it only opens this one form, whose answers sit in the same row.
    token            = Column(Text,     nullable=False, unique=True)
    expires_at       = Column(DateTime, nullable=False)
    data             = Column(JSON,     nullable=False, default=dict)  # core.recruit_form.RecruitFormData
    opened_at        = Column(DateTime, nullable=True)
    last_saved_at    = Column(DateTime, nullable=True)
    submitted_at     = Column(DateTime, nullable=True)
    parent_signature = Column(LargeBinary, nullable=True)  # PNG
    cadet_signature  = Column(LargeBinary, nullable=True)  # PNG; only when a cadet of 16+ signs the 3822H
    created_by       = Column(Text,     nullable=True)
    created_at       = Column(DateTime, nullable=False)


class RecruitSignupSettings(Base):
    """Whether the public recruitment-evening sign-up page (the website's
    /enrol) takes sign-ups. One row, ever, created on first use. Closed unless
    ``open_until`` is in the future: staff open it on the night and it shuts
    itself at midnight, so a forgotten switch doesn't leave a public form
    making recruits for months.
    """
    __tablename__ = "Recruit_Signup_Settings"

    id         = Column(Integer,  primary_key=True, autoincrement=True)
    open_until = Column(DateTime, nullable=True)  # UK local time, naive like the rest
    opened_by  = Column(Text,     nullable=True)  # email of the staff member who last opened it


# ─── Activity logs (DofE) ─────────────────────────────────────────────────────

class ActivityLogEnrolment(Base):
    """Staff switching a cadet's activity log on. The portal only shows the
    Activity Log page to a cadet with one of these, so it never appears for
    someone who isn't doing their DofE. Turning it off deletes this row and
    keeps the logs, so switching it back on loses nothing."""
    __tablename__ = "Activity_Log_Enrolments"

    cadet_id   = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), primary_key=True)
    level      = Column(Text, nullable=False, default="Bronze")  # Bronze | Silver | Gold
    enabled_at = Column(DateTime, nullable=False)
    enabled_by = Column(Text, nullable=True)
    dofe_number = Column(Text, nullable=True)
    # Who writes the final report: a staff member (assessor_staff_cin set, so
    # they can filter to their own cadets) or anyone else, name only. Cleared
    # together with the report when the cadet moves up a level.
    assessor_name      = Column(Text, nullable=True)
    assessor_staff_cin = Column(BigInteger, ForeignKey("Staff.cin", ondelete="SET NULL"), nullable=True, index=True)
    # Ticked off by the assessor once every section has run its full length.
    report_done_at = Column(DateTime, nullable=True)
    report_done_by = Column(Text, nullable=True)  # email of the staff member who ticked it

    cadet = relationship("Cadet", back_populates="activity_log_enrolment")


class ActivityLog(Base):
    """One section of a cadet's award (Skills, Volunteering or Physical) at one
    level: what they're doing, for how long, and who signs it off. The paper
    "Activity Log" sheet's header, with its rows in ActivityLogEntry."""
    __tablename__ = "Activity_Logs"
    __table_args__ = (UniqueConstraint("cadet_id", "section", "level", name="uq_activity_log_section"),)

    id              = Column(Integer, primary_key=True, autoincrement=True)
    cadet_id        = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    section         = Column(Text, nullable=False)  # skills | volunteering | physical
    level           = Column(Text, nullable=False)
    activity        = Column(Text, nullable=False, default="")
    goal            = Column(Text, nullable=False, default="")
    assessor_name   = Column(Text, nullable=False, default="")
    assessor_role   = Column(Text, nullable=False, default="")
    duration_months = Column(Integer, nullable=False)  # 3, 6, 12 or 18
    start_date      = Column(Date, nullable=False)
    # Set when the last week needed is logged and staff have been emailed the
    # PDF; cleared if edits take it back under, so finishing again re-sends it.
    completed_at    = Column(DateTime, nullable=True)
    created_at      = Column(DateTime, nullable=False)
    updated_at      = Column(DateTime, nullable=False)

    cadet   = relationship("Cadet", back_populates="activity_logs")
    entries = relationship("ActivityLogEntry", back_populates="log", cascade="all, delete-orphan",
                           order_by="ActivityLogEntry.date")


class ActivityLogEntry(Base):
    """One thing the cadet did on one day, and for how long."""
    __tablename__ = "Activity_Log_Entries"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    log_id      = Column(Integer, ForeignKey("Activity_Logs.id", ondelete="CASCADE"), nullable=False, index=True)
    date        = Column(Date, nullable=False)
    description = Column(Text, nullable=False)
    minutes     = Column(Integer, nullable=False)
    created_at  = Column(DateTime, nullable=False)
    created_by  = Column(Text, nullable=True)  # email: the cadet, or the staff member who added it
    # The assessor's initials in the PDF's Initials column. They can be someone
    # else's (an instructor who saw it), so who clicked is kept separately.
    signed_off_initials = Column(Text, nullable=True)
    signed_off_by       = Column(Text, nullable=True)  # email of the staff member who recorded it
    signed_off_at       = Column(DateTime, nullable=True)

    log = relationship("ActivityLog", back_populates="entries")


# ─── Usage ────────────────────────────────────────────────────────────────────

class UsageDaily(Base):
    """Successful API calls, counted per day, endpoint and caller. Aggregated
    rather than one row per request so frontends that poll can't bloat it."""
    __tablename__ = "Usage_Daily"
    __table_args__ = (UniqueConstraint("day", "method", "route", "email", name="uq_usage_daily"),)

    id      = Column(Integer, primary_key=True, autoincrement=True)
    day     = Column(Date, nullable=False)
    method  = Column(Text, nullable=False)
    route   = Column(Text, nullable=False)                 # route template, e.g. /cadets/{cin}
    email   = Column(Text, nullable=False, default="")     # "" for unauthenticated calls
    calls   = Column(Integer, nullable=False, default=0)
    last_at = Column(DateTime, nullable=False)


# ─── Audit Trail ──────────────────────────────────────────────────────────────

class AuditEvent(Base):
    """Who did what, for actions the domain tables don't already stamp.

    The squadron holds records on minors, including medical details, so reads
    of that data have to be answerable after the fact — an actor column on the
    record itself can't show who merely *looked*. This covers those reads plus
    deletions and anything that leaves the system (SMS sends, DB restores).

    Deliberately not a full request log: it records the handful of actions
    worth answering for, so it stays small enough to keep for a long retention
    and readable when someone actually has to audit it.
    """
    __tablename__ = "Audit_Events"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    occurred_at = Column(DateTime, nullable=False, index=True)  # indexed for the retention sweep
    actor_email = Column(Text, nullable=False)
    actor_role  = Column(Text, nullable=True)   # staff/snco/nco at the time of the action
    action      = Column(Text, nullable=False)  # e.g. "read", "delete", "send", "restore"
    resource    = Column(Text, nullable=False)  # e.g. "cadet_medical", "stores_order"
    resource_id = Column(Text, nullable=True)   # text so ints and composite keys both fit
    detail      = Column(JSON, nullable=True)   # small extras, e.g. {"count": 12}


# ─── Push notifications ──────────────────────────────────────────────────────

class PushSubscription(Base):
    """One browser or installed app that has agreed to take push notifications.

    The endpoint and keys come from the browser's PushManager and are only
    useful to whoever holds our VAPID private key. A person can have several
    (phone and laptop); each picks its own topics, so the laptop can stay quiet
    while the phone buzzes. Deleted when the push service says it has gone.
    """
    __tablename__ = "Push_Subscriptions"

    id           = Column(Integer, primary_key=True, autoincrement=True)
    email        = Column(Text, nullable=False, index=True)    # lower-cased
    endpoint     = Column(Text, nullable=False, unique=True)
    p256dh       = Column(Text, nullable=False)
    auth         = Column(Text, nullable=False)
    topics       = Column(JSON, nullable=False, default=list)  # keys of core.push.TOPICS
    user_agent   = Column(Text, nullable=True)
    created_at   = Column(DateTime, nullable=False)
    last_sent_at = Column(DateTime, nullable=True)


# ─── Assistant chats ─────────────────────────────────────────────────────────

class AssistantChat(Base):
    """One conversation with the squadron assistant (routers/assistant.py).

    Kept per person so a chat can be picked up again later, and only ever
    shown to the account that started it: questions and answers can name
    cadets with their dates of birth and emails. For the same reason a chat
    is deleted once it's gone unused for a month, unless its owner protected
    it (routers/assistant.py, CHAT_RETENTION).
    """
    __tablename__ = "Assistant_Chats"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    email      = Column(Text, nullable=False, index=True)  # lower-cased owner
    title      = Column(Text, nullable=False)              # the first question cut short, or renamed
    pinned     = Column(Boolean, nullable=False, default=False, server_default="0")  # top of the list
    protected  = Column(Boolean, nullable=False, default=False, server_default="0")  # never auto-deleted
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)          # newest first in the list

    messages = relationship("AssistantMessage", back_populates="chat", cascade="all, delete-orphan",
                            order_by="AssistantMessage.id")


class AssistantMessage(Base):
    """One question or answer in an assistant chat."""
    __tablename__ = "Assistant_Messages"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    chat_id    = Column(Integer, ForeignKey("Assistant_Chats.id", ondelete="CASCADE"), nullable=False, index=True)
    role       = Column(Text, nullable=False)  # "user" | "assistant"
    content    = Column(Text, nullable=False)  # the question, or the answer's Markdown
    # An answer's extras: {charts, tables, follow_ups, calls, model}. None on a question.
    extra      = Column(JSON, nullable=True)
    # The asker's thumbs on an answer: 1 up, -1 down, None not rated. The
    # owner's usage view lists the thumbs-down, which is how wrong answers
    # get found.
    feedback   = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False)

    chat = relationship("AssistantChat", back_populates="messages")


# ─── Programme ───────────────────────────────────────────────────────────────

class ProgrammeNight(Base):
    """One parade night from the monthly programme doc (core/programme.py).
    A month is replaced as a whole on each import, so editing the doc and
    re-importing is how a change gets in."""
    __tablename__ = "Programme_Nights"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    date        = Column(Date, nullable=False, unique=True)
    uniform     = Column(Text, nullable=True)
    duty_nco    = Column(Text, nullable=True)
    imported_at = Column(DateTime, nullable=False)

    sessions = relationship("ProgrammeSession", back_populates="night", cascade="all, delete-orphan",
                            order_by="ProgrammeSession.id")


class ProgrammeSession(Base):
    """What one flight did in one period of a night: one row per flight per
    activity, so a whole-squadron session is a row for each of C, A and B and
    "what was B Flight doing" is one lookup."""
    __tablename__ = "Programme_Sessions"

    id         = Column(Integer, primary_key=True, autoincrement=True)
    night_id   = Column(Integer, ForeignKey("Programme_Nights.id", ondelete="CASCADE"), nullable=False, index=True)
    period     = Column(Integer, nullable=False)   # 1 or 2
    flight     = Column(Text,    nullable=False)   # "C" (probationary), "A" or "B"
    activity   = Column(Text,    nullable=False)   # tidy name, e.g. "Map Reading 2"
    category   = Column(Text,    nullable=False)   # a core.programme.CATEGORIES key
    instructor = Column(Text,    nullable=True)
    # The flight was divided between this and something else at the same time,
    # so being there that night doesn't say a cadet did this one.
    split      = Column(Boolean, nullable=False, default=False, server_default="0")
    raw        = Column(Text,    nullable=False)   # the cell as written, which a re-import matches on
    room       = Column(Text,    nullable=True)    # as the doc's roomings page or the builder named it

    night = relationship("ProgrammeNight", back_populates="sessions")


# ─── Training ────────────────────────────────────────────────────────────────

class ProgrammeLessonLink(Base):
    """Which lesson a programme activity is (routers/training.py): "Map Reading
    2" in the programme is lesson 2 of the Map Reading subject in the theory
    catalogue. Keyed on the activity's tidy name, so a re-import that replaces
    a month's sessions keeps its links.

    The model or the rules suggest a link and staff confirm it. A suggestion
    can be an existing subject (``subject_key``), a subject to add
    (``new_subject``, made when it's accepted), or neither: not a lesson
    (drill, sport, socials). Only confirmed links feed catch-ups."""
    __tablename__ = "Programme_Lesson_Links"

    id          = Column(Integer,  primary_key=True, autoincrement=True)
    activity    = Column(Text,     nullable=False, unique=True)
    subject_key = Column(Text,     nullable=True)
    new_subject = Column(Text,     nullable=True)
    part        = Column(Integer,  nullable=True)
    confirmed   = Column(Boolean,  nullable=False, default=False, server_default="0")
    source      = Column(Text,     nullable=False)  # "ai", "rules" or "staff"
    updated_at  = Column(DateTime, nullable=False)
    updated_by  = Column(Text,     nullable=True)


class TrainingNightSession(Base):
    """One thing running on a training night, with the inputs that decide who
    is in it and how they're grouped (the rules are core/training_plan.py).
    Only the inputs are kept: the groups are worked out afresh from who has
    checked in each time the page asks, so they follow the door."""
    __tablename__ = "Training_Night_Sessions"

    id          = Column(Integer,  primary_key=True, autoincrement=True)
    date        = Column(Date,     nullable=False, index=True)
    position    = Column(Integer,  nullable=False, default=0)
    period      = Column(Integer,  nullable=True)   # 1, 2...; None stands alone
    title       = Column(Text,     nullable=False)
    subject_key = Column(Text,     nullable=True)   # a theory catalogue subject
    part        = Column(Integer,  nullable=True)
    flights     = Column(JSON,     nullable=False, default=list)  # ["A", "B"]; [] is everyone
    pool        = Column(Text,     nullable=False, default="auto")
    include     = Column(Text,     nullable=False, default="all")
    grouping    = Column(Text,     nullable=False, default="one")
    group_count = Column(Integer,  nullable=True)   # for "mixed" grouping
    max_group   = Column(Integer,  nullable=True)
    instructor  = Column(Text,     nullable=True)
    notes       = Column(Text,     nullable=True)
    created_at  = Column(DateTime, nullable=False)
    created_by  = Column(Text,     nullable=True)
    updated_at  = Column(DateTime, nullable=False)


# ─── Drill syllabus ───────────────────────────────────────────────────────────

class DrillStage(Base):
    """One stage of the squadron's progressive drill syllabus. Staff edit the
    stages and lessons on the Drill page; the migration adds a starter list.

    A stage ends with a test (a 5x5 drill test by default). ``max_score`` and
    ``pass_mark`` are optional: with a pass mark, a score decides the result;
    without one, the tester says pass or fail."""
    __tablename__ = "Drill_Stages"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    name      = Column(Text,    nullable=False)
    position  = Column(Integer, nullable=False, default=0)
    test_name = Column(Text,    nullable=True)   # None: the stage has no test
    max_score = Column(Integer, nullable=True)
    pass_mark = Column(Integer, nullable=True)

    lessons = relationship("DrillLesson", back_populates="stage", order_by="DrillLesson.position",
                           cascade="all, delete-orphan")


class DrillLesson(Base):
    """One lesson in a drill stage (turns at the halt, wheeling, ...)."""
    __tablename__ = "Drill_Lessons"

    id       = Column(Integer, primary_key=True, autoincrement=True)
    stage_id = Column(Integer, ForeignKey("Drill_Stages.id", ondelete="CASCADE"), nullable=False, index=True)
    name     = Column(Text,    nullable=False)
    position = Column(Integer, nullable=False, default=0)

    stage = relationship("DrillStage", back_populates="lessons")


class CadetDrillLesson(Base):
    """Where a cadet is on one drill lesson: taught, then passed. A row with
    neither is never kept. Who did each is the recorder's email."""
    __tablename__ = "Cadet_Drill_Lessons"
    __table_args__ = (UniqueConstraint("cadet_id", "lesson_id", name="uq_drill_cadet_lesson"),)

    id        = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id  = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    lesson_id = Column(Integer,    ForeignKey("Drill_Lessons.id", ondelete="CASCADE"), nullable=False, index=True)
    taught_at = Column(DateTime,   nullable=True)
    taught_by = Column(Text,       nullable=True)
    passed_at = Column(DateTime,   nullable=True)
    passed_by = Column(Text,       nullable=True)

    cadet = relationship("Cadet", back_populates="drill_lessons")


class CadetDrillTest(Base):
    """One attempt at a drill stage's test. Every attempt is kept; the stage is
    passed once any attempt passed."""
    __tablename__ = "Cadet_Drill_Tests"

    id        = Column(Integer,    primary_key=True, autoincrement=True)
    cadet_id  = Column(BigInteger, ForeignKey("Cadets.cin", ondelete="CASCADE"), nullable=False, index=True)
    stage_id  = Column(Integer,    ForeignKey("Drill_Stages.id", ondelete="CASCADE"), nullable=False, index=True)
    tested_on = Column(Date,       nullable=False)
    score     = Column(Integer,    nullable=True)
    passed    = Column(Boolean,    nullable=False)
    notes     = Column(Text,       nullable=True)
    tested_by = Column(Text,       nullable=False)
    recorded_at = Column(DateTime, nullable=False)

    cadet = relationship("Cadet", back_populates="drill_tests")


# ─── Programme builder ───────────────────────────────────────────────────────
# The monthly programme built in the SMS site instead of a Google Doc
# (routers/programme_builder.py, core/programme_builder.py). Staff drag
# sessions from the bank onto nights; NCOs read it and comment. Publishing
# writes the PDF to the website and the month into Programme_Nights, which
# stats and training already read, so nothing downstream changes.

class ProgrammeRoom(Base):
    """Somewhere a session can run. Capacity is optional: without it the
    builder can't say a room is too small, only that it's double-booked."""
    __tablename__ = "Programme_Rooms"

    id       = Column(Integer, primary_key=True, autoincrement=True)
    name     = Column(Text,    nullable=False, unique=True)
    capacity = Column(Integer, nullable=True)
    notes    = Column(Text,    nullable=True)
    position = Column(Integer, nullable=False, default=0, server_default="0")
    active   = Column(Boolean, nullable=False, default=True, server_default="1")


class ProgrammeKind(Base):
    """A kind of session beyond, or changing, the built-in ones in
    core.programme.CATEGORIES. A row with a built-in key renames, colours or
    hides it; any other key is a kind staff added. ``colour`` fills the
    session's cell on the printed programme (the old doc's blue courses)."""
    __tablename__ = "Programme_Kinds"

    key      = Column(Text,    primary_key=True)
    label    = Column(Text,    nullable=False)
    colour   = Column(Text,    nullable=True)   # "#4a86e8"
    position = Column(Integer, nullable=False, default=0, server_default="0")
    hidden   = Column(Boolean, nullable=False, default=False, server_default="0")


class ProgrammeBankItem(Base):
    """A session in the bank: something the squadron runs, ready to drop onto
    a night. A placed session copies what it needs, so editing or retiring a
    bank item never rewrites a programme that used it."""
    __tablename__ = "Programme_Bank_Items"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    title       = Column(Text,    nullable=False)
    category    = Column(Text,    nullable=False)  # a kind's key (core.programme.kinds)
    whole_night = Column(Boolean, nullable=False, default=False, server_default="0")
    room_id     = Column(Integer, ForeignKey("Programme_Rooms.id", ondelete="SET NULL"), nullable=True, index=True)
    instructor  = Column(Text,    nullable=True)   # free text, for a guest or "Flight NCOs"
    # Who usually runs it, as person keys; copied onto a session when it's placed.
    people      = Column(JSON,    nullable=False, default=list)
    # A theory catalogue lesson, so the builder can keep lessons in order.
    subject_key = Column(Text,    nullable=True)
    part        = Column(Integer, nullable=True)
    notes       = Column(Text,    nullable=True)
    active      = Column(Boolean, nullable=False, default=True, server_default="1")
    created_at  = Column(DateTime, nullable=False)
    created_by  = Column(Text,    nullable=True)

    room = relationship("ProgrammeRoom")


class ProgrammeDraft(Base):
    """One month's programme in the builder, "YYYY-MM". ``published_at`` is
    the last publish; an ``updated_at`` after it means there are changes the
    website and the record haven't had yet."""
    __tablename__ = "Programme_Drafts"

    id           = Column(Integer, primary_key=True, autoincrement=True)
    month        = Column(Text,    nullable=False, unique=True)
    notes        = Column(Text,    nullable=True)
    # The printed programme's "Important Dates": [{"when": "22-23 Nov", "what": "Blue Fieldcraft Weekend"}].
    key_dates    = Column(JSON,    nullable=False, default=list)
    created_at   = Column(DateTime, nullable=False)
    created_by   = Column(Text,    nullable=True)
    updated_at   = Column(DateTime, nullable=False)
    updated_by   = Column(Text,    nullable=True)
    published_at = Column(DateTime, nullable=True)
    published_by = Column(Text,    nullable=True)

    nights   = relationship("ProgrammeDraftNight", back_populates="programme", cascade="all, delete-orphan",
                            order_by="ProgrammeDraftNight.date")
    comments = relationship("ProgrammeComment", back_populates="programme", cascade="all, delete-orphan",
                            order_by="ProgrammeComment.id")
    changes  = relationship("ProgrammeChange", back_populates="programme", cascade="all, delete-orphan",
                            order_by="ProgrammeChange.id")


class ProgrammeDraftNight(Base):
    """A parade night in a month's programme."""
    __tablename__ = "Programme_Draft_Nights"
    __table_args__ = (UniqueConstraint("programme_id", "date", name="uq_programme_draft_night"),)

    id           = Column(Integer, primary_key=True, autoincrement=True)
    programme_id = Column(Integer, ForeignKey("Programme_Drafts.id", ondelete="CASCADE"), nullable=False, index=True)
    date         = Column(Date,    nullable=False)
    uniform      = Column(Text,    nullable=True)
    duty_nco     = Column(Text,    nullable=True)
    notes        = Column(Text,    nullable=True)

    programme = relationship("ProgrammeDraft", back_populates="nights")
    slots     = relationship("ProgrammeSlot", back_populates="night", cascade="all, delete-orphan",
                             order_by="ProgrammeSlot.id")


class ProgrammeSlot(Base):
    """A session placed on a night: which half (``period`` None is the whole
    night), which flights ([] is everyone), where, and who. ``people`` are
    person keys ("staff:3001", "cadet:1234"): staff and NCOs running it, or
    cadets pulled out of their flight for it."""
    __tablename__ = "Programme_Slots"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    night_id    = Column(Integer, ForeignKey("Programme_Draft_Nights.id", ondelete="CASCADE"), nullable=False,
                         index=True)
    period      = Column(Integer, nullable=True)
    flights     = Column(JSON,    nullable=False, default=list)
    title       = Column(Text,    nullable=False)
    category    = Column(Text,    nullable=False)
    bank_item_id = Column(Integer, ForeignKey("Programme_Bank_Items.id", ondelete="SET NULL"), nullable=True,
                          index=True)
    room_id     = Column(Integer, ForeignKey("Programme_Rooms.id", ondelete="SET NULL"), nullable=True, index=True)
    instructor  = Column(Text,    nullable=True)   # free text, for a guest or "Flight NCOs"
    people      = Column(JSON,    nullable=False, default=list)
    subject_key = Column(Text,    nullable=True)
    part        = Column(Integer, nullable=True)
    notes       = Column(Text,    nullable=True)

    night = relationship("ProgrammeDraftNight", back_populates="slots")
    room  = relationship("ProgrammeRoom")


class ProgrammeComment(Base):
    """A comment on a programme, Google Docs style: a thread starts on the
    programme, a night or a session (``quote`` keeps what it was about, so a
    thread still reads once the session has moved or gone), replies carry
    ``parent_id``, and anyone who can comment can resolve it. ``mentions``
    are the person keys @'d in the body; ``assignee`` is the one asked to act."""
    __tablename__ = "Programme_Comments"

    id           = Column(Integer, primary_key=True, autoincrement=True)
    programme_id = Column(Integer, ForeignKey("Programme_Drafts.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_id    = Column(Integer, ForeignKey("Programme_Comments.id", ondelete="CASCADE"), nullable=True, index=True)
    night_id     = Column(Integer, ForeignKey("Programme_Draft_Nights.id", ondelete="SET NULL"), nullable=True,
                          index=True)
    slot_id      = Column(Integer, ForeignKey("Programme_Slots.id", ondelete="SET NULL"), nullable=True, index=True)
    quote        = Column(Text,    nullable=True)
    author_id    = Column(Integer, ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)
    body         = Column(Text,    nullable=False)
    mentions     = Column(JSON,    nullable=False, default=list)
    assignee     = Column(Text,    nullable=True)
    created_at   = Column(DateTime, nullable=False)
    edited_at    = Column(DateTime, nullable=True)
    resolved_at  = Column(DateTime, nullable=True)
    resolved_by  = Column(Text,    nullable=True)

    programme = relationship("ProgrammeDraft", back_populates="comments")
    author    = relationship("User")
    replies   = relationship("ProgrammeComment", cascade="all, delete-orphan", order_by="ProgrammeComment.id",
                             backref=backref("parent", remote_side=[id]))


class ProgrammeChange(Base):
    """One line of a programme's history ("Moved Drill to 2nd half on 7 Dec"),
    so staff editing the same month can see who changed what."""
    __tablename__ = "Programme_Changes"

    id           = Column(Integer, primary_key=True, autoincrement=True)
    programme_id = Column(Integer, ForeignKey("Programme_Drafts.id", ondelete="CASCADE"), nullable=False, index=True)
    at           = Column(DateTime, nullable=False)
    by           = Column(Text,    nullable=True)
    summary      = Column(Text,    nullable=False)

    programme = relationship("ProgrammeDraft", back_populates="changes")
