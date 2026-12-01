"""The discipline log: what a cadet did and what was done about it.

Kept by the adult SNCOs, so it is staff-only throughout. Cadet NCOs and SNCOs
never see it, not even their own entries: it is staff's record of how a matter
was handled, and a cadet's parents ask staff, not the portal.

Any staff member can read every entry, so whoever picks a matter up next week
sees how it was left. Only the author can edit or delete one (or anyone, once
the author's account has gone), as with the NCO staff notes.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from core.db import get_db, get_or_create_user
from core.security import require_staff
from database.models import Cadet, DisciplineEntry, User
from routers.nco_appraisals import cadet_name

router = APIRouter()

MAX_TEXT_CHARS = 4000


class EntryBody(BaseModel):
    cadet_cin: int
    incident_date: str | None = None  # "YYYY-MM-DD"; today when omitted
    description: str
    action_taken: str | None = None


class EditBody(BaseModel):
    incident_date: str | None = None
    description: str
    action_taken: str | None = None
    # Logging against the wrong cadet is the likeliest slip, so it can move.
    cadet_cin: int | None = None


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _user_name(user: User | None) -> str:
    if not user:
        return "Former staff"
    return f"{user.first_name or ''} {user.last_name or ''}".strip() or user.email


def _parse_date(value: str | None) -> datetime:
    """An entry is filed against a day, not a moment: midnight that day. A date
    in the future is refused, as nothing can have happened yet."""
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if not value:
        return today
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    parsed = parsed.replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    if parsed > today:
        raise HTTPException(status_code=400, detail="The date can't be in the future")
    return parsed


def _clean(text: str | None, *, required: bool) -> str | None:
    value = (text or "").strip()
    if not value:
        if required:
            raise HTTPException(status_code=400, detail="Say what happened")
        return None
    return value[:MAX_TEXT_CHARS]


def _cadet_or_404(db: Session, cin: int) -> Cadet:
    cadet = db.query(Cadet).filter(Cadet.cin == cin).first()
    if not cadet:
        raise HTTPException(status_code=404, detail=f"No cadet with CIN {cin}")
    return cadet


def _can_change(entry: DisciplineEntry, user: User) -> bool:
    return entry.author_id is None or entry.author_id == user.id


def _to_dict(entry: DisciplineEntry, viewer: User) -> dict:
    cadet = entry.cadet
    return {
        "id": entry.id,
        "cadet_cin": entry.cadet_id,
        # The live name while the cadet's still here, so a promotion shows; the
        # snapshot once they've gone.
        "cadet_name": cadet_name(cadet) if cadet else entry.cadet_name,
        "flight": cadet.flight if cadet else None,
        "incident_date": _iso(entry.incident_date),
        "description": entry.description,
        "action_taken": entry.action_taken,
        "logged_by": _user_name(entry.author),
        "is_mine": entry.author_id == viewer.id,
        "can_change": _can_change(entry, viewer),
        "created_at": _iso(entry.created_at),
        "updated_at": _iso(entry.updated_at),
    }


def _query(db: Session):
    return db.query(DisciplineEntry).options(
        joinedload(DisciplineEntry.author), joinedload(DisciplineEntry.cadet),
    ).order_by(
        DisciplineEntry.incident_date.desc(), DisciplineEntry.created_at.desc(), DisciplineEntry.id.desc(),
    )


def _get_or_404(db: Session, entry_id: int) -> DisciplineEntry:
    entry = _query(db).filter(DisciplineEntry.id == entry_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")
    return entry


@router.get("/discipline")
def list_entries(
    cin: int | None = None,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Every entry, newest first, or one cadet's with `?cin=`."""
    user = get_or_create_user(db, idinfo)
    query = _query(db)
    if cin is not None:
        query = query.filter(DisciplineEntry.cadet_id == cin)
    return {"entries": [_to_dict(e, user) for e in query.all()]}


@router.post("/discipline", status_code=201)
def create_entry(
    body: EntryBody,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    user = get_or_create_user(db, idinfo)
    description = _clean(body.description, required=True)
    action = _clean(body.action_taken, required=False)
    when = _parse_date(body.incident_date)
    cadet = _cadet_or_404(db, body.cadet_cin)

    entry = DisciplineEntry(
        cadet_id=cadet.cin, cadet_name=cadet_name(cadet), author_id=user.id,
        incident_date=when, description=description, action_taken=action,
        created_at=datetime.now(),
    )
    db.add(entry)
    db.commit()
    return _to_dict(_get_or_404(db, entry.id), user)


@router.put("/discipline/{entry_id}")
def edit_entry(
    entry_id: int,
    body: EditBody,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    user = get_or_create_user(db, idinfo)
    entry = _get_or_404(db, entry_id)
    if not _can_change(entry, user):
        raise HTTPException(status_code=403, detail="You can only edit entries you logged")
    entry.description = _clean(body.description, required=True)
    entry.action_taken = _clean(body.action_taken, required=False)
    if body.incident_date is not None:
        entry.incident_date = _parse_date(body.incident_date)
    if body.cadet_cin is not None and body.cadet_cin != entry.cadet_id:
        cadet = _cadet_or_404(db, body.cadet_cin)
        entry.cadet_id, entry.cadet_name = cadet.cin, cadet_name(cadet)
    entry.updated_at = datetime.now()
    db.commit()
    return _to_dict(_get_or_404(db, entry_id), user)


@router.delete("/discipline/{entry_id}")
def delete_entry(
    entry_id: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    user = get_or_create_user(db, idinfo)
    entry = _get_or_404(db, entry_id)
    if not _can_change(entry, user):
        raise HTTPException(status_code=403, detail="You can only delete entries you logged")
    db.delete(entry)
    db.commit()
    return {"ok": True}
