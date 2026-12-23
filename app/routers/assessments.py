"""Assessment sheets — creation, overview, PDFs, and uploading to Bader."""

import io
from collections import defaultdict
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session, defer, joinedload

from assessment_builders.leadership import generate_leadership_pdf, process_assessment_data
from assessment_builders.moi import generate_moi_pdf
from assessment_builders.moi import process_assessment_data as process_moi_data
from assessment_builders.pdf_utils import decode_pdf_data_url, merge_pdfs
from assessment_builders.radio import generate_radio_pdf, process_radio_data
from assessment_builders.space import generate_space_pdf, process_space_data
from core.db import escape_like, get_db, get_or_create_user
from core.emailer import assessment_email_html, send_email
from core.security import get_user_role, require_staff, require_staff_or_nco
from database.models import AssessmentSheet, Cadet, SessionTask, User
from routers import scrapers

router = APIRouter()


class UploadQualificationsRequest(BaseModel):
    assessment_ids: list[int]


class MarkCompleteRequest(BaseModel):
    completed: bool = True


EDITABLE_TYPES = ("Blue Leadership", "Blue Radio", "Blue Space", "MOI")


# How many assessments are needed per type before upload is unlocked
UPLOAD_THRESHOLDS: dict[str, int] = {
    "Blue Leadership": 2,
    "MOI": 2,
    # everything else defaults to 1
}

# Types gated on COMPLETED assessment count (any result), not passes.
COUNT_COMPLETED_TYPES = {"MOI"}


def required_passes(assessment_type: str) -> int:
    return UPLOAD_THRESHOLDS.get(assessment_type, 1)


def _resolve_cadet(db: Session, data: dict, allow_name_fallback: bool = True) -> Cadet:
    cadet_cin = data.get("cadet_cin")
    if cadet_cin:
        cadet = db.query(Cadet).filter(Cadet.cin == int(cadet_cin)).first()
        if not cadet:
            raise HTTPException(status_code=404, detail=f"Cadet with CIN {cadet_cin} not found.")
        return cadet

    if not allow_name_fallback:
        raise HTTPException(status_code=400, detail="cadet_cin is required.")

    cadet_name = data.get("cadet_name", "").strip()
    if not cadet_name:
        raise HTTPException(status_code=400, detail="cadet_cin or cadet_name is required.")
    cadet = db.query(Cadet).filter(
        (Cadet.first_name + " " + Cadet.last_name).ilike(escape_like(cadet_name), escape="\\")
    ).first()
    if not cadet:
        raise HTTPException(status_code=404, detail=f"Cadet '{cadet_name}' not found.")
    return cadet


def _assessor_name(user: User) -> str:
    profile_name = user.profile.assessor_name if user.profile else None
    return profile_name or f"{user.first_name or ''} {user.last_name or ''}".strip()


def _save_sheet_and_notify(
    db: Session, user: User, cadet: Cadet,
    assessment_type: str, fields: dict, pdf_bytes: bytes,
    lesson_plan_pdf: bytes | None = None, lesson_plan_filename: str | None = None,
) -> AssessmentSheet:
    sheet = AssessmentSheet(
        assessment_type=assessment_type,
        fields=fields,
        pdf_data=pdf_bytes,
        uploaded=False,
        pdf_mime_type="application/pdf",
        created_at=datetime.now(),
        cadet_id=cadet.cin,
        assessor_id=user.id,
        lesson_plan_pdf=lesson_plan_pdf,
        lesson_plan_filename=lesson_plan_filename,
    )
    db.add(sheet)
    db.commit()
    db.refresh(sheet)

    if cadet.email:
        send_email(
            to=cadet.email,
            subject=f"Assessment Completed ({assessment_type})",
            html_body=assessment_email_html(
                cadet_name=f"{cadet.first_name} {cadet.last_name}",
                assessment_type=assessment_type,
                passed=fields.get("passed"),
                date=fields.get("date"),
                assessor_name=fields.get("assessor_name", ""),
            ),
            attachment=pdf_bytes,
            attachment_filename=f"{assessment_type.replace(' ', '_')}_{cadet.last_name}_{cadet.first_name}.pdf",
        )
    return sheet


def _leadership_fields_and_pdf(data: dict) -> tuple[dict, bytes]:
    processed = process_assessment_data(data)
    pdf_bytes = generate_leadership_pdf(processed)
    fields = {
        "scores":             processed["scores"],
        "total_score":        processed["total_score"],
        "passed":             processed["passed"],
        "exercise_no":        processed["exercise_no"],
        "exercise_name":      processed["exercise_name"],
        "assessor_name":      processed["assessor_name"],
        "date":               processed["date"],
        "date_iso":           data.get("date", ""),
        "debriefing_notes":   processed["debriefing_notes"],
        "assessor_signature": processed.get("assessor_signature") or "",
    }
    return fields, pdf_bytes


def _leadership_task(db: Session, data: dict, existing: dict | None = None) -> int | None:
    """The bank task a leadership sheet is for, writing its number and name into
    ``data`` so the PDF prints what the bank says.

    No ``task_id`` key on an edit keeps the one the sheet already has; an
    explicit ``null`` means a free-text exercise that isn't in the bank. A
    retired task can't be picked for a new sheet, but a sheet already on one
    can still be edited."""
    if "task_id" not in data and existing is not None:
        data["task_id"] = existing.get("task_id")
    raw = data.get("task_id")
    if raw in (None, ""):
        return None
    try:
        task_id = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="task_id must be a number") from None
    task = db.get(SessionTask, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="That task isn't in the bank")
    if task.kind != "leadership":
        raise HTTPException(status_code=400, detail=f"“{task.name}” isn't a leadership task")
    if not task.active and (existing or {}).get("task_id") != task_id:
        raise HTTPException(status_code=400, detail=f"“{task.name}” has been retired from the bank")
    data["exercise_no"] = task.number or ""
    data["exercise_name"] = task.name
    return task_id


def _with_task(fields: dict, task_id: int | None) -> dict:
    return {**fields, "task_id": task_id} if task_id is not None else fields


def _radio_fields_and_pdf(data: dict, cadet: Cadet) -> tuple[dict, bytes]:
    processed = process_radio_data(data, cadet)
    pdf_bytes = generate_radio_pdf(processed)
    fields = {
        "criteria":           processed["criteria"],
        "passed":             processed["passed"],
        "cyber_sec_date":     processed["cyber_sec_date"],
        "cyber_sec_date_iso": data.get("cyber_sec_date", ""),
        "comments":           processed["comments"],
        "assessor_name":      processed["assessor_name"],
        "assessor_initials":  processed["assessor_initials"],
        "date":               processed["date"],
        "date_iso":           data.get("date", ""),
        "assessor_signature": processed.get("assessor_signature") or "",
    }
    return fields, pdf_bytes


def _space_fields_and_pdf(data: dict, cadet: Cadet) -> tuple[dict, bytes]:
    processed = process_space_data(data, cadet)
    pdf_bytes = generate_space_pdf(processed)
    fields = {
        "checklist":          processed["checklist"],
        "passed":             processed["passed"],
        "pts_date":           processed["pts_date"],
        "pts_date_iso":       data.get("pts_date", ""),
        "experiments":        processed["experiments"],
        "assessor_name":      processed["assessor_name"],
        "date":               processed["date"],
        "date_iso":           data.get("date", ""),
        "assessor_signature": processed.get("assessor_signature") or "",
        "cadet_signature":    processed.get("cadet_signature") or "",
    }
    return fields, pdf_bytes


def _moi_fields_and_pdf(data: dict) -> tuple[dict, bytes]:
    processed = process_moi_data(data)
    pdf_bytes = generate_moi_pdf(processed)
    fields = {
        "scores":              processed["scores"],
        "total_score":         processed["total_score"],
        "passed":              processed["passed"],
        "cadet_surname":       processed["cadet_surname"],
        "cadet_forename":      processed["cadet_forename"],
        "sqn_df":              processed["sqn_df"],
        "wing_ccf":            processed["wing_ccf"],
        "bader_reference":     processed["bader_reference"],
        "place_of_assessment": processed["place_of_assessment"],
        "section_comments":    processed["section_comments"],
        "strengths":           processed["strengths"],
        "improvements":        processed["improvements"],
        "general_comments":    processed["general_comments"],
        "assessor_name":       processed["assessor_name"],
        "assessor_role":       processed["assessor_role"],
        "date":                processed["date"],
        "date_iso":            data.get("date", ""),
        "assessor_signature":  processed.get("assessor_signature") or "",
        "cadet_signature":     processed.get("cadet_signature") or "",
    }
    return fields, pdf_bytes


def _validate_radio(data: dict, *, require_signature: bool) -> None:
    if not data.get("cyber_sec_date", "").strip():
        raise HTTPException(status_code=400, detail="Cyber Security video date is required.")
    if require_signature and not data.get("assessor_signature", ""):
        raise HTTPException(status_code=400, detail="Assessor signature is required.")
    if len(data.get("comments", "")) > 140:
        raise HTTPException(status_code=400, detail="Comments must be 140 characters or fewer.")


SPACE_EXPERIMENTS_MAX = 500


def _validate_space(data: dict, *, require_signatures: bool) -> None:
    if data.get("checklist", {}).get("pts") and not data.get("pts_date", "").strip():
        raise HTTPException(status_code=400, detail="Blue Space PTS date is required when the PTS is ticked.")
    if len(data.get("experiments", "")) > SPACE_EXPERIMENTS_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"Practical experiments must be {SPACE_EXPERIMENTS_MAX} characters or fewer.",
        )
    if require_signatures:
        if not data.get("assessor_signature"):
            raise HTTPException(status_code=400, detail="Instructor signature is required.")
        if not data.get("cadet_signature"):
            raise HTTPException(status_code=400, detail="Cadet signature is required.")


def _validate_moi(data: dict) -> None:
    for field in ("strengths_summary", "improvements_summary", "general_comments"):
        if len(data.get(field, "")) > 1150:
            raise HTTPException(status_code=400, detail=f"{field} must be 1150 characters or fewer.")
    section_comment_limits = {"identifying": 670, "delivery": 500}
    for key, val in data.get("section_comments", {}).items():
        limit = section_comment_limits.get(key, 900)
        if len(val) > limit:
            raise HTTPException(status_code=400, detail=f"Section comment '{key}' must be {limit} characters or fewer.")


def _is_assessor_or_staff(sheet: AssessmentSheet, user, idinfo: dict) -> bool:
    return sheet.assessor_id == user.id or get_user_role(idinfo.get("email", "")) == "staff"


def _hides_moi(idinfo: dict) -> bool:
    """MOI sheets are staff-only: NCOs and SNCOs can't create them, or see them."""
    return get_user_role(idinfo.get("email", "")) != "staff"


def _sheet_or_404(db: Session, assessment_id: int, idinfo: dict) -> AssessmentSheet:
    # A hidden MOI sheet is a 404 like a missing one, so its id says nothing.
    sheet = db.query(AssessmentSheet).filter(AssessmentSheet.id == assessment_id).first()
    if not sheet or (sheet.assessment_type == "MOI" and _hides_moi(idinfo)):
        raise HTTPException(status_code=404, detail="Assessment not found.")
    return sheet


def _can_edit(sheet: AssessmentSheet, user, idinfo: dict) -> bool:
    return (
        sheet.assessment_type in EDITABLE_TYPES
        and not sheet.uploaded
        and _is_assessor_or_staff(sheet, user, idinfo)
    )


# ── Creating assessments ────────────────────────────────────────────────────

@router.post("/assessments/leadership/add-assessment")
def generate_leadership_assessment(
    data: dict,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_nco),
):
    user = get_or_create_user(db, idinfo)
    cadet = _resolve_cadet(db, data)
    assessor_name = _assessor_name(user)
    if assessor_name:
        data["assessor_name"] = assessor_name
    task_id = _leadership_task(db, data)
    fields, pdf_bytes = _leadership_fields_and_pdf(data)
    sheet = _save_sheet_and_notify(db, user, cadet, "Blue Leadership", _with_task(fields, task_id), pdf_bytes)
    return {"status": "success", "assessment_id": sheet.id}


@router.post("/assessments/radio/add-assessment")
def generate_radio_assessment(
    data: dict,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_nco),
):
    user = get_or_create_user(db, idinfo)
    cadet = _resolve_cadet(db, data)
    assessor_name = _assessor_name(user)
    if assessor_name:
        data["assessor_name"] = assessor_name
    data["assessor_initials"] = (
        (user.first_name or "")[:1].upper() + (user.last_name or "")[:1].upper()
    )
    _validate_radio(data, require_signature=True)
    criteria = data.get("criteria", {})
    data["passed"] = all(criteria.get(c) for c in criteria)
    fields, pdf_bytes = _radio_fields_and_pdf(data, cadet)
    sheet = _save_sheet_and_notify(db, user, cadet, "Blue Radio", fields, pdf_bytes)
    return {"status": "success", "assessment_id": sheet.id}


@router.post("/assessments/space/add-assessment")
def generate_space_assessment(
    data: dict,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_nco),
):
    user = get_or_create_user(db, idinfo)
    cadet = _resolve_cadet(db, data, allow_name_fallback=False)
    assessor_name = _assessor_name(user)
    if assessor_name:
        data["assessor_name"] = assessor_name
    _validate_space(data, require_signatures=True)
    fields, pdf_bytes = _space_fields_and_pdf(data, cadet)
    sheet = _save_sheet_and_notify(db, user, cadet, "Blue Space", fields, pdf_bytes)
    return {"status": "success", "assessment_id": sheet.id}


@router.post("/assessments/moi/add-assessment")
def generate_moi_assessment(
    data: dict,
    db: Session = Depends(get_db),
    # The site only shows the MOI sheet to staff, so the API matches it.
    idinfo: dict = Depends(require_staff),
):
    user = get_or_create_user(db, idinfo)
    cadet = _resolve_cadet(db, data, allow_name_fallback=False)
    _validate_moi(data)
    assessor_name = _assessor_name(user)
    if assessor_name:
        data["assessor_name"] = assessor_name
    fields, pdf_bytes = _moi_fields_and_pdf(data)
    lesson_plan_pdf = decode_pdf_data_url(data.get("lesson_plan_pdf"))
    lesson_plan_filename = data.get("lesson_plan_filename") if lesson_plan_pdf else None
    sheet = _save_sheet_and_notify(
        db, user, cadet, "MOI", fields, pdf_bytes,
        lesson_plan_pdf=lesson_plan_pdf, lesson_plan_filename=lesson_plan_filename,
    )
    return {"status": "success", "assessment_id": sheet.id}


# ── Overview and per-sheet endpoints ───────────────────────────────────────────

@router.get("/assessments/overview")
def assessments_overview(
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_nco),
):
    viewer = get_or_create_user(db, idinfo)
    query = db.query(AssessmentSheet)
    if _hides_moi(idinfo):
        query = query.filter(AssessmentSheet.assessment_type != "MOI")
    sheets = (
        query
        .join(Cadet, AssessmentSheet.cadet_id == Cadet.cin)
        .options(
            joinedload(AssessmentSheet.cadet),
            # The overview only reads `fields`/flags — leave the PDF blobs in the DB.
            defer(AssessmentSheet.pdf_data),
            defer(AssessmentSheet.lesson_plan_pdf),
        )
        .order_by(Cadet.last_name, Cadet.first_name, AssessmentSheet.created_at)
        .all()
    )

    cadet_map: dict[int, dict] = {}
    for sheet in sheets:
        cadet = sheet.cadet
        if cadet.cin not in cadet_map:
            cadet_map[cadet.cin] = {
                "cin":        cadet.cin,
                "first_name": cadet.first_name,
                "last_name":  cadet.last_name,
                "rank":       cadet.rank,
                "flight":     cadet.flight,
                "type_map":   defaultdict(list),
            }
        cadet_map[cadet.cin]["type_map"][sheet.assessment_type].append(sheet)

    result = []
    for data in cadet_map.values():
        groups = []
        for atype, type_sheets in data["type_map"].items():
            assessments = [
                {
                    "id":              s.id,
                    "assessment_type": s.assessment_type,
                    "created_at":      s.created_at.isoformat() if s.created_at else None,
                    "passed":          s.fields.get("passed")        if s.fields else None,
                    "total_score":     s.fields.get("total_score")   if s.fields else None,
                    "exercise_name":   s.fields.get("exercise_name") if s.fields else None,
                    "assessor_name":   s.fields.get("assessor_name") if s.fields else None,
                    # Only the assessor (or staff) may edit — see edit_assessment.
                    "is_mine":         s.assessor_id == viewer.id,
                }
                for s in type_sheets
            ]

            passed_count = sum(1 for a in assessments if a["passed"] is True)
            required = required_passes(atype)
            # MOI unlocks on completed count (any result); others on passes.
            count_for_upload = len(assessments) if atype in COUNT_COMPLETED_TYPES else passed_count

            uploaded_at = next((s.uploaded_at for s in type_sheets if s.uploaded_at), None)
            groups.append({
                "assessment_type":    atype,
                "assessments":        assessments,
                "passed_count":       passed_count,
                "required_to_upload": required,
                "can_upload":         count_for_upload >= required,
                "uploaded":           any(s.uploaded for s in type_sheets),
                "uploaded_at":        uploaded_at.isoformat() if uploaded_at else None,
            })

        result.append({
            "cin":        data["cin"],
            "first_name": data["first_name"],
            "last_name":  data["last_name"],
            "rank":       data["rank"],
            "flight":     data["flight"],
            "groups":     groups,
        })

    return result


@router.get("/assessments/{assessment_id}/detail")
def get_assessment_detail(
    assessment_id: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_nco),
):
    sheet = _sheet_or_404(db, assessment_id, idinfo)

    fields = dict(sheet.fields or {})
    fields.pop("assessor_signature", None)
    fields.pop("cadet_signature", None)

    cadet = sheet.cadet
    user = get_or_create_user(db, idinfo)
    return {
        "id":              sheet.id,
        "assessment_type": sheet.assessment_type,
        "uploaded":        sheet.uploaded,
        "is_mine":         sheet.assessor_id == user.id,
        "editable":        _can_edit(sheet, user, idinfo),
        "cadet": {
            "cin":        cadet.cin,
            "first_name": cadet.first_name,
            "last_name":  cadet.last_name,
            "rank":       cadet.rank,
        },
        "fields": fields,
        "has_lesson_plan":      sheet.lesson_plan_pdf is not None,
        "lesson_plan_filename": sheet.lesson_plan_filename,
    }


@router.put("/assessments/{assessment_id}")
def edit_assessment(
    assessment_id: int,
    data: dict,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_nco),
):
    sheet = _sheet_or_404(db, assessment_id, idinfo)

    if sheet.uploaded:
        raise HTTPException(
            status_code=409,
            detail="This assessment is marked complete, so it can't be edited. Reopen it first.",
        )

    # The sheet carries the original assessor's name and signature, so an edit
    # is made in their name: only they (or staff) may change the marks.
    user = get_or_create_user(db, idinfo)
    if not _is_assessor_or_staff(sheet, user, idinfo):
        raise HTTPException(status_code=403, detail="Only the assessor who created this sheet can edit it")

    atype = sheet.assessment_type
    if atype not in EDITABLE_TYPES:
        raise HTTPException(status_code=400, detail=f"Editing is not supported for '{atype}' assessments.")

    existing = dict(sheet.fields or {})
    cadet = sheet.cadet

    data["assessor_name"] = existing.get("assessor_name", "")
    if not data.get("assessor_signature"):
        data["assessor_signature"] = existing.get("assessor_signature", "")

    if atype == "Blue Leadership":
        task_id = _leadership_task(db, data, existing)
        fields, pdf_bytes = _leadership_fields_and_pdf(data)
        fields = _with_task(fields, task_id)
    elif atype == "Blue Radio":
        data["assessor_initials"] = existing.get("assessor_initials", "")
        _validate_radio(data, require_signature=False)
        criteria = data.get("criteria", {})
        data["passed"] = all(criteria.get(c) for c in criteria) if criteria else False
        fields, pdf_bytes = _radio_fields_and_pdf(data, cadet)
    elif atype == "Blue Space":
        if not data.get("cadet_signature"):
            data["cadet_signature"] = existing.get("cadet_signature", "")
        _validate_space(data, require_signatures=False)
        fields, pdf_bytes = _space_fields_and_pdf(data, cadet)
    else:
        if not data.get("cadet_signature"):
            data["cadet_signature"] = existing.get("cadet_signature", "")
        _validate_moi(data)
        fields, pdf_bytes = _moi_fields_and_pdf(data)

        # Lesson plan: replace only if a new file was sent; explicit removal
        # via `remove_lesson_plan`; otherwise leave the stored one untouched.
        new_lesson_plan = decode_pdf_data_url(data.get("lesson_plan_pdf"))
        if new_lesson_plan:
            sheet.lesson_plan_pdf = new_lesson_plan
            sheet.lesson_plan_filename = data.get("lesson_plan_filename")
        elif data.get("remove_lesson_plan"):
            sheet.lesson_plan_pdf = None
            sheet.lesson_plan_filename = None

    sheet.fields = fields
    sheet.pdf_data = pdf_bytes
    sheet.pdf_mime_type = "application/pdf"
    db.commit()
    db.refresh(sheet)

    return {
        "status":        "success",
        "assessment_id": sheet.id,
        "passed":        fields.get("passed"),
        "total_score":   fields.get("total_score"),
    }


@router.post("/assessments/{cin}/{assessment_type}/mark-complete")
def mark_assessment_complete(
    cin: int,
    assessment_type: str,
    body: MarkCompleteRequest,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    if not db.query(Cadet.cin).filter(Cadet.cin == cin).first():
        raise HTTPException(status_code=404, detail=f"Cadet {cin} not found.")

    sheets = (
        db.query(AssessmentSheet)
        .filter(AssessmentSheet.cadet_id == cin, AssessmentSheet.assessment_type == assessment_type)
        .options(defer(AssessmentSheet.pdf_data), defer(AssessmentSheet.lesson_plan_pdf))
        .all()
    )
    if not sheets:
        raise HTTPException(status_code=404, detail=f"No {assessment_type} assessments found for cadet {cin}.")

    now = datetime.now()
    for sheet in sheets:
        sheet.uploaded = body.completed
        sheet.uploaded_at = now if body.completed else None
    db.commit()

    verb = "marked complete" if body.completed else "reopened"
    return {"status": "success", "message": f"{assessment_type.title()} qualification {verb} for cadet {cin}."}


@router.get("/assessments/{assessment_id}/pdf")
def get_assessment_pdf(
    assessment_id: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_nco),
):
    sheet = _sheet_or_404(db, assessment_id, idinfo)
    if not sheet.pdf_data:
        raise HTTPException(status_code=404, detail="No PDF stored for this assessment.")

    # An MOI's uploaded lesson plan goes after its sheet, as in the combined record.
    pdf = merge_pdfs([sheet.pdf_data, sheet.lesson_plan_pdf]) if sheet.lesson_plan_pdf else sheet.pdf_data
    return StreamingResponse(
        io.BytesIO(pdf),
        media_type=sheet.pdf_mime_type or "application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="assessment_{assessment_id}.pdf"',
            "Cache-Control": "no-cache",
        },
    )


@router.get("/assessments/group/{cin}/{assessment_type}/combined-pdf")
def get_combined_group_pdf(
    cin: int,
    assessment_type: str,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_nco),
):
    """The full record for one cadet+type as a single PDF.

    Each assessment in the group contributes its rendered sheet followed by
    its lesson plan (if any), oldest first — so re-assessing the same lesson
    keeps building one cumulative document instead of overwriting it.
    """
    if assessment_type == "MOI" and _hides_moi(idinfo):
        raise HTTPException(status_code=404, detail="No assessments found for this cadet/type.")
    sheets = (
        db.query(AssessmentSheet)
        .filter(AssessmentSheet.cadet_id == cin, AssessmentSheet.assessment_type == assessment_type)
        .order_by(AssessmentSheet.created_at)
        .all()
    )
    if not sheets:
        raise HTTPException(status_code=404, detail="No assessments found for this cadet/type.")

    blobs: list[bytes | None] = []
    for s in sheets:
        blobs.append(s.pdf_data)
        blobs.append(s.lesson_plan_pdf)

    merged = merge_pdfs(blobs)
    return StreamingResponse(
        io.BytesIO(merged),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{assessment_type.replace(" ", "_")}_{cin}_combined.pdf"',
            "Cache-Control": "no-cache",
        },
    )


@router.delete("/assessments/{assessment_id}")
def delete_assessment(
    assessment_id: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    sheet = db.query(AssessmentSheet).filter(AssessmentSheet.id == assessment_id).first()
    if not sheet:
        raise HTTPException(status_code=404, detail="Assessment not found.")

    db.delete(sheet)
    db.commit()
    return {"status": "success", "message": f"Assessment {assessment_id} deleted."}


# ── Upload to Bader ─────────────────────────────────────────────────────────

@router.post("/assessments/upload-to-bader")
def upload_qualifications_to_bader(
    data: UploadQualificationsRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    user = get_or_create_user(db, idinfo)

    if not user.bader_credentials:
        raise HTTPException(
            status_code=400,
            detail="You haven't saved your Bader login. Add it in Settings first.",
        )

    if not data.assessment_ids:
        raise HTTPException(status_code=400, detail="No assessment IDs provided.")

    sheets = (
        db.query(AssessmentSheet)
        .filter(AssessmentSheet.id.in_(data.assessment_ids))
        .all()
    )
    missing = set(data.assessment_ids) - {s.id for s in sheets}
    if missing:
        raise HTTPException(status_code=404, detail=f"Assessment ID(s) not found: {sorted(missing)}")

    # create_upload_job checks RAM and raises 503 if too low
    job_id, _ = scrapers.create_upload_job(idinfo.get("email"))
    background_tasks.add_task(
        scrapers.run_upload_job, job_id, user.id, idinfo.get("email", ""), data.assessment_ids
    )

    return {"status": "started", "job_id": job_id, "assessment_ids": data.assessment_ids}
