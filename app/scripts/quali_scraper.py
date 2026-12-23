import json
import logging
import threading
from datetime import datetime

from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from scripts.attendance import get_attendance
from scripts.contacts_scraper import get_contacts, get_own_contact_methods
from scripts.profiles import CADETS, collect_profile_links, open_profile
from scripts.reports import page_through_report
from scripts.tables import ensure_all_rows_shown, entries_total, read_rows, wait_for_full_draw
from scripts.waiter import goto_page, open_tab, wait_for_aspx_load

logger = logging.getLogger(__name__)

scraper_lock = threading.Lock()


def get_cadet_names(page: Page):
    """Names, count, and the postback link for each row, off one drawn table.

    The links are collected here because this is the only point in a scrape where
    every row is rendered anyway. Handing them to the profile loop is what lets
    it skip redrawing the table once per cadet.
    """
    goto_page(page, CADETS["url"])
    wait_for_aspx_load(page)

    ensure_all_rows_shown(page, "Cadets_length", "Cadets")
    wait_for_full_draw(page, "Cadets")

    rows = read_rows(page, "#Cadets")
    if not rows:
        raise Exception("No cadet rows found")

    cadetNames = [
        " ".join(row[i].replace("\n", " ") for i in [1, 2]).strip()
        for row in rows
        if len(row) > 2
    ]

    info_el = page.wait_for_selector("#Cadets_info", timeout=20000)
    info_text = info_el.inner_text()

    numberOfCadets = entries_total(info_text)
    if numberOfCadets is None:
        raise Exception(f"Failed to parse number of cadets from text: '{info_text}'")

    profile_links = collect_profile_links(page, CADETS["link_marker"])

    return cadetNames, numberOfCadets, profile_links


CLASSIFICATION_LEVELS = [
    ("Master Air Cadet",  "ctl00_ctl00_cphBaseBody_cphBody_fvClassification_StaffCadetPart1ResultTypeLabel"),
    ("Senior Cadet",      "ctl00_ctl00_cphBaseBody_cphBody_fvClassification_SeniorCadetResultTypeLabel"),
    ("Leading Cadet",     "ctl00_ctl00_cphBaseBody_cphBody_fvClassification_LeadingCadetResultTypeLabel"),
    ("First Class Cadet", "ctl00_ctl00_cphBaseBody_cphBody_fvClassification_FirstClassPart3TypeLabel"),
]


def get_classification(page: Page):
    try:
        open_tab(
            page,
            "#ctl00_ctl00_cphBaseBody_cphBody_TabsCadet1_Classification",
            "#ctl00_ctl00_cphBaseBody_cphBody_TabsCadet1_Summary",
        )

        # The edit link only exists once the Classification form view has
        # rendered — the condition the fixed sleeps above were standing in for.
        page.wait_for_selector(
            "#ctl00_ctl00_cphBaseBody_cphBody_fvClassification_lbEdit",
            timeout=15000,
        )

        for label, input_id in CLASSIFICATION_LEVELS:
            try:
                el = page.query_selector(f"#{input_id}")
                if el is None:
                    continue
                value = el.get_attribute("value") or ""
                if value.strip().lower() == "pass":
                    return label
            except Exception:
                continue
        return "Junior Cadet"

    except Exception as e:
        logger.error(f"Warning: Could not extract classification: {e}")
        return None


def _norm_name(name: str) -> str:
    return " ".join((name or "").split()).casefold()


def _parse_classification_page(page: Page, result: dict, current):
    content = page.query_selector("div[id^='VisibleReportContent']")
    if not content:
        return current
    for row in content.query_selector_all("tr[valign='top']"):
        tds = row.query_selector_all("td")
        if len(tds) < 4:
            continue
        classification_cell = tds[-3].inner_text().strip()
        rank_cell = tds[-2].inner_text().strip()
        name_cell = tds[-1].inner_text().strip()
        if classification_cell == "Classification" and name_cell == "Name":
            continue
        if classification_cell and not rank_cell and not name_cell:
            current = classification_cell
        elif name_cell and rank_cell and not classification_cell:
            result[_norm_name(name_cell)] = current
    return current


CLASSIFICATIONS_URL = "https://sms.bader.mod.uk/reports/unitPersonnelClassifications.aspx"


def get_all_classifications(page: Page):
    result = {}
    current = None

    def read_page(p):
        nonlocal current
        current = _parse_classification_page(p, result, current)

    try:
        pages = page_through_report(page, CLASSIFICATIONS_URL, "rptvwReport", read_page)
        logger.info(f"Classification report: {pages} page(s), {len(result)} cadets matched")
    except Exception as e:
        logger.error(f"Warning: Could not load classification report: {e}")
    return result


def _read_qual_rows(page: Page):
    """Every direct-child row of the qualifications table, in one round trip.

    Returns the row's class, its cell texts, and whether its hidden sibling row
    carries a proof attachment — everything _parse_qual_rows needs, so a cadet
    with thirty quals costs one CDP call rather than a hundred.
    """
    return page.evaluate(
        """() => {
            const body = document.querySelector('tbody');
            if (!body) return [];
            return Array.from(body.children).filter(el => el.tagName === 'TR').map(tr => {
                const sib = tr.nextElementSibling;
                return {
                    className: tr.className || '',
                    cells: Array.from(tr.querySelectorAll('td')).map(td => td.innerText),
                    // The proofs table for each qual is already rendered in the
                    // hidden sibling row — a View link (hlAttachment) only exists
                    // when at least one proof is attached. No clicking needed.
                    hasAttachment: !!(sib && sib.classList.contains('sibling')
                        && sib.querySelector("a[id*='hlAttachment']")),
                };
            });
        }"""
    )


def _qual_date(text):
    try:
        return datetime.strptime((text or "").strip(), "%d/%m/%Y")
    except ValueError:
        return None


def _parse_qual_rows(rows, attachment_check_quals):
    """Qualification records out of the raw rows _read_qual_rows returned."""
    quals = []
    for row in rows:
        if "sibling" in (row.get("className") or ""):
            continue  # hidden proof/attachment row, not a qualification
        cells = row.get("cells") or []
        if not cells or not cells[0].strip():
            continue

        qual_type = cells[0].replace("\n", " ").strip()
        if qual_type.startswith("No results have been found"):
            continue  # Bader's placeholder row for a cadet with no quals
        quals.append({
            "qual_type": qual_type,
            "status": "true",
            "date_achieved": _qual_date(cells[1]) if len(cells) > 1 else None,
            "date_expires": _qual_date(cells[2]) if len(cells) > 2 else None,
            # Left as None — not False — for quals nobody asked us to check.
            "has_attachment": bool(row.get("hasAttachment"))
            if qual_type.casefold() in attachment_check_quals else None,
        })
    return quals


# By suffix: the tab strip is TabsCadet1 on the profile page and TabsCadet once
# a qualifications tab is open.
WHT_TAB = "a.dropdown-item[id$='_Wht']"
QUALS_DROPDOWN = "xpath=//a[contains(text(), 'Qualifications & Awards')]"
WHT_GRID = "ctl00_ctl00_cphBaseBody_cphBody_WHTGridView"


def _read_wht_rows(page: Page):
    """Each WHT row's labels, keyed by the label's id suffix (lblWHTType, ...),
    in one round trip. Keyed by id rather than column position because the
    grid's last two columns are unlabelled and may move."""
    return page.evaluate(
        """() => Array.from(document.querySelectorAll("span[id$='_lblWHTType']")).map(type => {
            const tr = type.closest('tr');
            const out = {};
            tr.querySelectorAll("span[id*='_lbl']").forEach(s => {
                out[s.id.slice(s.id.lastIndexOf('_') + 1)] = s.innerText;
            });
            return out;
        })"""
    )


def _parse_wht_rows(rows):
    """WHT records out of _read_wht_rows' output, minus duplicates and rows
    without a weapon or pass date."""
    whts = {}
    for row in rows:
        weapon = (row.get("lblWHTType") or "").strip()
        passed = _qual_date(row.get("lblWHTDate"))
        if not weapon or not passed:
            continue
        expires = _qual_date(row.get("lblWHTDateExpires"))
        whts[(weapon, passed)] = {
            "weapon": weapon,
            "date_passed": passed.date(),
            "date_expires": expires.date() if expires else None,
            "awarded_by": (row.get("lblAwardedBy") or "").strip() or None,
        }
    return list(whts.values())


def get_whts(page: Page):
    """Every weapon handling test on the open cadet profile, expired ones too.

    None (not []) when the tab or its grid didn't load, so the save keeps
    what's stored. Bader may render no grid at all for a cadet with no tests;
    that reads as None too, which is harmless as there is nothing to keep.
    """
    try:
        open_tab(page, QUALS_DROPDOWN, WHT_TAB)
        # Prefix match: the grid's table and every label in it start with this.
        page.wait_for_selector(f"[id^='{WHT_GRID}']", timeout=10000)
        rows = _read_wht_rows(page)
        # DataTables drops rows past the first page (10) from the DOM. Fewer
        # than that is everything, and such a table may have no length control
        # at all, which ensure_all_rows_shown would sit out its timeout for.
        if len(rows) >= 10:
            ensure_all_rows_shown(page, f"{WHT_GRID}_length", WHT_GRID)
            rows = _read_wht_rows(page)
        return _parse_wht_rows(rows)
    except Exception as e:
        logger.error(f"Warning: Could not extract WHTs: {e}")
        return None


CIN_LABEL = "#ctl00_ctl00_cphBaseBody_cphBody_overview_fvProfile_lblPersonnelNumber"


def _open_cadet_profile(page: Page, i, profile_links, numberOfCadets):
    """open_profile, then wait until the profile's CIN is actually on the page.

    The click fallback can come back before the navigation it started has even
    begun, so the list page reads as loaded and the CIN lookup ran against it.
    That cadet was then skipped for having no CIN, and so deleted as departed.
    Reopens once if the CIN never shows. Returns open_profile's fast-path flag.
    """
    for attempt in range(2):
        fast = open_profile(page, i, profile_links, CADETS, numberOfCadets)
        try:
            page.wait_for_selector(CIN_LABEL, timeout=15000)
            return fast
        except PlaywrightTimeoutError:
            logger.warning(f"Profile {i} showed no CIN (attempt {attempt + 1})")
    return fast


def get_cadet_info_and_qualifications(page: Page, cadetNames, numberOfCadets, scraper_messages, scraper_lock, stop_event=None, attachment_check_quals=None, profile_links=None):
    attachment_check_quals = attachment_check_quals or set()  # casefolded exact qual names to check for proof attachments
    profile_links = profile_links or {}
    cadet_data = []
    fast_opens = 0
    classifications_by_name = get_all_classifications(page)

    for i in range(numberOfCadets):
        # if i == 2:
        #     break
        if stop_event and stop_event.is_set():
            return cadet_data

        with scraper_lock:
            scraper_messages.append(json.dumps({"type": "info", "value": f"Scraping cadet {i + 1} of {numberOfCadets}: {cadetNames[i]}"}))

        if _open_cadet_profile(page, i, profile_links, numberOfCadets):
            fast_opens += 1

        # CIN
        try:
            cin_label = page.query_selector(CIN_LABEL)
            cin = cin_label.evaluate(
                "el => { let sib = el.nextElementSibling; while(sib) { if(sib.tagName==='H6') return sib.innerText.trim(); sib=sib.nextElementSibling; } return ''; }"
            )
        except Exception:
            cin = None

        # Rank
        try:
            rank_el = page.query_selector(".card-subtitle")
            rank = rank_el.inner_text().strip() if rank_el else None
        except Exception:
            rank = None

        # First name
        try:
            fn_el = page.query_selector("#ctl00_ctl00_cphBaseBody_cphBody_fvCadetDetail_txtGivenName")
            first_name = fn_el.input_value().strip() if fn_el else None
        except Exception:
            first_name = cadetNames[i].split()[0] if cadetNames[i] else None

        # Last name
        try:
            ln_el = page.query_selector("#ctl00_ctl00_cphBaseBody_cphBody_fvCadetDetail_txtSurname")
            last_name = ln_el.input_value().strip() if ln_el else None
        except Exception:
            last_name = cadetNames[i].split()[-1] if cadetNames[i] else None

        # Date of birth
        try:
            dob_el = page.query_selector(
                "xpath=//label[normalize-space()='Date of Birth']/following-sibling::input[@type='text'][1]"
            )
            if not dob_el:
                dob_el = page.query_selector(
                    "xpath=//label[normalize-space()='Date of Birth']/../following-sibling::div//input[@type='text'][1]"
                )
            dob_str = dob_el.input_value().strip() if dob_el else ""
            date_of_birth = datetime.strptime(dob_str, "%d/%m/%Y") if dob_str else None
        except Exception:
            date_of_birth = None

        # Flight
        try:
            flight_el = page.query_selector("#ctl00_ctl00_cphBaseBody_cphBody_fvCadetDetail_ddlFlightEdit")
            flight = None
            if flight_el:
                selected = flight_el.evaluate("el => el.options[el.selectedIndex] ? el.options[el.selectedIndex].text : ''")
                flight = selected.strip() if selected and selected.strip() != "Please Select ..." else None
        except Exception:
            flight = None

        # Only on the summary the profile opens on, so read before any tab.
        contact_methods = get_own_contact_methods(page)

        # Classification
        classification = classifications_by_name.get(_norm_name(f"{first_name} {last_name}"))
        if classification is None:
            classification = get_classification(page)

        # Navigate to qualifications
        open_tab(page, QUALS_DROPDOWN, "xpath=//a[contains(text(), 'General Qualifications')]")

        # None (not []) when the tab didn't load, so the save keeps what's stored
        # rather than syncing to an empty list.
        cadetQualifications = None
        try:
            # The tab is only really open once its table is there, which is what
            # the fixed sleeps in the loop above were waiting for.
            page.wait_for_selector("tbody", timeout=10000)
            cadetQualifications = _parse_qual_rows(_read_qual_rows(page), attachment_check_quals)
        except Exception as e:
            logger.error(f"Warning: Could not extract qualifications for {cadetNames[i]}: {e}")

        cadetWhts = get_whts(page)
        cadetAttendance = get_attendance(page)
        def contacts_warning(reason, name=cadetNames[i]):
            with scraper_lock:
                scraper_messages.append(json.dumps({
                    "type": "warning",
                    "value": f"[CONTACTS NOT READ] {name}: {reason}. Their parent contacts stay as they were.",
                }))

        contacts = get_contacts(page, warn=contacts_warning)

        cadet_data.append({
            "cin": cin,
            "first_name": first_name,
            "last_name": last_name,
            "rank": rank,
            "flight": flight,
            "date_of_birth": date_of_birth,
            "classification": classification,
            "qualifications": cadetQualifications,
            "whts": cadetWhts,
            "attendance": cadetAttendance,
            "contact_methods": contact_methods,
            "contacts": contacts,
        })

    with scraper_lock:
        scraper_messages.append(json.dumps({
            "type": "info",
            "value": f"Opened {fast_opens} of {len(cadet_data)} profile(s) without redrawing the cadet list.",
        }))

    return cadet_data
