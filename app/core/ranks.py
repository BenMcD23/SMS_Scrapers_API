"""Which cadet ranks put someone on the NCO team.

One rule, in one place: it decides who the appraisal page lists and who the
attendance page counts as an NCO. Those have to agree, so nothing re-derives it
locally.
"""

from sqlalchemy.orm import Session

from database.models import Cadet

# Rank is the only marker — flight isn't, NCOs stay posted to the flight they
# run. Staff ranks are never checked against this: a staff sergeant is not a
# cadet NCO.
# Both spellings: Bader shows ranks in full ("Corporal"), but the short forms
# turn up too (the preview seed and the site's rank order use them), and a
# short form missing from here quietly empties every NCO list.
NCO_RANKS = {"corporal", "sergeant", "flight sergeant", "cpl", "sgt", "fs", "f/sgt"}


def is_nco_rank(rank: str | None) -> bool:
    """True for a cadet rank in the NCO team. Case- and space-insensitive, as
    the rank is scraped verbatim from Bader."""
    return (rank or "").strip().lower() in NCO_RANKS


def nco_team(db: Session) -> list[Cadet]:
    """The NCO team in surname order. Ranks are filtered in Python rather than
    SQL so `is_nco_rank` stays the only place the ranks are named — the squadron
    roster is a couple of hundred rows, so the read costs nothing."""
    cadets = db.query(Cadet).order_by(Cadet.last_name, Cadet.first_name).all()
    return [cadet for cadet in cadets if is_nco_rank(cadet.rank)]


# The organisation chart's ranks, highest first. Unlike the NCO team above it
# has the cadet warrant officer on it: the chart shows who leads whom, while
# appraisals and NCO attendance are for the ranks below.
CHART_RANKS = ["CWO", "FS", "Sgt", "Cpl"]
_CHART_RANK = {
    "cadet warrant officer": "CWO", "cwo": "CWO", "cdt wo": "CWO",
    "flight sergeant": "FS", "fs": "FS", "f/sgt": "FS", "flt sgt": "FS",
    "sergeant": "Sgt", "sgt": "Sgt",
    "corporal": "Cpl", "cpl": "Cpl",
}


def chart_rank(rank: str | None) -> str | None:
    """The short rank an NCO goes on the organisation chart under, or None for
    anyone who isn't on it."""
    return _CHART_RANK.get((rank or "").strip().lower())
