"""Inspection marking sheet — scraped absences for a parade date, sheet
submission with AWOL detection (marked absent but no absence log), and
per-cadet inspection history with score/attendance trends plus an optional
AI analysis of recurring uniform faults."""

import io
import json
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_
from sqlalchemy.orm import Session

from core.comment_text import group_spellings, normalise
from core.db import get_db
from core.llm import PLAIN_ENGLISH, generate
from core.security import require_staff, require_staff_or_snco
from database.models import Cadet, CadetAbsence, InspectionCommentAlias, InspectionSheet

router = APIRouter()

def _parse_date(s: str) -> datetime:
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Bad date, expected YYYY-MM-DD")


def _absent_cins_on(db: Session, date: datetime) -> set[int]:
    rows = (
        db.query(CadetAbsence.cadet_id)
        .filter(and_(CadetAbsence.date_from <= date, CadetAbsence.date_to >= date))
        .all()
    )
    return {r[0] for r in rows}


@router.get("/absences")
def absences_on_date(
    date: str | None = None,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_snco),
):
    """Absences covering the given date (defaults to today). One entry per
    absent cadet — the inspection page crosses these out."""
    d = _parse_date(date) if date else datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    rows = (
        db.query(CadetAbsence)
        .filter(and_(CadetAbsence.date_from <= d, CadetAbsence.date_to >= d))
        .all()
    )
    return [
        {
            "cin":       a.cadet_id,
            "date_from": a.date_from.date().isoformat(),
            "date_to":   a.date_to.date().isoformat(),
            "reason":    a.reason,
        }
        for a in rows
    ]


class InspectionMark(BaseModel):
    cin: int
    score: float | None = None
    absent: bool = False
    comments: list[dict] = []


class InspectionSubmit(BaseModel):
    date: str
    marks: list[InspectionMark]
    # Uniform the sheet was marked against — one per parade date, since the whole
    # night is inspected in the same order of dress. Defaults to Blues for
    # callers that predate the MTP option.
    uniform: str = "blues"


# Penalty applied to a flight's total for every AWOL cadet (marked absent with
# no matching absence log scraped from SMS).
AWOL_PENALTY = 5


def _flight_scores(marks: list[dict], awol: set[int],
                   flight_by_cin: dict[int, str | None]) -> dict[str, dict]:
    """Per-flight totals: present cadets' scores summed, minus AWOL_PENALTY for
    each AWOL cadet. Absent-with-log cadets contribute nothing. ``marks`` are
    plain dicts (``model_dump()`` output or stored marks)."""
    scores: dict[str, dict] = {}
    for m in marks:
        cin = m["cin"]
        flight = flight_by_cin.get(cin) or "Unassigned"
        fs = scores.setdefault(
            flight, {"total": 0.0, "present_count": 0, "awol_count": 0}
        )
        if cin in awol:
            fs["total"] -= AWOL_PENALTY
            fs["awol_count"] += 1
        elif not m.get("absent"):
            if m.get("score") is not None:
                fs["total"] += m["score"]
            fs["present_count"] += 1
    for fs in scores.values():
        fs["total"] = round(fs["total"], 2)
    return scores


@router.post("/inspections")
def submit_inspection(
    body: InspectionSubmit,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_snco),
):
    """Persist a submitted sheet and score each flight.

    Submissions are merged by date: if a sheet already exists for the parade date
    (e.g. another staff member inspected a different flight), the incoming marks
    are appended to it. When two submitters overlap on the same cadet the incoming
    (latest) submission wins.

    Once a flight has been inspected (any cadet recorded), its whole roster is
    resolved: cadets not inspected and with no scraped absence for the date are
    marked **AWOL** (−5 to the flight), while those with a scraped absence are
    marked absent/excused (no penalty). These are materialised onto the sheet so
    every reader (history, per-date view, PDF) sees the full flight."""
    d = _parse_date(body.date)
    absent_with_log = _absent_cins_on(db, d)

    existing = (
        db.query(InspectionSheet)
        .filter(InspectionSheet.date == d)
        .order_by(InspectionSheet.id)
        .first()
    )

    # Real (staff-recorded) marks keyed by cin — incoming wins. Previously
    # materialised roster marks (``auto``) are dropped and regenerated below.
    real: dict[int, dict] = {}
    if existing:
        for m in (existing.data or {}).get("marks", []):
            if m.get("cin") is not None and not m.get("auto"):
                real[m["cin"]] = dict(m)
    for m in body.marks:
        real[m.cin] = m.model_dump()

    # Flights in scope = those with at least one recorded cadet.
    flight_by_cin = dict(
        db.query(Cadet.cin, Cadet.flight)
        .filter(Cadet.cin.in_(list(real.keys())))
        .all()
    )
    in_scope = {f for f in flight_by_cin.values() if f}
    roster = (
        db.query(Cadet)
        # Banned only bars a cadet from events; they still parade and are
        # inspected, so they're on their flight's roster like anyone else.
        .filter(Cadet.flight.in_(in_scope))
        .all()
        if in_scope else []
    )
    for c in roster:
        flight_by_cin.setdefault(c.cin, c.flight)
    # A mark keeps the flight the cadet was in when it was first recorded, so a
    # cadet who has since moved flight or left still counts for that flight.
    for cin, m in real.items():
        if m.get("flight"):
            flight_by_cin[cin] = m["flight"]

    # AWOL = absent with no scraped absence log for the date.
    awol: set[int] = set()
    for cin, m in real.items():
        m.pop("auto", None)
        m["awol"] = bool(m.get("absent")) and cin not in absent_with_log
        if m["awol"]:
            awol.add(cin)

    # Materialise roster cadets nobody recorded: excused (has a log) or AWOL.
    auto_marks: list[dict] = []
    for c in roster:
        if c.cin in real:
            continue
        is_awol = c.cin not in absent_with_log
        if is_awol:
            awol.add(c.cin)
        auto_marks.append({
            "cin": c.cin, "score": None, "absent": True,
            "comments": [], "awol": is_awol, "auto": True,
        })

    marks = list(real.values()) + auto_marks
    for m in marks:
        m["flight"] = flight_by_cin.get(m["cin"])
    flight_scores = _flight_scores(marks, awol, flight_by_cin)
    data = {"marks": marks, "flight_scores": flight_scores, "uniform": body.uniform}

    email = idinfo.get("email")
    if existing:
        # Preserve the roster of contributing inspectors, most-recent last.
        submitters = [s.strip() for s in (existing.submitted_by or "").split(",") if s.strip()]
        if email and email in submitters:
            submitters.remove(email)
        if email:
            submitters.append(email)
        existing.submitted_by = ", ".join(submitters) or None
        existing.submitted_at = datetime.now()
        existing.data = data  # reassign so SQLAlchemy detects the JSON change
        sheet = existing
    else:
        sheet = InspectionSheet(
            date=d,
            submitted_by=email,
            submitted_at=datetime.now(),
            data=data,
        )
        db.add(sheet)
    db.commit()

    # Report AWOLs in the flights this submission touched, so the toast reflects
    # this staff member's own flight(s) rather than the whole sheet.
    incoming_flights = {flight_by_cin.get(m.cin) for m in body.marks}
    incoming_awol = sorted(
        cin for cin in awol if flight_by_cin.get(cin) in incoming_flights
    )
    return {"id": sheet.id, "awol": incoming_awol, "flight_scores": flight_scores}


def _comment_counts(db: Session, uniform: str) -> dict[tuple[str, str], dict[str, int]]:
    """How often each text was used, per region and type, on that uniform's
    sheets, with the tidy-up merges applied (``InspectionCommentAlias``).
    Sheets from before MTP count as Blues."""
    aliases = {
        (a.region, a.type, a.alias): a.into
        for a in db.query(InspectionCommentAlias).filter(InspectionCommentAlias.uniform == uniform)
    }
    counts: dict[tuple[str, str], dict[str, int]] = {}
    for (data,) in db.query(InspectionSheet.data).all():
        data = data or {}
        if data.get("uniform", "blues") != uniform:
            continue
        for m in data.get("marks", []):
            for c in m.get("comments") or []:
                text = (c.get("text") or "").strip()
                if not text or not c.get("region"):
                    continue
                # A tidy-up's merge changes what the list offers, not the sheet.
                text = aliases.get((c["region"], c.get("type"), normalise(text)), text)
                spellings = counts.setdefault((c["region"], c.get("type")), {})
                spellings[text] = spellings.get(text, 0) + 1
    return counts


@router.get("/inspections/comments")
def comment_suggestions(
    # Only that order of dress's comments: an MTP night shouldn't offer Blues
    # faults like "Jumper fluffy". Sheets from before MTP count as Blues.
    uniform: Literal["blues", "mtp"] = "blues",
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff_or_snco),
):
    """Every comment ever left on a submitted sheet, for the marking sheet's
    quick-pick list: one entry per region, type and comment, the most used
    spelling shown, most used first. Spellings that differ only in case,
    punctuation, word order or a typo are one entry (``core.comment_text``).

    Read from the sheets rather than kept in a table of its own, so every
    comment already given is in it and each new one joins when its sheet is
    submitted. No cadet is named, so SNCOs marking the sheet can have it."""
    # ponytail: scans every sheet per call; a few sheets a week, fine for years.
    out = [
        {"region": region, "type": kind, "text": g["text"], "count": g["count"]}
        for (region, kind), spellings in _comment_counts(db, uniform).items()
        for g in group_spellings(spellings)
    ]
    out.sort(key=lambda s: (-s["count"], s["text"].casefold()))
    return out


# ── Tidying the comment list ──────────────────────────────────────────────────

TIDY_SYSTEM_PROMPT = (
    "You tidy the list of comments an air cadet uniform inspector picks from. "
    "You group comments that record the same thing in different words. You "
    "never group comments that mean different things, and you answer with JSON only."
)

TIDY_PROMPT_TEMPLATE = """These are comments inspectors have left on cadets' uniforms, \
each with an id, the part of the uniform and whether it is a fault or a positive.

{items}

Group comments that say the same thing in different words, such as \
"Beret not shaped" and "Beret badly shaped", or "Shoes not polished" and \
"Shoes unpolished". Only group comments with the same part and the same type. \
Leave a comment out if nothing else means the same; most will be left out. \
Comments that differ in substance ("Shoes dull" and "Shoes dirty", \
"Tie missing" and "Tie loose") are NOT the same.

For each group pick the clearest wording already in the group as "into".

Answer with JSON only, in this shape:
{{"groups": [{{"ids": [3, 7], "into": 3}}]}}
If nothing should be grouped, answer {{"groups": []}}."""


class TidyRequest(BaseModel):
    uniform: Literal["blues", "mtp"] = "blues"
    # The rules run every time and are instant; the AI is asked only when the
    # staff member wants more, since it takes ~15s and spends quota.
    ai: bool = False


def _parse_ai_groups(reply: str) -> list[dict]:
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON in the reply")
    groups = json.loads(reply[start:end + 1]).get("groups")
    if not isinstance(groups, list):
        raise ValueError("no groups in the reply")
    return groups


@router.post("/inspections/comments/tidy")
def suggest_comment_merges(  # sync on purpose — the slow AI call runs in the threadpool
    body: TidyRequest,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Suggested merges for the quick-pick list, for a staff member to review.
    Nothing is changed here; ``/inspections/comments/merge`` applies them.

    Each suggestion is ``{region, type, into, merge, count, source}``: replace
    every text in ``merge`` with ``into``. ``source`` is ``"rules"`` for the
    spellings the list already shows as one entry (merging them makes the saved
    sheets and the cadet histories agree too) and ``"ai"`` for different words
    meaning the same thing. If the AI fails the rules' suggestions still come
    back, with ``ai_error`` saying why, so the button never comes back empty
    because a provider is down."""
    counts = _comment_counts(db, body.uniform)
    groups = {key: group_spellings(spellings) for key, spellings in counts.items()}

    def suggestion(region, kind, members, source):
        spellings = [t for g in members for t in g["spellings"]]
        into = members[0]["text"]
        return {"region": region, "type": kind, "into": into,
                "merge": [t for t in spellings if t != into],
                "count": sum(g["count"] for g in members), "source": source}

    model, ai_error = None, None
    ai_merged: list[tuple[tuple[str, str], list[dict]]] = []
    if body.ai:
        # One line per comment the list shows; ids so the reply can't misquote one.
        items = [(key, g) for key, gs in sorted(groups.items(), key=lambda kv: (kv[0][0], str(kv[0][1])))
                 for g in gs]
        if len(items) > 1:
            listing = "\n".join(f"{i}. [{key[0]} · {key[1]}] {g['text']}" for i, (key, g) in enumerate(items))
            try:
                reply, model = generate(TIDY_PROMPT_TEMPLATE.format(items=listing), TIDY_SYSTEM_PROMPT,
                                        temperature=0.1, max_tokens=8000, groq_max_tokens=3000)
                used: set[int] = set()
                for raw in _parse_ai_groups(reply):
                    ids = raw.get("ids") if isinstance(raw, dict) else None
                    if not isinstance(ids, list):
                        continue
                    # Only real, unused ids, one region and type: a reply that
                    # strays is ignored rather than trusted.
                    ids = list(dict.fromkeys(i for i in ids if isinstance(i, int) and 0 <= i < len(items)))
                    if len(ids) < 2 or used & set(ids) or len({items[i][0] for i in ids}) != 1:
                        continue
                    used |= set(ids)
                    into = raw.get("into") if raw.get("into") in ids else None
                    # The chosen wording leads; otherwise the most used does.
                    members = sorted((items[i][1] for i in ids), key=lambda g: (-g["count"], g["text"].casefold()))
                    if into is not None:
                        members.remove(items[into][1])
                        members.insert(0, items[into][1])
                    ai_merged.append((items[ids[0]][0], members))
            except RuntimeError as e:
                ai_error, model = str(e), None
            except (ValueError, AttributeError) as e:
                ai_error = f"The AI's answer couldn't be read ({e}); showing the typo fixes only."

    in_ai = {id(g) for _, members in ai_merged for g in members}
    out = [suggestion(key[0], key[1], members, "ai") for key, members in ai_merged]
    out += [suggestion(key[0], key[1], [g], "rules")
            for key, gs in groups.items() for g in gs
            if len(g["spellings"]) > 1 and id(g) not in in_ai]
    out.sort(key=lambda s: (s["source"] != "ai", -s["count"], s["region"], s["into"].casefold()))
    return {"suggestions": out, "model": model, "ai_error": ai_error}


class CommentMerge(BaseModel):
    region: str = Field(min_length=1)
    type: Literal["fault", "positive"]
    into: str
    merge: list[str] = Field(min_length=1)

    @field_validator("into")
    @classmethod
    def _into_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Give the wording to keep")
        return v.strip()


class MergeRequest(BaseModel):
    uniform: Literal["blues", "mtp"] = "blues"
    merges: list[CommentMerge] = Field(min_length=1, max_length=500)


@router.post("/inspections/comments/merge")
def merge_comments(
    body: MergeRequest,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Merge comments in the quick-pick list for that uniform: every comment of
    the region and type whose text is one in ``merge`` (case, punctuation and
    spacing ignored) is offered as ``into`` from now on.

    Saved sheets are never rewritten: a completed inspection keeps the words
    that were typed on the night, and the merge is kept as a rule that applies
    to the list (``InspectionCommentAlias``) and to sheets submitted later.
    Returns how many merge rules were saved; zero is not an error (another
    phone may have merged first)."""
    target: dict[tuple[str, str, str], str] = {}
    for m in body.merges:
        for text in [m.into, *m.merge]:
            key = (m.region, m.type, normalise(text))
            if not key[2]:
                continue
            if target.get(key, m.into) != m.into:
                raise HTTPException(400, f'"{text.strip()}" is in two merges with different wordings')
            target[key] = m.into

    existing = {
        (a.region, a.type, a.alias): a
        for a in db.query(InspectionCommentAlias).filter(InspectionCommentAlias.uniform == body.uniform)
    }
    saved = 0
    for (region, kind, alias), into in target.items():
        row = existing.get((region, kind, alias))
        if normalise(into) == alias:
            # The wording being kept is not an alias of anything any more.
            if row:
                db.delete(row)
            continue
        if row is None:
            db.add(InspectionCommentAlias(uniform=body.uniform, region=region, type=kind, alias=alias, into=into))
            saved += 1
        elif row.into != into:
            row.into = into
            saved += 1
    # An earlier merge into a wording that has itself just been merged follows
    # it, so the rules never chain.
    for (region, kind, alias), row in existing.items():
        into = target.get((region, kind, normalise(row.into)))
        if into is not None and row.into != into and (region, kind, alias) not in target:
            row.into = into
    db.commit()
    return {"saved": saved, "changed": 0, "sheets": 0}


# ── History & trends ──────────────────────────────────────────────────────────

def _ordinal(n: int) -> str:
    """Rank label with an ordinal suffix, mirroring the squadron spreadsheet's
    formula exactly: 11–19 always take "th", otherwise the last digit decides
    (1→st, 2→nd, 3→rd, else th)."""
    if 10 < n < 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _competition_ranks(values: list[float]) -> list[int]:
    """Rank ``values`` highest-first with standard competition ranking — ties
    share the lowest rank and the next distinct value skips accordingly
    (e.g. 1, 1, 3). Returns a rank per input position."""
    order = sorted(range(len(values)), key=lambda i: values[i], reverse=True)
    ranks = [0] * len(values)
    prev_val: float | None = None
    prev_rank = 0
    for pos, i in enumerate(order, start=1):
        v = values[i]
        if prev_val is not None and v == prev_val:
            ranks[i] = prev_rank
        else:
            ranks[i] = pos
            prev_rank = pos
            prev_val = v
    return ranks


def _split_comments(comments: list[dict]) -> tuple[list[dict], list[dict]]:
    faults, positives = [], []
    for x in comments or []:
        entry = {"region": x.get("region"), "text": x.get("text")}
        (faults if x.get("type") == "fault" else positives).append(entry)
    return faults, positives


def _timeline_entry(date: str, uniform: str, mark: dict) -> dict:
    """One night of a cadet's history: what they scored and every note left on
    them, faults and positives split out."""
    faults, positives = _split_comments(mark.get("comments") or [])
    return {
        "date":      date,
        "uniform":   uniform,
        "score":     mark.get("score"),
        "absent":    bool(mark.get("absent")),
        "awol":      bool(mark.get("awol")),
        "faults":    faults,
        "positives": positives,
    }


def summarise_timeline(timeline: list[dict]) -> dict:
    """Averages over one cadet's timeline.

    The attendance denominator is the nights this cadet's flight was inspected —
    i.e. the sheets they appear on — not every parade night. Overall is the
    attendance fraction x the score average, the squadron's own metric."""
    present = [e for e in timeline if not e["absent"]]
    scored = [e["score"] for e in present if e["score"] is not None]
    attendance = (len(present) / len(timeline)) if timeline else 0.0
    score_avg = (sum(scored) / len(scored)) if scored else 0.0
    return {
        "present_count":  len(present),
        "attendance_avg": round(attendance * 100, 2),
        "score_avg":      round(score_avg, 2),
        "overall":        round(attendance * score_avg, 2),
    }


def cadet_timeline(db: Session, cin: int) -> list[dict]:
    """One cadet's inspection history, oldest first — every sheet they were
    recorded on. Kept separate from the history table above so the cadet portal
    can serve a cadet their own history without reading anyone else's."""
    sheets = db.query(InspectionSheet).order_by(InspectionSheet.date).all()
    out = []
    for s in sheets:
        data = s.data or {}
        mark = next(
            (m for m in data.get("marks", []) if m.get("cin") == cin), None
        )
        if mark is None:
            continue  # cadet wasn't recorded on this sheet
        out.append(
            _timeline_entry(s.date.date().isoformat(), data.get("uniform", "blues"), mark)
        )
    return out


# History, saved sheets, analysis and the audit are staff only: on the site they
# live under /cadets/inspections, which SNCOs can't open. SNCOs only run the
# sheet itself (/absences, /cadets and the POST above).
@router.get("/inspections/history")
def inspection_history(
    # A window in days, so the leaderboard can rank "the last year" instead of
    # carrying every sheet ever (the sheets, and this payload, grow weekly).
    # Omitted means all of them.
    days: int | None = Query(None, ge=1, le=3660),
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Per-cadet inspection history across every submitted sheet, with score and
    attendance averages plus squadron rankings.

    Attendance average is the nights a cadet was present over the nights their
    flight was actually inspected (absent — excused or AWOL — counts against it);
    overall = attendance fraction × score average (the squadron's own metric).
    All three columns are competition-ranked highest-first, within the window
    when ``days`` is given."""
    query = db.query(InspectionSheet)
    since = None
    if days is not None:
        since = (datetime.now() - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
        query = query.filter(InspectionSheet.date >= since)
    sheets = query.order_by(InspectionSheet.date).all()
    # Every cadet on the roll, banned ones included: banned only bars events.
    # Cadets who have left are no longer in Cadets, so they drop out here.
    cadets = (
        db.query(Cadet)
        .order_by(Cadet.last_name, Cadet.first_name)
        .all()
    )
    total = len(sheets)
    dates = [s.date.date().isoformat() for s in sheets]

    timelines: dict[int, list[dict]] = {c.cin: [] for c in cadets}
    for s in sheets:
        d = s.date.date().isoformat()
        data = s.data or {}
        uniform = data.get("uniform", "blues")
        by_cin = {
            m.get("cin"): m
            for m in data.get("marks", [])
            if m.get("cin") is not None
        }
        for c in cadets:
            m = by_cin.get(c.cin)
            if m is None:
                continue  # cadet wasn't recorded on this sheet
            timelines[c.cin].append(_timeline_entry(d, uniform, m))

    rows = []
    for c in cadets:
        tl = timelines[c.cin]
        rows.append({
            "cin":        c.cin,
            "first_name": c.first_name,
            "last_name":  c.last_name,
            "rank":       c.rank,
            "flight":     c.flight,
            "timeline":   tl,
            **summarise_timeline(tl),
        })

    att_ranks = _competition_ranks([r["attendance_avg"] for r in rows])
    score_ranks = _competition_ranks([r["score_avg"] for r in rows])
    overall_ranks = _competition_ranks([r["overall"] for r in rows])
    for r, ar, sr, orank in zip(rows, att_ranks, score_ranks, overall_ranks, strict=True):
        r["attendance_rank"] = ar
        r["score_rank"] = sr
        r["overall_rank"] = orank
        r["overall_rank_label"] = _ordinal(orank)

    return {"inspection_count": total, "dates": dates, "cadets": rows,
            "since": since.date().isoformat() if since else None}


# ── Per-date sheet browsing & PDF export ──────────────────────────────────────

def _grouped_sheet(db: Session, sheet: InspectionSheet) -> list[dict]:
    """Group a sheet's marks by flight, resolving cadet names, ready for display
    or PDF. Each flight carries its present count, AWOL count and penalty, and a
    score total (present cadets' scores minus the AWOL penalty)."""
    marks = (sheet.data or {}).get("marks", [])
    cins = [m.get("cin") for m in marks if m.get("cin") is not None]
    cadet_by_cin = {
        c.cin: c for c in db.query(Cadet).filter(Cadet.cin.in_(cins)).all()
    }

    flights: dict[str, dict] = {}
    for m in marks:
        cin = m.get("cin")
        cadet = cadet_by_cin.get(cin)
        # The flight stored on the mark (the one they were in that night) wins;
        # sheets from before it was stored fall back to the cadet's flight now.
        flight = m.get("flight") or (cadet.flight if cadet else None) or "Unassigned"
        faults, positives = _split_comments(m.get("comments") or [])
        fl = flights.setdefault(
            flight,
            {"flight": flight, "cadets": [], "present": 0, "awol": 0, "score_total": 0.0},
        )
        absent = bool(m.get("absent"))
        is_awol = bool(m.get("awol"))
        score = m.get("score")
        if is_awol:
            fl["awol"] += 1
        elif not absent:
            fl["present"] += 1
            if score is not None:
                fl["score_total"] += score
        fl["cadets"].append({
            "cin":        cin,
            # A cadet removed since keeps their whole mark and still counts in
            # the flight's figures; only their name is gone ("Cadet Left, <CIN>").
            "first_name": cadet.first_name if cadet else str(cin),
            "last_name":  cadet.last_name if cadet else "Cadet Left",
            "rank":       cadet.rank if cadet else None,
            "flight":     flight,
            "score":      score,
            "absent":     absent,
            "awol":       is_awol,
            "faults":     faults,
            "positives":  positives,
        })

    out = []
    for fl in flights.values():
        fl["cadets"].sort(key=lambda c: (c["last_name"], c["first_name"]))
        fl["penalty"] = fl["awol"] * AWOL_PENALTY
        fl["average"] = round(fl["score_total"] / fl["present"], 2) if fl["present"] else 0.0
        fl["total"] = round(fl["score_total"] - fl["penalty"], 2)
        del fl["score_total"]
        out.append(fl)
    out.sort(key=lambda f: _flight_order(f["flight"]))
    return out


def _flight_order(flight: str) -> tuple:
    order = {"NCO": 0, "A": 1, "B": 2, "C": 3}
    return (order.get(flight, 98), flight)


@router.get("/inspections/sheets")
def list_sheets(
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Submitted inspection sheets, newest first — for the date picker."""
    sheets = db.query(InspectionSheet).order_by(InspectionSheet.date.desc()).all()
    out = []
    for s in sheets:
        marks = (s.data or {}).get("marks", [])
        present = sum(1 for m in marks if not m.get("absent"))
        out.append({
            "id":           s.id,
            "date":         s.date.date().isoformat(),
            "submitted_by": s.submitted_by,
            "submitted_at": s.submitted_at.isoformat() if s.submitted_at else None,
            "cadet_count":  len(marks),
            "present":      present,
            "uniform":      (s.data or {}).get("uniform", "blues"),
        })
    return out


@router.get("/inspections/sheets/{sheet_id}")
def sheet_detail(
    sheet_id: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Full sheet grouped by flight, with cadet names and comments resolved."""
    sheet = db.query(InspectionSheet).filter(InspectionSheet.id == sheet_id).first()
    if not sheet:
        raise HTTPException(status_code=404, detail="Inspection not found")
    return {
        "id":           sheet.id,
        "date":         sheet.date.date().isoformat(),
        "submitted_by": sheet.submitted_by,
        "submitted_at": sheet.submitted_at.isoformat() if sheet.submitted_at else None,
        "uniform":      (sheet.data or {}).get("uniform", "blues"),
        "flights":      _grouped_sheet(db, sheet),
    }


@router.delete("/inspections/sheets/{sheet_id}")
def delete_sheet(
    sheet_id: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Permanently delete a submitted inspection sheet."""
    sheet = db.query(InspectionSheet).filter(InspectionSheet.id == sheet_id).first()
    if not sheet:
        raise HTTPException(status_code=404, detail="Inspection not found")
    db.delete(sheet)
    db.commit()
    return {"deleted": sheet_id}


@router.get("/inspections/sheets/{sheet_id}/pdf")
def sheet_pdf(
    sheet_id: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """Export a whole inspection (all flights) as a printable PDF."""
    from fastapi.responses import StreamingResponse

    from assessment_builders.inspection_pdf import build_inspection_pdf

    sheet = db.query(InspectionSheet).filter(InspectionSheet.id == sheet_id).first()
    if not sheet:
        raise HTTPException(status_code=404, detail="Inspection not found")

    date_str = sheet.date.date().isoformat()
    uniform = (sheet.data or {}).get("uniform", "blues")
    pdf = build_inspection_pdf(date_str, _grouped_sheet(db, sheet), uniform)
    return StreamingResponse(
        io.BytesIO(pdf),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="inspection-{date_str}.pdf"'
        },
    )


# ── AI analysis ───────────────────────────────────────────────────────────────

ANALYSIS_SYSTEM_PROMPT = (
    "You are a senior air cadet uniform inspecting officer. You review a cadet's "
    "inspection history and give concise, constructive feedback a staff member "
    "can act on. British English. Never invent faults that aren't in the data. " + PLAIN_ENGLISH
)

ANALYSIS_PROMPT_TEMPLATE = """Analyse this cadet's uniform inspection history and identify TRENDS.

Cadet: {name}
Inspections recorded: {count}
Score trend (oldest to newest, "-" = absent): {scores}
Average score: {score_avg} / 10

Recurring faults by uniform area (most frequent first):
{fault_summary}

Positive notes logged:
{positive_summary}

Write a short report with these sections, using markdown headings:
### Overall
One or two sentences on whether they are improving, declining or steady.
### Recurring issues
The uniform areas that keep coming up, with the specific fault. If a fault
appears across multiple inspections, say so plainly.
### What to focus on next
2–3 specific, practical actions for this cadet.

Keep it under 180 words. If there is very little data, say so and keep it brief."""


class AnalyseRequest(BaseModel):
    cin: int


@router.post("/inspections/analyse")
def analyse_cadet(  # sync on purpose — the slow AI call runs in the threadpool
    body: AnalyseRequest,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    """AI reasoning over a single cadet's inspection history, focused
    on recurring uniform faults and score trends."""
    cadet = db.query(Cadet).filter(Cadet.cin == body.cin).first()
    if not cadet:
        raise HTTPException(status_code=404, detail="Cadet not found")

    sheets = db.query(InspectionSheet).order_by(InspectionSheet.date).all()

    scores: list[str] = []
    fault_counts: dict[tuple[str, str], int] = {}
    positive_notes: list[str] = []
    recorded = 0
    for s in sheets:
        mark = next(
            (m for m in (s.data or {}).get("marks", []) if m.get("cin") == body.cin),
            None,
        )
        if mark is None:
            continue
        recorded += 1
        if mark.get("absent"):
            scores.append("-")
            continue
        scores.append(str(mark.get("score")) if mark.get("score") is not None else "?")
        faults, positives = _split_comments(mark.get("comments") or [])
        for f in faults:
            key = (f["region"] or "General", normalise(f["text"]))
            fault_counts[key] = fault_counts.get(key, 0) + 1
        for p in positives:
            positive_notes.append(f"{p['region']}: {p['text']}")

    if recorded == 0:
        raise HTTPException(status_code=404, detail="No inspection history for this cadet")

    numeric = [float(x) for x in scores if x not in ("-", "?")]
    score_avg = round(sum(numeric) / len(numeric), 2) if numeric else 0.0

    fault_summary = "\n".join(
        f"- {region} — \"{text}\" (×{n})"
        for (region, text), n in sorted(fault_counts.items(), key=lambda kv: -kv[1])
    ) or "- None logged"
    positive_summary = "\n".join(f"- {p}" for p in positive_notes[:12]) or "- None logged"

    prompt = ANALYSIS_PROMPT_TEMPLATE.format(
        name=f"{cadet.rank + ' ' if cadet.rank else ''}{cadet.first_name} {cadet.last_name}",
        count=recorded,
        scores=", ".join(scores),
        score_avg=score_avg,
        fault_summary=fault_summary,
        positive_summary=positive_summary,
    )

    try:
        analysis, model_id = generate(prompt, ANALYSIS_SYSTEM_PROMPT, temperature=0.4,
                                      max_tokens=4000, groq_max_tokens=1500)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))

    return {"cin": body.cin, "model": model_id, "analysis": analysis}
