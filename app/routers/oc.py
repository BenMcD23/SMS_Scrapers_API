"""OC dashboard — a single OC-only aggregate endpoint.

Real data where it exists (squadron strength, parade turnout, qualification
coverage and expiries); the committee-request section lives on the frontend.
"""

import json
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core import cache, dashboard_query
from core.attendance import ABSENT, AUTHORISED, PRESENT, attendance_state
from core.db import get_db, get_or_create_user
from core.leaving import parse_emails
from core.qualifications import quali_expiry_cutoff
from core.security import is_oc, require_oc, require_user
from database.models import (
    Cadet,
    CadetAttendance,
    CadetQualification,
    DashboardLayout,
    Staff,
    StaffAttendance,
)
from routers.stats import (
    JUNIOR_CLASSIFICATION,
    STATS_CACHE_KEY,
    STATS_CACHE_TTL,
    compute_stats,
)

router = APIRouter()

PARADE_NIGHT = "Parade Night"
# How many recent parade nights the turnout trend covers — roughly a term.
TREND_NIGHTS = 12


def _empty_counts():
    return {PRESENT: 0, AUTHORISED: 0, ABSENT: 0}


def _counts_for_nights(db: Session, model, dates: list[datetime]) -> dict:
    """date -> state counts, for the given parade nights only."""
    if not dates:
        return {}
    rows = (
        db.query(model.date, model.status)
        .filter(model.register_type == PARADE_NIGHT, model.date.in_(dates))
        .all()
    )
    counts: dict = {}
    for row_date, status in rows:
        bucket = counts.setdefault(row_date, _empty_counts())
        bucket[attendance_state(status)] += 1
    return counts


def _attendance_trend(db: Session) -> list[dict]:
    """Turnout over the most recent parade nights, newest last so it charts
    left-to-right in time order."""
    dates = [
        row[0] for row in (
            db.query(CadetAttendance.date)
            .filter(CadetAttendance.register_type == PARADE_NIGHT)
            .distinct()
            .order_by(CadetAttendance.date.desc())
            .limit(TREND_NIGHTS)
            .all()
        )
    ]
    if not dates:
        return []

    cadet_counts = _counts_for_nights(db, CadetAttendance, dates)
    staff_counts = _counts_for_nights(db, StaffAttendance, dates)
    return [
        {
            "date": night.date().isoformat(),
            "cadets": cadet_counts.get(night, _empty_counts()),
            "staff": staff_counts.get(night, _empty_counts()),
        }
        for night in sorted(dates)
    ]


def _quals_query(db: Session, exclude_juniors: bool):
    """Cadet qualifications, optionally limited to cadets past Junior — juniors
    hold few quals, so the OC can drop them to see the trained cohort."""
    query = db.query(CadetQualification).join(Cadet)
    if exclude_juniors:
        query = query.filter(
            Cadet.classification.isnot(None),
            Cadet.classification != JUNIOR_CLASSIFICATION,
        )
    return query


def _qual_summary(db: Session, today: datetime, exclude_juniors: bool) -> dict:
    """Counts behind the expiry table — what's already lapsed matters as much as
    what's about to, and the table only ever showed the future."""
    expired = (
        _quals_query(db, exclude_juniors)
        .filter(CadetQualification.date_expires.isnot(None),
                CadetQualification.date_expires < today)
        .count()
    )
    in_30 = (
        _quals_query(db, exclude_juniors)
        .filter(CadetQualification.date_expires >= today,
                CadetQualification.date_expires <= today + timedelta(days=30))
        .count()
    )
    in_90 = (
        _quals_query(db, exclude_juniors)
        .filter(CadetQualification.date_expires >= today,
                CadetQualification.date_expires <= quali_expiry_cutoff(today))
        .count()
    )
    total = _quals_query(db, exclude_juniors).count()
    return {"total": total, "expired": expired, "expiring_30": in_30, "expiring_90": in_90}


@router.get("/oc/me")
def oc_me(idinfo: dict = Depends(require_user)):
    """Whether the caller is an OC, so the site can show its OC pages without
    keeping its own copy of OC_EMAIL. Any signed-in user may ask.

    GET /access/me answers this along with the role; this stays for a site
    deployed before that existed."""
    return {"is_oc": is_oc(idinfo.get("email", ""))}


@router.get("/oc/dashboard")
def oc_dashboard(
    exclude_juniors: bool = False,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_oc),
):
    # Squadron strength — reuse the stats cache the home page already warms.
    strength = cache.get(STATS_CACHE_KEY)
    if strength is None:
        strength = compute_stats(db)
        cache.set(STATS_CACHE_KEY, strength, STATS_CACHE_TTL)

    now = datetime.now()
    today = datetime(now.year, now.month, now.day)

    staff_rows = db.query(Staff).order_by(Staff.last_name, Staff.first_name).all()
    staff_attendance = [
        {
            "cin": s.cin,
            "name": f"{s.first_name} {s.last_name}".strip(),
            "rank": s.rank or "",
            "attendance": s.attendance or {},
        }
        for s in staff_rows
    ]

    # Qualifications expiring within the next 3 months (everything in-window, not
    # just the un-notified ones the weekly email dedupes on).
    quals = (
        _quals_query(db, exclude_juniors)
        .filter(
            CadetQualification.date_expires >= today,
            CadetQualification.date_expires <= quali_expiry_cutoff(today),
        )
        .order_by(CadetQualification.date_expires)
        .all()
    )
    expiring_quals = [
        {
            "cadet_name": f"{q.cadet.first_name} {q.cadet.last_name}".strip(),
            "qual_type": q.qual_type,
            "date_expires": q.date_expires.strftime("%d/%m/%Y"),
            "days_left": (q.date_expires - now).days,
        }
        for q in quals
    ]

    # Badge coverage over the chosen cohort — both are in the cached stats.
    cohort = strength["non_junior"] if exclude_juniors else strength
    coverage = {"cadets": cohort["total_cadets"], "badges": cohort["badges"]}

    return {
        "strength": {**strength, "total_staff": len(staff_rows)},
        "badge_coverage": coverage,
        "staff_attendance": staff_attendance,
        "attendance_trend": _attendance_trend(db),
        "qual_summary": _qual_summary(db, today, exclude_juniors),
        "expiring_quals": expiring_quals,
    }


# ── Layout ────────────────────────────────────────────────────────────────────
#
# The OC drags the dashboard's sections into the order they want; it's saved
# per user so it follows them between devices and the printed copy matches.

OC_LAYOUT = "oc"
# The sections, in the order a new OC sees them. The site holds the same ids.
OC_SECTIONS = ("committee", "strength", "qualifications", "compliance", "pipeline")


def _normalise_sections(saved: list) -> list[str]:
    """The saved order with sections the page no longer has dropped and any it
    has gained since added at the bottom, so a layout saved before a section
    was added or removed still covers exactly what's on the page."""
    kept = [s for s in dict.fromkeys(saved) if s in OC_SECTIONS]
    return kept + [s for s in OC_SECTIONS if s not in kept]


def _layout_row(db: Session, idinfo: dict) -> tuple:
    user = get_or_create_user(db, idinfo)
    row = (
        db.query(DashboardLayout)
        .filter(DashboardLayout.user_id == user.id, DashboardLayout.dashboard == OC_LAYOUT)
        .first()
    )
    return user, row


def _layout_response(row: DashboardLayout | None) -> dict:
    try:
        saved = json.loads(row.sections) if row else []
    except ValueError:
        saved = []  # A damaged row reads as the default rather than breaking the page.
    return {
        "sections": _normalise_sections(saved if isinstance(saved, list) else []),
        "customised": row is not None,
    }


class DashboardLayoutBody(BaseModel):
    sections: list[str]


@router.get("/oc/dashboard/layout")
def get_dashboard_layout(db: Session = Depends(get_db), idinfo: dict = Depends(require_oc)):
    return _layout_response(_layout_row(db, idinfo)[1])


@router.put("/oc/dashboard/layout")
def save_dashboard_layout(
    body: DashboardLayoutBody,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_oc),
):
    unknown = [s for s in body.sections if s not in OC_SECTIONS]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown section: {', '.join(unknown)}")
    if len(set(body.sections)) != len(body.sections):
        raise HTTPException(status_code=400, detail="Each section can only appear once")
    user, row = _layout_row(db, idinfo)
    if row is None:
        row = DashboardLayout(user_id=user.id, dashboard=OC_LAYOUT)
        db.add(row)
    row.sections = json.dumps(_normalise_sections(body.sections))
    row.updated_at = datetime.now()
    db.commit()
    return _layout_response(row)


@router.delete("/oc/dashboard/layout")
def reset_dashboard_layout(db: Session = Depends(get_db), idinfo: dict = Depends(require_oc)):
    """Back to the default order."""
    _, row = _layout_row(db, idinfo)
    if row is not None:
        db.delete(row)
        db.commit()
    return _layout_response(None)


# ── Custom dashboard ──────────────────────────────────────────────────────────
#
# A second, build-your-own dashboard: the OC adds panels, each a query from
# core.dashboard_query, and drags and resizes them on a 12-column grid. Saved
# per user in the same table as the section order, under its own name.

OC_CUSTOM = "oc-custom"
MAX_PANELS = 40
GRID_COLS = 12


class PanelQueryBody(BaseModel):
    query: dashboard_query.QuerySpec
    range_days: int | None = Field(default=None, ge=1, le=3660)


class Panel(BaseModel):
    id: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=1, max_length=80)
    viz: Literal["bar", "line", "stat", "table"]
    query: dashboard_query.QuerySpec
    x: int = Field(ge=0, lt=GRID_COLS)
    y: int = Field(ge=0, le=1000)
    w: int = Field(ge=1, le=GRID_COLS)
    h: int = Field(ge=1, le=20)


class CustomDashboardBody(BaseModel):
    range_days: int | None = Field(default=90, ge=1, le=3660)
    panels: list[Panel] = Field(default_factory=list, max_length=MAX_PANELS)


def _custom_row(db: Session, idinfo: dict) -> tuple:
    user = get_or_create_user(db, idinfo)
    row = (
        db.query(DashboardLayout)
        .filter(DashboardLayout.user_id == user.id, DashboardLayout.dashboard == OC_CUSTOM)
        .first()
    )
    return user, row


def _custom_response(row: DashboardLayout | None) -> dict:
    try:
        saved = json.loads(row.sections) if row else {}
    except ValueError:
        saved = {}  # A damaged row reads as an empty dashboard rather than breaking the page.
    if not isinstance(saved, dict):
        saved = {}
    panels = saved.get("panels")
    return {
        "range_days": saved.get("range_days", 90),
        # Passed back as saved, even a panel whose field has since left the
        # allowlist: its query answers 400 and the panel says why, rather than
        # vanishing from the OC's dashboard without a word.
        "panels": panels if isinstance(panels, list) else [],
        "customised": row is not None,
    }


@router.get("/oc/custom-dashboard/datasets")
def custom_dashboard_datasets(idinfo: dict = Depends(require_oc)):
    """What a panel can be built from: datasets, their fields and measures."""
    return dashboard_query.catalogue()


@router.post("/oc/custom-dashboard/query")
def custom_dashboard_query(
    body: PanelQueryBody,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_oc),
):
    try:
        return dashboard_query.run(db, body.query, body.range_days)
    except dashboard_query.QueryError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/oc/custom-dashboard")
def get_custom_dashboard(db: Session = Depends(get_db), idinfo: dict = Depends(require_oc)):
    return _custom_response(_custom_row(db, idinfo)[1])


@router.put("/oc/custom-dashboard")
def save_custom_dashboard(
    body: CustomDashboardBody,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_oc),
):
    ids = [p.id for p in body.panels]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="Each panel needs its own id")
    for p in body.panels:
        if p.x + p.w > GRID_COLS:
            raise HTTPException(status_code=400, detail=f"'{p.title}' runs off the side of the grid")
        try:
            dashboard_query.validate(p.query)
        except dashboard_query.QueryError as e:
            raise HTTPException(status_code=400, detail=f"{p.title}: {e}")
    user, row = _custom_row(db, idinfo)
    if row is None:
        row = DashboardLayout(user_id=user.id, dashboard=OC_CUSTOM)
        db.add(row)
    row.sections = json.dumps(body.model_dump())
    row.updated_at = datetime.now()
    db.commit()
    return _custom_response(row)


# ── Leaver email template ─────────────────────────────────────────────────────
#
# The email the OC sends to a leaver's parents from their own account. Saved per
# user in DashboardLayout (like the custom dashboard) so it needs no migration.
# {{ cadet_name }} and {{ weeks_absent }} are filled in by the site per cadet.

OC_LEAVING_EMAIL = "oc-leaving-email"


class LeavingEmailBody(BaseModel):
    subject: str = Field(max_length=200)
    body: str = Field(min_length=1, max_length=5000)


def _leaving_email_response(row: DashboardLayout | None) -> dict:
    try:
        saved = json.loads(row.sections) if row else {}
    except ValueError:
        saved = {}  # A damaged row reads as "nothing saved" so the site falls back to its default.
    if not isinstance(saved, dict):
        saved = {}
    subject, body = saved.get("subject"), saved.get("body")
    if not isinstance(subject, str) or not isinstance(body, str):
        return {"subject": None, "body": None}
    return {"subject": subject, "body": body}


def _leaving_email_row(db: Session, idinfo: dict) -> tuple:
    user = get_or_create_user(db, idinfo)
    row = (
        db.query(DashboardLayout)
        .filter(DashboardLayout.user_id == user.id, DashboardLayout.dashboard == OC_LEAVING_EMAIL)
        .first()
    )
    return user, row


@router.get("/oc/leaving-email")
def get_leaving_email(db: Session = Depends(get_db), idinfo: dict = Depends(require_oc)):
    """The saved template, or ``null`` subject and body when none is saved."""
    return _leaving_email_response(_leaving_email_row(db, idinfo)[1])


@router.put("/oc/leaving-email")
def save_leaving_email(
    body: LeavingEmailBody,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_oc),
):
    user, row = _leaving_email_row(db, idinfo)
    if row is None:
        row = DashboardLayout(user_id=user.id, dashboard=OC_LEAVING_EMAIL)
        db.add(row)
    row.sections = json.dumps({"subject": body.subject, "body": body.body})
    row.updated_at = datetime.now()
    db.commit()
    return _leaving_email_response(row)


@router.delete("/oc/leaving-email")
def reset_leaving_email(db: Session = Depends(get_db), idinfo: dict = Depends(require_oc)):
    """Back to the site's default wording."""
    _, row = _leaving_email_row(db, idinfo)
    if row is not None:
        db.delete(row)
        db.commit()
    return _leaving_email_response(None)


class ParentEmails(BaseModel):
    emails: str = ""


def _cadet_parent_emails(raw: str | None) -> list[str]:
    try:
        return parse_emails(raw)
    except ValueError:
        # Saved values were validated; a hand-edited bad row shouldn't 500 the page.
        return [p for p in (raw or "").split(";") if "@" in p]


@router.get("/oc/parent-emails")
def parent_emails(db: Session = Depends(get_db), idinfo: dict = Depends(require_oc)):
    """Every parent address on file, ready to paste into a BCC.

    ``bcc`` is ``a@x;b@y;c@z``, de-duplicated across cadets (siblings share a
    parent). The site never emails parents itself — the OC sends from their own
    account. ``cadets`` lets the dashboard edit each cadet's addresses and shows
    who is still missing.
    """
    rows = db.query(Cadet).order_by(Cadet.last_name, Cadet.first_name).all()
    cadets = [
        {
            "cin": c.cin,
            "name": f"{c.first_name} {c.last_name}".strip(),
            "flight": c.flight,
            "parentEmails": _cadet_parent_emails(c.parent_emails),
        }
        for c in rows
    ]
    unique: dict[str, str] = {}
    for c in cadets:
        for email in c["parentEmails"]:
            unique.setdefault(email.lower(), email)
    return {
        "bcc": ";".join(unique.values()),
        "count": len(unique),
        "missing": sum(1 for c in cadets if not c["parentEmails"]),
        "cadets": cadets,
    }


@router.put("/oc/parent-emails/{cin}")
def set_parent_emails(
    cin: int,
    body: ParentEmails,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_oc),
):
    """Replace one cadet's parent addresses. Accepts ``;``, comma or newline
    separated text; an empty string clears them."""
    cadet = db.query(Cadet).filter(Cadet.cin == cin).first()
    if not cadet:
        raise HTTPException(status_code=404, detail=f"Cadet with CIN {cin} not found.")
    try:
        emails = parse_emails(body.emails)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    cadet.parent_emails = ";".join(emails) or None
    db.commit()
    return {"cin": cin, "parentEmails": emails}
