"""Cadet records — search, list, detail, audit, and staff edits. Theory lessons
are routers/theory.py."""

import io
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import exists, or_, update
from sqlalchemy.orm import Session, selectinload

from core import cache, contact_audit, portal_data
from core.attendance import attendance_state
from core.audit import record_audit
from core.db import escape_like, get_db
from core.http import content_disposition
from core.qualifications import (
    BADGE_TYPE_BY_KEY,
    BADGE_TYPES,
    flying_blue_stages,
    held_level,
    qual_names_with_flights,
)
from core.ratelimit import limiter
from core.security import require_staff, require_staff_or_nco, require_staff_or_snco
from core.xlsx_export import table_to_xlsx
from database.database import Base
from database.models import (
    AssessmentSheet,
    BadgeOrder,
    BadgeOrderItem,
    BadgeOrderListEntry,
    Cadet,
    CadetAttendance,
    CadetDietary,
    CadetEvent,
    CadetMedical,
    CadetPortalData,
    CadetWht,
    NcoComment,
    NcoCommentReply,
    RemovedCadet,
    StoresOrder,
)
from texts.phone import clean_mobile

router = APIRouter()

CADETS_CACHE_KEY = "cadets:list"
CADETS_CACHE_TTL = 60


def invalidate_cadet_caches():
    """Drop caches derived from the cadet roster. Call from any write that
    changes cadet data (staff edits, scraper imports)."""
    cache.invalidate(CADETS_CACHE_KEY)
    cache.invalidate("stats:current")


class CadetPatch(BaseModel):
    email: str | None = None
    banned: bool | None = None
    # The mobile the cadet gets parade-night texts on. Staff can set it here for
    # a cadet who won't set it themselves; the same number the portal writes.
    phone_number: str | None = None


def _cadet_summary(c: Cadet) -> dict:
    return {
        "cin":            c.cin,
        "first_name":     c.first_name,
        "last_name":      c.last_name,
        "rank":           c.rank,
        "flight":         c.flight,
        "classification": c.classification,
    }


@router.get("/cadets/search")
# Free-text roster lookup available to every NCO, so it's the cheapest way to
# enumerate cadet names. Generous enough for type-ahead, tight enough to make
# scraping the roster slow.
@limiter.limit("60/minute")
def search_cadets(
    request: Request,
    q: str = "",
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_nco),
):
    if not q or len(q.strip()) < 2:
        return []

    search = f"%{escape_like(q.strip())}%"
    cadets = db.query(Cadet).filter(
        or_(
            Cadet.first_name.ilike(search, escape="\\"),
            Cadet.last_name.ilike(search, escape="\\"),
            (Cadet.first_name + " " + Cadet.last_name).ilike(search, escape="\\"),
        )
    ).order_by(Cadet.last_name, Cadet.first_name).limit(10).all()

    return [_cadet_summary(c) for c in cadets]


@router.get("/cadets")
def list_cadets(
    db: Session = Depends(get_db),
    # SNCOs too: the inspection sheet builds its flight tabs from this roster,
    # so staff-only here meant an SNCO saw "No cadets found for this flight".
    # Same fields /cadets/search already returns to every NCO.
    idinfo: dict = Depends(require_staff_or_snco),
):
    cached = cache.get(CADETS_CACHE_KEY)
    if cached is not None:
        return cached
    cadets = db.query(Cadet).order_by(Cadet.last_name, Cadet.first_name).all()
    # missing_since drives the overview's "not seen on SMS" banner.
    result = [{**_cadet_summary(c), "missing_since": c.missing_since.isoformat() if c.missing_since else None}
              for c in cadets]
    cache.set(CADETS_CACHE_KEY, result, CADETS_CACHE_TTL)
    return result


# ─── Audit helpers ────────────────────────────────────────────────────────────

def _is_expired(q, today) -> bool:
    """True if the qualification has an expiry date that has already passed.
    Quals with no expiry (``date_expires is None``) never expire. Compared on
    the date (not datetime) so a qual is only expired the day *after* it lapses."""
    return q.date_expires is not None and q.date_expires.date() < today


def _award_date(badge, level, qual_objs):
    """ISO date the cadet gained ``badge`` at its held ``level`` — the
    date_achieved of the qual record matching that level's patterns, or None."""
    if level is None:
        return None
    lv = next((L for L in badge.levels if L.level == level), None)
    if lv is None:
        return None
    for q in qual_objs:
        if lv.matches(q.qual_type):
            return q.date_achieved.date().isoformat() if q.date_achieved else None
    return None


# The squadron's weapon systems, always offered in the audit even when nobody
# holds one. Any other weapon Bader returns is offered after them.
WHT_WEAPONS = ("L98A2", "Scorpion (magazine fed)", "Scorpion (single shot)")
# A weapon handling test is audited like a qualification whose levels are
# "current" and "expired", keyed "wht:<weapon>" in the catalog.
WHT_PREFIX = "wht:"


def _wht_status(w, today: date) -> str:
    # No expiry date counts as expired: a safety audit mustn't show an
    # unknown as cleared.
    return "current" if w.date_expires and w.date_expires >= today else "expired"


def _wht_check(c, weapon: str, today: date) -> dict:
    """The cadet's newest test on ``weapon``, shaped like a qualification check."""
    latest = max((w for w in c.whts if w.weapon == weapon), key=lambda w: w.date_passed, default=None)
    return {
        "qual_type": WHT_PREFIX + weapon,
        "display_name": f"{weapon} WHT",
        "kind": "wht",
        "level": _wht_status(latest, today) if latest else None,
        "has": latest is not None,
        "date_achieved": latest.date_passed.isoformat() if latest else None,
        "date_expires": latest.date_expires.isoformat() if latest and latest.date_expires else None,
        "awarded_by": latest.awarded_by if latest else None,
    }


def _build_audit_result(cadets, qualifications, include_medical, include_dietary,
                        include_missing_attachments=False):
    # `qualifications` is a list of badge-type keys from the catalog. Unknown
    # keys are ignored so the frontend can't crash the audit.
    badges = [BADGE_TYPE_BY_KEY[k] for k in qualifications if k in BADGE_TYPE_BY_KEY]
    weapons = [k[len(WHT_PREFIX):] for k in qualifications if k.startswith(WHT_PREFIX)]
    today = date.today()
    results = []
    for c in cadets:
        entry = {**_cadet_summary(c)}
        # Expired qualifications are ignored everywhere in the audit — a lapsed
        # qual must never report the cadet as still holding it.
        active_quals = [q for q in c.qualifications if not _is_expired(q, today)]
        if include_missing_attachments:
            entry["missing_attachments"] = [
                q.qual_type for q in active_quals if q.has_attachment is False
            ]
        if badges:
            qual_names = qual_names_with_flights([q.qual_type for q in active_quals], c.flights)
            entry["qualifications_check"] = [
                {
                    "qual_type": b.key,
                    "display_name": b.name,
                    "kind": b.kind,
                    "level": (lvl := held_level(b, qual_names)),
                    "has": lvl is not None,
                    "date_achieved": _award_date(b, lvl, active_quals),
                }
                for b in badges
            ]
        if weapons:
            entry.setdefault("qualifications_check", []).extend(_wht_check(c, w, today) for w in weapons)
        if include_medical:
            entry["allergies"] = [
                {
                    "allergy_name": m.allergy_name,
                    "auto_injector": m.auto_injector,
                    "severity": m.severity,
                    "details": m.details,
                }
                for m in c.medical
            ]
        if include_dietary:
            entry["dietary"] = [
                {"name": d.name, "details": d.details}
                for d in c.dietary
            ]
        results.append(entry)
    return results


# ─── Fieldcraft lessons (must be before /cadets/{cin}) ────────────────────────

def _fieldcraft_done(db: Session) -> tuple[dict[int, dict[int, dict]], datetime | None]:
    """{cin: {lessonId: lesson}} from each synced cadet's portal fieldcraft
    record, and when the newest of those was synced."""
    rows = (db.query(CadetPortalData.cadet_id, CadetPortalData.data, CadetPortalData.synced_at)
            .filter(CadetPortalData.dataset == "fieldcraft").all())
    return ({cin: portal_data.fieldcraft_lessons(data) for cin, data, _ in rows},
            max((at for *_, at in rows), default=None))


@router.get("/cadets/fieldcraft")
def fieldcraft_progress(db: Session = Depends(get_db), idinfo: dict = Depends(require_staff)):
    """Who has had which fieldcraft lesson, from the Volunteer Portal (Bader
    only records the finished badge). Read-only: lessons are recorded on the
    portal. `done` maps lessonId to the date it was done (None when the portal
    has no date); `synced` is False for a cadet the sync has no record for, so
    the page can say "unknown" rather than "not done"."""
    done, synced_at = _fieldcraft_done(db)
    cadets = db.query(Cadet).order_by(Cadet.last_name, Cadet.first_name).all()
    return {
        "synced_at": synced_at.isoformat() if synced_at else None,
        "levels": portal_data.fieldcraft_syllabus(done.values()),
        "cadets": [
            {
                **_cadet_summary(c),
                "synced": c.cin in done,
                "done": {
                    str(i): ls["completed_on"].isoformat() if ls["completed_on"] else None
                    for i, ls in done.get(c.cin, {}).items()
                },
            }
            for c in cadets
        ],
    }


def _cadet_fieldcraft(db: Session, cin: int) -> list[dict] | None:
    """The cadet's lessons against the syllabus, level by level; None if the
    sync has no fieldcraft record for them."""
    done, _ = _fieldcraft_done(db)
    if cin not in done:
        return None

    def lesson(entry: dict) -> dict:
        had = done[cin].get(entry["lesson_id"]) or {}
        when = had.get("completed_on")
        return {**entry, "done": bool(had), "completed_on": when.isoformat() if when else None,
                "delivered_by": had.get("delivered_by")}

    return [{"level": lvl["level"], "lessons": [lesson(e) for e in lvl["lessons"]]}
            for lvl in portal_data.fieldcraft_syllabus(done.values())]


# ─── Audit routes (must be before /cadets/{cin}) ──────────────────────────────

@router.get("/cadets/audit/badge-types")
def audit_badge_types(
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """The qualification catalog — badge types, their kind, and ordered levels
    (highest first) — so the frontend can build the audit UI dynamically. Weapon
    handling tests come last, one per weapon, with kind "wht"."""
    seen = {w for (w,) in db.query(CadetWht.weapon).distinct()}
    weapons = [*WHT_WEAPONS, *sorted(seen - set(WHT_WEAPONS))]
    return [
        *(
            {
                "key": b.key,
                "name": b.name,
                "kind": b.kind,
                "levels": [lvl.level for lvl in b.levels],
            }
            for b in BADGE_TYPES
        ),
        *(
            {"key": WHT_PREFIX + w, "name": w, "kind": "wht", "levels": ["current", "expired"]}
            for w in weapons
        ),
    ]


@router.get("/cadets/audit/medical")
def audit_medical(
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    cadets = (
        db.query(Cadet)
        .filter(
            or_(
                exists().where(CadetMedical.cadet_id == Cadet.cin),
                exists().where(CadetDietary.cadet_id == Cadet.cin),
            )
        )
        .options(selectinload(Cadet.medical), selectinload(Cadet.dietary))
        .order_by(Cadet.last_name, Cadet.first_name)
        .all()
    )
    result = [
        {
            **_cadet_summary(c),
            "allergies": [
                {
                    "id": m.id,
                    "allergy_name": m.allergy_name,
                    "auto_injector": m.auto_injector,
                    "severity": m.severity,
                    "details": m.details,
                }
                for m in c.medical
            ],
            "dietary": [
                {"id": d.id, "name": d.name, "details": d.details}
                for d in c.dietary
            ],
        }
        for c in cadets
    ]
    # Special-category data on minors — the read itself is the thing worth
    # answering for, and nothing on the record can show who merely looked.
    # After building the answer: its commit expires every row loaded above, and
    # each would be fetched again, one cadet at a time.
    record_audit(
        db, idinfo,
        action="read", resource="cadet_medical",
        detail={"cadet_count": len(result)},
    )
    return result


class AuditCheckBody(BaseModel):
    cadet_cins: list[int] = []
    qualifications: list[str] = []
    include_medical: bool = False
    include_dietary: bool = False
    include_missing_attachments: bool = False


def _audit_load_options(body) -> list:
    """Eager-load only the relationships this audit will actually serialise,
    so the result is built in a fixed number of queries however many cadets
    are checked."""
    opts = [selectinload(Cadet.qualifications), selectinload(Cadet.flights)]
    if any(k.startswith(WHT_PREFIX) for k in body.qualifications):
        opts.append(selectinload(Cadet.whts))
    if body.include_medical:
        opts.append(selectinload(Cadet.medical))
    if body.include_dietary:
        opts.append(selectinload(Cadet.dietary))
    return opts


@router.post("/cadets/audit/check")
def audit_check_cadets(
    body: AuditCheckBody,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    query = db.query(Cadet).options(*_audit_load_options(body))
    if body.cadet_cins:
        query = query.filter(Cadet.cin.in_(body.cadet_cins))
    # Empty list means check all cadets
    cadets = query.order_by(Cadet.last_name, Cadet.first_name).all()
    return _build_audit_result(cadets, body.qualifications, body.include_medical,
                               body.include_dietary, body.include_missing_attachments)


class EventAuditBody(BaseModel):
    event_id: int
    qualifications: list[str] = []
    include_medical: bool = False
    include_dietary: bool = False
    include_missing_attachments: bool = False


@router.post("/cadets/audit/event-check")
def audit_event_cadets(
    body: EventAuditBody,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    cadet_cins = [
        cadet_id
        for (cadet_id,) in db.query(CadetEvent.cadet_id)
        .filter(CadetEvent.event_id == body.event_id)
        .all()
    ]
    cadets = (
        db.query(Cadet)
        .filter(Cadet.cin.in_(cadet_cins))
        .options(*_audit_load_options(body))
        .order_by(Cadet.last_name, Cadet.first_name)
        .all()
    )
    return _build_audit_result(cadets, body.qualifications, body.include_medical,
                               body.include_dietary, body.include_missing_attachments)


class AuditExportBody(BaseModel):
    filename: str = "Audit"
    headers: list[str] = Field(max_length=200)
    # Cells arrive as displayed; ISO date strings become real Excel dates.
    rows: list[list[str | int | None]] = Field(max_length=5000)


@router.post("/cadets/audit/export")
def audit_export(
    body: AuditExportBody,
    idinfo: dict = Depends(require_staff),
):
    """The audit results table as an .xlsx. The frontend sends the rows exactly
    as filtered and sorted on screen, so the sheet matches what staff are
    looking at without re-implementing the table's client-side filters here."""
    xlsx = table_to_xlsx(body.headers, body.rows, sheet_title="Audit")
    return StreamingResponse(
        io.BytesIO(xlsx),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": content_disposition("attachment", f"{body.filename}.xlsx", "Audit.xlsx")},
    )


# ─── Contact details audit ────────────────────────────────────────────────────

def _contact_audit_rows(db: Session) -> list[dict]:
    cadets = (
        db.query(Cadet)
        .filter(Cadet.missing_since.is_(None))  # gone from SMS: nobody to chase
        .options(selectinload(Cadet.contacts))
        .order_by(Cadet.last_name, Cadet.first_name)
        .all()
    )
    return [contact_audit.audit_cadet(c) for c in cadets]


@router.get("/cadets/audit/contacts")
def audit_contacts(
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Each cadet's Bader contact details checked: their own email and phone,
    that neither is a parent's, and a parent contact with both. See
    core/contact_audit.py for the rules."""
    rows = _contact_audit_rows(db)
    # Every parent's phone and email in one answer: worth a record of who read it.
    record_audit(db, idinfo, action="read", resource="cadet_contacts", detail={"cadet_count": len(rows)})
    return {"checks": [{"key": k, "label": label} for k, label in contact_audit.CHECKS], "cadets": rows}


@router.get("/cadets/audit/contacts/export")
def audit_contacts_export(
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """The contact audit for every cadet as an .xlsx, Good/Bad per check.
    Built here rather than from the page's rows so the sheet always holds
    every cadet, whatever the page was filtered to."""
    rows = _contact_audit_rows(db)
    record_audit(db, idinfo, action="export", resource="cadet_contacts", detail={"cadet_count": len(rows)})
    headers, table = contact_audit.export_table(rows)
    xlsx = table_to_xlsx(headers, table, sheet_title="Contact audit",
                         fills={"Good": "D1FAE5", "Bad": "FEE2E2", "Not checked": "FEF3C7"})
    name = f"Contact audit {date.today().isoformat()}.xlsx"
    return StreamingResponse(
        io.BytesIO(xlsx),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": content_disposition("attachment", name, "Contact audit.xlsx")},
    )


# ─── Removing a cadet who has left SMS ────────────────────────────────────────

def _delete_cadet_records(db: Session, cin: int) -> int:
    """Delete everything that hangs off a cadet, except what outlives them.

    Stores orders are kept, detached and closed, because the stock insights
    count their sizes. Every other table with a key to Cadets is found from the schema, so a new one can't block the
    delete. Returns how many orders were kept.
    """
    kept_orders = db.execute(
        update(StoresOrder).where(StoresOrder.cadet_id == cin)
        .values(cadet_id=None, completed=True)
    ).rowcount
    comments = db.query(NcoComment.id).filter(NcoComment.cadet_id == cin).scalar_subquery()
    db.query(NcoCommentReply).filter(NcoCommentReply.comment_id.in_(comments)).delete(synchronize_session=False)

    badge_items = (db.query(BadgeOrderItem.id).join(BadgeOrder)
                   .filter(BadgeOrder.cadet_id == cin).scalar_subquery())
    db.execute(update(BadgeOrderListEntry).where(BadgeOrderListEntry.order_item_id.in_(badge_items))
               .values(order_item_id=None))
    db.query(BadgeOrderItem).filter(BadgeOrderItem.id.in_(badge_items)).delete(synchronize_session=False)

    cadets = Cadet.__table__
    for table in reversed(Base.metadata.sorted_tables):
        for fk in table.foreign_keys:
            if fk.column.table is cadets and table.name != "Stores_Orders":
                db.execute(table.delete().where(fk.parent == cin))
    return kept_orders


@router.delete("/cadets/{cin}")
def remove_cadet(
    cin: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Remove a cadet the scraper no longer finds on SMS, and everything of
    theirs bar their stores orders. Their CIN is remembered so the scraper
    doesn't add them back while Bader still lists them."""
    cadet = db.get(Cadet, cin)
    if not cadet:
        raise HTTPException(status_code=404, detail="Cadet not found")
    if cadet.missing_since is None:
        raise HTTPException(status_code=409, detail="This cadet is still on SMS, so can't be removed.")

    kept_orders = _delete_cadet_records(db, cin)
    db.merge(RemovedCadet(cin=cin, first_name=cadet.first_name, last_name=cadet.last_name,
                          removed_at=datetime.now(), removed_by=idinfo.get("email")))
    db.query(Cadet).filter(Cadet.cin == cin).delete(synchronize_session=False)
    db.commit()
    invalidate_cadet_caches()
    return {"status": "success", "kept_orders": kept_orders}


# ─── Individual cadet routes ──────────────────────────────────────────────────

@router.get("/cadets/{cin}")
def get_cadet(
    cin: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    cadet = (
        db.query(Cadet)
        .filter(Cadet.cin == cin)
        .options(
            selectinload(Cadet.qualifications),
            selectinload(Cadet.cadet_events).selectinload(CadetEvent.event),
            # Sheet metadata only — the stored PDF blobs stay in the DB.
            selectinload(Cadet.assessment_sheets)
            .defer(AssessmentSheet.pdf_data)
            .defer(AssessmentSheet.lesson_plan_pdf),
            selectinload(Cadet.medical),
            selectinload(Cadet.dietary),
            selectinload(Cadet.flights),
        )
        .first()
    )
    if not cadet:
        raise HTTPException(status_code=404, detail=f"Cadet with CIN {cin} not found.")

    qualifications = [
        {
            "id": q.id,
            "qualification_name": q.qual_type.replace("_", " ").title(),
            "achieved_date": q.date_achieved.isoformat() if q.date_achieved else None,
            "expires_date": q.date_expires.isoformat() if q.date_expires else None,
            "status": q.status,
        }
        for q in cadet.qualifications
    ]

    events = [
        {
            "id": e.id,
            "event_name": e.event.title if e.event else f"Event {e.event_id}",
            "event_date": None,
            "attended": True,
        }
        for e in cadet.cadet_events
    ]

    assessments = [
        {
            "id": a.id,
            "assessment_type": a.assessment_type,
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "passed": a.fields.get("passed") if a.fields else None,
            "total_score": a.fields.get("total_score") if a.fields else None,
            "exercise_name": a.fields.get("exercise_name") if a.fields else None,
            "assessor_name": a.fields.get("assessor_name") if a.fields else None,
        }
        for a in cadet.assessment_sheets
    ]

    return {
        **_cadet_summary(cadet),
        "email": cadet.email,
        "phone_number": cadet.phone_number,
        "date_of_birth": cadet.date_of_birth.isoformat() if cadet.date_of_birth else None,
        "joined_on": cadet.joined_on.isoformat() if cadet.joined_on else None,
        "classification_dates": cadet.classification_dates or {},
        "banned": cadet.banned,
        "qualifications": qualifications,
        "flights": [
            {
                "id": f.id,
                "date": f.date.isoformat(),
                "activity": f.activity,
                "aircraft": f.aircraft,
                "category": f.category,
                "duty": f.duty,
                "sortie": f.sortie,
                "unit": f.unit,
                "minutes": f.minutes,
            }
            for f in cadet.flights
        ],
        "flying_blue_stages": flying_blue_stages([q.qual_type for q in cadet.qualifications], cadet.flights),
        "fieldcraft": _cadet_fieldcraft(db, cin),
        "events": events,
        "assessments": assessments,
        "allergies": [
            {
                "id": m.id,
                "allergy_name": m.allergy_name,
                "auto_injector": m.auto_injector,
                "severity": m.severity,
                "details": m.details,
            }
            for m in cadet.medical
        ],
        "dietary": [
            {"id": d.id, "name": d.name, "details": d.details}
            for d in cadet.dietary
        ],
    }


def attendance_to_dict(record):
    """Shared by the cadet and staff attendance endpoints — the two tables hold
    the same scraped register columns."""
    return {
        "id": record.id,
        "date": record.date.isoformat(),
        "registerType": record.register_type,
        "status": record.status,
        # Classified here so the UI never re-implements the rule.
        "state": attendance_state(record.status),
        "unit": record.unit,
    }


@router.get("/cadets/{cin}/attendance")
def cadet_attendance(
    cin: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Full scraped attendance register, newest first. Returned whole — the
    client filters and totals it, so changing the date range costs no request."""
    rows = (
        db.query(CadetAttendance)
        .filter(CadetAttendance.cadet_id == cin)
        .order_by(CadetAttendance.date.desc())
        .all()
    )
    return [attendance_to_dict(r) for r in rows]


@router.patch("/cadets/{cin}")
def patch_cadet(
    cin: int,
    data: CadetPatch,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    cadet = db.query(Cadet).filter(Cadet.cin == cin).first()
    if not cadet:
        raise HTTPException(status_code=404, detail=f"Cadet with CIN {cin} not found.")

    # Only update fields that were explicitly provided
    update_data = data.model_dump(exclude_unset=True)
    if "phone_number" in update_data:
        try:
            # Stored as NULL rather than "", which is how a cadet comes off the
            # text list — list_recipients reads the two the same way.
            update_data["phone_number"] = clean_mobile(update_data["phone_number"]) or None
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    for field, value in update_data.items():
        setattr(cadet, field, value)

    db.commit()
    db.refresh(cadet)
    invalidate_cadet_caches()

    # The stored values, not the typed ones — a number is normalised on the way
    # in, and the page would otherwise show what was typed until the next load.
    return {
        "status": "success",
        "message": f"Cadet {cin} updated.",
        "updated_fields": list(update_data.keys()),
        "values": update_data,
    }
