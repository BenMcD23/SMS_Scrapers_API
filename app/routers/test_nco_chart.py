"""The OC's NCO organisation chart. GitHub is the FakeGitHub from conftest."""

import io
import json

import pytest
from fastapi import HTTPException
from PIL import Image

from core import cache
from core.config import GITHUB_REPO
from core.ranks import chart_rank
from database.models import Cadet, NcoChartEntry
from routers.nco_chart import WEBSITE_NCOS, clean_flight, match_website_photos
from routers.website_people import PEOPLE_JSON_PATH, PHOTO_DIRS

URL = "/oc/nco-chart"


@pytest.fixture(autouse=True)
def _no_cached_website():
    cache.invalidate(WEBSITE_NCOS)
    yield
    cache.invalidate(WEBSITE_NCOS)


def _jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (1200, 1600), "blue").save(buf, "JPEG")
    return buf.getvalue()


def _website(github, *people):
    ncos = [{"rank": r, "name": n, "image": i} for r, n, i in people]
    github.files[GITHUB_REPO] = {PEOPLE_JSON_PATH: json.dumps({"staff": [], "ncos": ncos}).encode()}
    for _, _, image in people:
        github.files[GITHUB_REPO][f"{PHOTO_DIRS['ncos']}/{image}"] = f"photo of {image}".encode()


@pytest.fixture
def squadron(db, github):
    db.add_all([
        Cadet(cin=1, first_name="Toby", last_name="Wimble", rank="Cadet Warrant Officer", flight="NCO",
              classification="Master Air Cadet"),
        Cadet(cin=2, first_name="Matthew", last_name="Bever", rank="Flight Sergeant", flight="B"),
        Cadet(cin=3, first_name="Zoë", last_name="Ó Briain", rank="Sgt", flight="A Flight"),
        Cadet(cin=4, first_name="Hannah", last_name="Box", rank="Corporal", flight=None),
        Cadet(cin=5, first_name="Al", last_name="Able", rank="Corporal", flight="A"),
        Cadet(cin=6, first_name="Una", last_name="Plain", rank="Cadet", flight="A"),
        Cadet(cin=7, first_name="Gone", last_name="Away", rank="Corporal", flight="A", banned=True),
        Cadet(cin=8, first_name="No", last_name="Rank", rank=None, flight="A"),
    ])
    db.commit()
    _website(github, ("FS", "M Bever", "FS Bever.webp"), ("Cpl", "Z O'Briain", "z.webp"))


def _chart(api):
    res = api.get(URL, headers=api.as_("oc"))
    assert res.status_code == 200, res.text
    return res.json()


def _by_cin(api):
    return {n["cin"]: n for n in _chart(api)["ncos"]}


def _upload(api, cin=5, content=None, who="oc"):
    return api.put(f"{URL}/{cin}/photo", headers=api.as_(who),
                   files={"file": ("me.jpg", _jpeg() if content is None else content, "image/jpeg")})


def _move(api, flight, cin=5, who="oc"):
    return api.put(f"{URL}/{cin}/flight", headers=api.as_(who), json={"flight": flight})


CALLS = [("GET", URL), ("PUT", f"{URL}/5/flight"), ("PUT", f"{URL}/5/photo"),
         ("GET", f"{URL}/5/photo"), ("DELETE", f"{URL}/5/photo")]


@pytest.mark.parametrize("method,path", CALLS)
@pytest.mark.parametrize("who,status", [(None, 401), ("cadet", 403), ("nco", 403), ("snco", 403), ("staff", 403),
                                        ("owner", 403)])
def test_only_the_oc_gets_in(api, squadron, method, path, who, status, monkeypatch):
    import core.security as security
    if who == "owner" and security.is_oc(security.OWNER_EMAIL):
        pytest.skip("the owner may act as the OC here")
    kwargs = {"json": {"flight": "A"}} if path.endswith("flight") else {}
    if method == "PUT" and path.endswith("photo"):
        kwargs = {"files": {"file": ("me.jpg", b"x", "image/jpeg")}}
    res = api.request(method, path, headers=api.as_(who) if who else {}, **kwargs)
    assert res.status_code == status


def test_lists_ncos_by_rank_then_surname_and_nobody_else(api, squadron):
    # Not the plain cadet, the banned one or the one with no rank.
    body = _chart(api)
    assert [(n["cin"], n["rank"]) for n in body["ncos"]] == [
        (1, "CWO"), (2, "FS"), (3, "Sgt"), (5, "Cpl"), (4, "Cpl")]
    assert body["ncos"][0] == {
        "cin": 1, "first_name": "Toby", "last_name": "Wimble", "rank": "CWO", "classification": "Master Air Cadet",
        "flight": "NCO", "record_flight": "NCO", "moved": False, "photo": None}
    assert body["ncos"][2]["flight"] == "A"  # "A Flight" on the record
    assert body["ncos"][4]["flight"] is None
    assert body["flights"] == ["A", "B", "C", "NCO"]


def test_an_empty_squadron_is_an_empty_chart(api, github):
    _website(github)
    assert _chart(api)["ncos"] == []


@pytest.mark.parametrize("rank,short", [
    ("Corporal", "Cpl"), (" sgt ", "Sgt"), ("F/Sgt", "FS"), ("CWO", "CWO"), ("Cadet", None), ("Flt Lt", None),
    ("Warrant Officer", None), ("", None), (None, None)])
def test_chart_ranks_cover_both_spellings(rank, short):
    assert chart_rank(rank) == short


@pytest.mark.parametrize("raw,clean", [("a", "A"), ("B Flight", "B"), ("  ", None), (None, None), ("NCO", "NCO")])
def test_flights_are_read_however_theyre_written(raw, clean):
    assert clean_flight(raw) == clean


# ── photos from the website ────────────────────────────────────────────────

def test_website_photos_match_on_initial_and_surname_through_accents(api, squadron):
    ncos = _by_cin(api)
    assert ncos[2]["photo"] == {"source": "website", "version": "FS Bever.webp"}
    assert ncos[3]["photo"] == {"source": "website", "version": "z.webp"}
    res = api.get(f"{URL}/2/photo", headers=api.as_("oc"))
    assert (res.status_code, res.content) == (200, b"photo of FS Bever.webp")
    assert res.headers["cache-control"].startswith("private")


def _cadet(cin, first, last):
    return Cadet(cin=cin, first_name=first, last_name=last)


def test_a_name_that_could_be_two_people_gets_no_photo():
    entry = {"name": "T Tyr", "image": "t.webp"}
    # Two of ours for one photo, then one of ours for two photos.
    assert match_website_photos([_cadet(1, "Tia", "Tyr"), _cadet(2, "Tom", "Tyr")], [entry]) == {}
    assert match_website_photos([_cadet(1, "Tia", "Tyr")], [entry, {"name": "T Tyr", "image": "u.webp"}]) == {}
    # Sharing a surname alone is fine.
    assert match_website_photos([_cadet(1, "Tia", "Tyr"), _cadet(2, "Eli", "Tyr")], [entry]) == {1: "t.webp"}


@pytest.mark.parametrize("entry", [{}, {"name": ""}, {"name": "Bever"}, {"name": "M Bever"}])
def test_a_half_filled_website_entry_is_ignored(entry):
    assert match_website_photos([_cadet(1, "Matthew", "Bever")], [entry]) == {}


def test_the_chart_still_loads_without_github(api, squadron, github, http):
    github.files[GITHUB_REPO] = {}
    body = _chart(api)
    assert body["website_photos"] is False
    assert len(body["ncos"]) == 5
    # A failure isn't remembered: the next load tries again.
    _website(github, ("FS", "M Bever", "m.webp"))
    assert _chart(api)["website_photos"] is True


def test_a_photo_github_wont_give_is_a_502(api, squadron, github):
    del github.files[GITHUB_REPO][f"{PHOTO_DIRS['ncos']}/FS Bever.webp"]
    assert api.get(f"{URL}/2/photo", headers=api.as_("oc")).status_code == 502


def test_no_photo_anywhere_is_404(api, squadron):
    assert api.get(f"{URL}/5/photo", headers=api.as_("oc")).status_code == 404


# ── uploads ────────────────────────────────────────────────────────────────

def test_an_upload_beats_the_website_and_never_leaves_our_database(api, squadron, github):
    assert _upload(api, cin=2).status_code == 200
    assert _by_cin(api)[2]["photo"]["source"] == "upload"
    res = api.get(f"{URL}/2/photo", headers=api.as_("oc"))
    assert res.headers["content-type"] == "image/webp"
    assert Image.open(io.BytesIO(res.content)).size == (600, 800)
    assert github.commits == []
    # Removing it brings the website's back.
    assert api.delete(f"{URL}/2/photo", headers=api.as_("oc")).status_code == 200
    assert _by_cin(api)[2]["photo"]["source"] == "website"


def test_a_new_upload_changes_the_version(api, squadron):
    _upload(api)
    first = _by_cin(api)[5]["photo"]["version"]
    _upload(api)
    assert _by_cin(api)[5]["photo"]["version"] != first


@pytest.mark.parametrize("content", [b"%PDF-1.4 no", b""])
def test_a_file_that_isnt_a_photo_is_refused(api, db, squadron, content):
    assert _upload(api, content=content).status_code == 400
    assert db.query(NcoChartEntry).count() == 0


def test_an_oversized_photo_is_refused(api, squadron, monkeypatch):
    monkeypatch.setattr("routers.nco_chart.MAX_PHOTO_BYTES", 10)
    assert _upload(api).status_code == 413


def test_removing_a_photo_that_isnt_there_is_404(api, squadron):
    assert api.delete(f"{URL}/5/photo", headers=api.as_("oc")).status_code == 404


# ── moving ─────────────────────────────────────────────────────────────────

def test_moving_changes_the_chart_and_not_the_record(api, db, squadron):
    assert _move(api, "C").status_code == 200
    nco = _by_cin(api)[5]
    assert (nco["flight"], nco["record_flight"], nco["moved"]) == ("C", "A", True)
    assert db.get(Cadet, 5).flight == "A"


@pytest.mark.parametrize("back", [None, "", "A"])
def test_moving_back_follows_the_record_again(api, db, squadron, back):
    _move(api, "C")
    assert _move(api, back).status_code == 200
    assert db.query(NcoChartEntry).count() == 0
    db.get(Cadet, 5).flight = "B"
    db.commit()
    assert _by_cin(api)[5]["flight"] == "B"


def test_moving_back_keeps_an_uploaded_photo(api, squadron):
    _upload(api)
    _move(api, "C")
    _move(api, None)
    assert _by_cin(api)[5]["photo"]["source"] == "upload"


def test_removing_a_photo_keeps_a_move(api, squadron):
    _move(api, "C")
    _upload(api)
    api.delete(f"{URL}/5/photo", headers=api.as_("oc"))
    assert _by_cin(api)[5]["flight"] == "C"


def test_a_flight_the_squadron_doesnt_have_is_refused(api, squadron):
    res = _move(api, "Q")
    assert res.status_code == 400
    assert "A, B, C, NCO" in res.json()["detail"]


@pytest.mark.parametrize("cin,status", [(999, 404), (6, 400)])
def test_only_ncos_can_be_changed(api, squadron, cin, status):
    assert _move(api, "A", cin=cin).status_code == status
    assert _upload(api, cin=cin).status_code == status


def test_deleting_a_cadet_takes_their_chart_entry(api, db, squadron):
    _upload(api)
    db.delete(db.get(Cadet, 5))
    db.commit()
    assert db.query(NcoChartEntry).count() == 0


def test_github_timing_out_leaves_the_chart_without_photos(api, squadron, monkeypatch):
    async def unreachable(client):
        raise HTTPException(status_code=502, detail="Couldn't reach GitHub")

    monkeypatch.setattr("routers.nco_chart.fetch_people", unreachable)
    body = _chart(api)
    assert body["website_photos"] is False
    assert all(n["photo"] is None for n in body["ncos"])
