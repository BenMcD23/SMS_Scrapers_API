"""NCO organisation chart (OC only): who leads what, flight by flight.

Rank, name, classification and flight come from the cadet's record, so the
chart keeps itself up to date. The OC can show someone in another flight and
can upload a photo; both live in ``NcoChartEntry``, never on the record.

Photos default to the public website's Our NCOs page, which lists people as
"M Beverley" with no CIN, so they are matched on surname and first initial, and
only when exactly one person fits on each side: no photo beats someone else's.
An uploaded photo stays in our database and never goes to the website.
"""

import logging
import re
import unicodedata
from collections import Counter
from datetime import datetime

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session, load_only, undefer

from core import cache
from core.config import GITHUB_BRANCH, GITHUB_REPO
from core.db import get_db
from core.github import github_headers
from core.ranks import CHART_RANKS, chart_rank
from core.security import require_oc
from database.models import Cadet, NcoChartEntry
from routers.website_people import PHOTO_DIRS, fetch_people, read_photo

logger = logging.getLogger(__name__)
router = APIRouter()

# The columns a chart always has, in the order it shows them. Flights come from
# Bader, so a fourth lettered one appears as soon as an NCO is in it.
DEFAULT_FLIGHTS = ["A", "B", "C"]
NCO_FLIGHT = "NCO"

MAX_PHOTO_BYTES = 15 * 1024 * 1024
WEBSITE_NCOS = "nco-chart:website-ncos"
# Long enough that opening the chart (one request per photo) reads the list
# once; short enough that a photo just added to the website soon shows.
WEBSITE_TTL = 120


def clean_flight(flight: str | None) -> str | None:
    """"A" for "A", " a " and "A Flight"; None when there isn't one."""
    return re.sub(r"\s+FLIGHT$", "", (flight or "").strip().upper()) or None


def _plain(text: str) -> str:
    """Letters only, no accents or case, so "O'Neill" is "O’Neill" and "Zoë" is "Zoe"."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if c.isalpha()).casefold()


def _website_key(name: str) -> tuple[str, str] | None:
    """("m", "beverley") for "M Beverley" or "Matthew Beverley"."""
    first, _, last = " ".join(name.split()).partition(" ")
    return (_plain(first)[:1], _plain(last)) if _plain(first) and _plain(last) else None


def match_website_photos(cadets: list[Cadet], website: list[dict]) -> dict[int, str]:
    """cin -> website image, for the NCOs only one website entry can be."""
    keys = {c.cin: (_plain(c.first_name)[:1], _plain(c.last_name)) for c in cadets}
    here = Counter(keys.values())
    there = Counter(k for p in website if (k := _website_key(p.get("name", ""))))
    images = {_website_key(p.get("name", "")): p.get("image") for p in website}
    return {cin: images[k] for cin, k in keys.items() if here[k] == 1 and there[k] == 1 and images[k]}


async def _website_ncos() -> list[dict] | None:
    """The website's NCO list, or None if GitHub can't be read: the chart is
    still worth showing without photos, so that never fails the page."""
    if (cached := cache.get(WEBSITE_NCOS)) is not None:
        return cached
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            ncos = (await fetch_people(client))["ncos"]
    except (HTTPException, ValueError, KeyError) as e:
        logger.warning("nco chart: couldn't read the website's NCOs: %s", getattr(e, "detail", e))
        return None
    cache.set(WEBSITE_NCOS, ncos, WEBSITE_TTL)
    return ncos


def _chart_cadets(db: Session) -> list[Cadet]:
    """Everyone on the chart, highest rank first then by surname. Ranks are
    filtered in Python so ``chart_rank`` stays the one place they're named."""
    roster = db.query(Cadet).filter(Cadet.banned.is_(False)).all()
    ncos = [c for c in roster if chart_rank(c.rank)]
    return sorted(ncos, key=lambda c: (CHART_RANKS.index(chart_rank(c.rank)),
                                       c.last_name.casefold(), c.first_name.casefold()))


def _entries(db: Session) -> dict[int, NcoChartEntry]:
    # Without the photos themselves: the chart only needs to know there is one.
    rows = db.query(NcoChartEntry).options(
        load_only(NcoChartEntry.cadet_id, NcoChartEntry.flight, NcoChartEntry.photo_at)).all()
    return {e.cadet_id: e for e in rows}


def _flight_options(cadets: list[Cadet]) -> list[str]:
    lettered = {f for c in cadets if (f := clean_flight(c.flight)) and len(f) == 1 and f.isalpha()}
    return [*sorted(lettered | set(DEFAULT_FLIGHTS)), NCO_FLIGHT]


def _nco(cin: int, db: Session) -> Cadet:
    cadet = db.get(Cadet, cin)
    if cadet is None:
        raise HTTPException(status_code=404, detail="Cadet not found")
    if not chart_rank(cadet.rank):
        raise HTTPException(status_code=400, detail=f"{cadet.first_name} {cadet.last_name} isn't an NCO")
    return cadet


def _tidy(db: Session, entry: NcoChartEntry) -> None:
    """Drop a row with nothing left in it: no row is what "all automatic" means."""
    if entry.flight is None and entry.photo_at is None:
        db.delete(entry)
    db.commit()


@router.get("/oc/nco-chart")
async def get_nco_chart(db: Session = Depends(get_db), idinfo: dict = Depends(require_oc)):
    cadets = _chart_cadets(db)
    entries = _entries(db)
    website = await _website_ncos()
    images = match_website_photos(cadets, website or [])

    def photo(cin: int) -> dict | None:
        # `version` goes in the photo's URL, so a new one is never hidden by a
        # browser's copy of the old.
        entry = entries.get(cin)
        if entry and entry.photo_at:
            return {"source": "upload", "version": entry.photo_at.isoformat()}
        if cin in images:
            return {"source": "website", "version": images[cin]}
        return None

    ncos = []
    for c in cadets:
        entry = entries.get(c.cin)
        moved_to = entry.flight if entry else None
        ncos.append({
            "cin": c.cin,
            "first_name": c.first_name,
            "last_name": c.last_name,
            "rank": chart_rank(c.rank),
            "classification": c.classification,
            "flight": moved_to or clean_flight(c.flight),
            "record_flight": clean_flight(c.flight),
            "moved": moved_to is not None,
            "photo": photo(c.cin),
        })
    return {
        "ranks": CHART_RANKS,
        "flights": _flight_options(cadets),
        "ncos": ncos,
        # False tells the page the gaps are GitHub's fault, not missing photos.
        "website_photos": website is not None,
    }


class FlightIn(BaseModel):
    flight: str | None = None


@router.put("/oc/nco-chart/{cin}/flight")
def set_chart_flight(
    cin: int,
    body: FlightIn,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_oc),
):
    """Show an NCO in another flight on the chart; null follows their record again."""
    cadet = _nco(cin, db)
    flight = clean_flight(body.flight)
    options = _flight_options(_chart_cadets(db))
    if flight is not None and flight not in options:
        raise HTTPException(status_code=400, detail=f"Flight must be one of: {', '.join(options)}.")
    # Choosing the flight they're already in isn't a move: stored as one, it
    # would pin them there when their record next changes.
    if flight == clean_flight(cadet.flight):
        flight = None
    entry = db.get(NcoChartEntry, cin)
    if entry is None and flight is not None:
        entry = NcoChartEntry(cadet_id=cin)
        db.add(entry)
    if entry is not None:
        entry.flight = flight
        _tidy(db, entry)
    return {"ok": True}


@router.put("/oc/nco-chart/{cin}/photo")
async def set_chart_photo(
    cin: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_oc),
):
    _nco(cin, db)
    if file.size and file.size > MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="That photo is too big (15 MB at most).")
    photo = await read_photo(file)
    if photo is None:
        raise HTTPException(status_code=400, detail="Choose a photo to upload.")
    entry = db.get(NcoChartEntry, cin)
    if entry is None:
        entry = NcoChartEntry(cadet_id=cin)
        db.add(entry)
    entry.photo, entry.photo_at = photo, datetime.now()
    db.commit()
    return {"ok": True}


@router.delete("/oc/nco-chart/{cin}/photo")
def remove_chart_photo(cin: int, db: Session = Depends(get_db), idinfo: dict = Depends(require_oc)):
    """Remove an uploaded photo; the website's shows again if there is one."""
    entry = db.get(NcoChartEntry, cin)
    if entry is None or entry.photo_at is None:
        raise HTTPException(status_code=404, detail="There's no uploaded photo to remove.")
    entry.photo = entry.photo_at = None
    _tidy(db, entry)
    return {"ok": True}


@router.get("/oc/nco-chart/{cin}/photo")
async def get_chart_photo(cin: int, db: Session = Depends(get_db), idinfo: dict = Depends(require_oc)):
    """The photo the chart shows. The website's come through here too, so every
    picture has one same-site address and the chart can be saved as a PNG."""
    _nco(cin, db)
    entry = db.get(NcoChartEntry, cin, options=[undefer(NcoChartEntry.photo)])
    if entry and entry.photo:
        return _image(entry.photo, "image/webp")

    image = match_website_photos(_chart_cadets(db), await _website_ncos() or []).get(cin)
    if image is None:
        raise HTTPException(status_code=404, detail="No photo")
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{PHOTO_DIRS['ncos']}/{image}"
    headers = {**github_headers(), "Accept": "application/vnd.github.raw+json"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.get(url, headers=headers, params={"ref": GITHUB_BRANCH})
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail="Couldn't reach GitHub for the photo.") from e
    if res.status_code != 200:
        raise HTTPException(status_code=502, detail=f"GitHub returned {res.status_code} for the photo.")
    kinds = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}
    return _image(res.content, kinds.get(image.rsplit(".", 1)[-1].lower(), "image/webp"))


def _image(data: bytes, media_type: str) -> Response:
    # Private: it's a cadet's photo behind a sign-in, so no shared cache keeps
    # it. A day is safe because the page puts the version in the address.
    return Response(data, media_type=media_type, headers={"Cache-Control": "private, max-age=86400"})
