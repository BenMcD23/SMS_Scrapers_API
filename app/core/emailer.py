"""Outbound email via the Gmail API, plus the HTML templates we send."""

import base64
import email.encoders
import email.mime.base
import email.mime.multipart
import email.mime.text
import html
import logging
import os
import re

from googleapiclient.discovery import build as google_build

from core.config import NOREPLY_EMAIL, SA_EMAIL, SA_PRIVATE_KEY, SITE_BASE_URL
from core.security import _service_account_creds

logger = logging.getLogger(__name__)

# Enough to catch a typo before we hand an address to Gmail. Deliberately not
# pydantic's EmailStr — that pulls in email-validator for a couple of fields,
# and Gmail rejects anything genuinely malformed anyway.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

FOOTER = (
    '<p style="margin:20px 0 0;font-size:12px;color:#999">'
    "This is an automatic email from 317 SMS. Please don't reply, as nobody reads this mailbox.</p>"
)


def send_email(to: str, subject: str, html_body: str, attachment: bytes | None = None,
               attachment_filename: str = "attachment.pdf",
               attachments: list[tuple[str, bytes, str]] | None = None,
               reply_to: str | None = None) -> None:
    """Send an HTML email, optionally with attachments.

    ``attachment``/``attachment_filename`` are the legacy single-PDF params (kept
    for existing callers). ``attachments`` is a list of ``(filename, data,
    mime_type)`` tuples for multiple/mixed files; both may be combined.

    ``reply_to`` points replies at a real mailbox — everything still sends from
    the unmonitored noreply account, so without it a reply goes nowhere. Any
    template used with it must drop the standard "do not reply" FOOTER.
    """
    if os.getenv("EMAIL_DISABLED", "").lower() in ("1", "true", "yes"):
        logger.warning(f"skipped (EMAIL_DISABLED): would send to {to}: {subject}")
        return
    if not SA_EMAIL or not SA_PRIVATE_KEY or not NOREPLY_EMAIL:
        logger.warning("skipped: service account or noreply email not configured")
        return

    # Normalise the legacy single attachment into the list form.
    all_attachments: list[tuple[str, bytes, str]] = list(attachments or [])
    if attachment:
        all_attachments.insert(0, (attachment_filename, attachment, "application/pdf"))

    try:
        creds = _service_account_creds(
            ["https://www.googleapis.com/auth/gmail.send"]
        ).with_subject(NOREPLY_EMAIL)
        gmail = google_build("gmail", "v1", credentials=creds, cache_discovery=False)

        msg = email.mime.multipart.MIMEMultipart("mixed")
        msg["From"] = f"317 ATC <{NOREPLY_EMAIL}>"
        msg["To"] = to
        msg["Subject"] = subject
        if reply_to:
            msg["Reply-To"] = reply_to
        msg.attach(email.mime.text.MIMEText(html_body, "html"))
        for filename, data, mime_type in all_attachments:
            maintype, _, subtype = (mime_type or "application/octet-stream").partition("/")
            att = email.mime.base.MIMEBase(maintype, subtype or "octet-stream")
            att.set_payload(data)
            email.encoders.encode_base64(att)
            att.add_header("Content-Disposition", "attachment", filename=filename)
            msg.attach(att)

        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        gmail.users().messages().send(userId="me", body={"raw": raw}).execute()
        logger.info(f"sent to {to}: {subject}")
    except Exception as e:
        logger.error(f"error sending to {to}: {e}")


def assessment_email_html(cadet_name: str, assessment_type: str, passed: bool, date: str, assessor_name: str) -> str:
    # The assessor name and date are typed by an NCO, so they're escaped.
    cadet_name, assessment_type, date, assessor_name = map(_esc, (cadet_name, assessment_type, date, assessor_name))
    result_colour = "#2e7d32" if passed else "#c62828"
    result_text = "PASSED" if passed else "NOT PASSED"
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Assessment Completed</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <table style="width:100%;border-collapse:collapse">
        <tr><td style="padding:6px 0;color:#555;width:140px">Cadet</td><td style="padding:6px 0;font-weight:bold">{cadet_name}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Assessment</td><td style="padding:6px 0">{assessment_type}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Date</td><td style="padding:6px 0">{date}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Assessor</td><td style="padding:6px 0">{assessor_name}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Result</td><td style="padding:6px 0;font-weight:bold;color:{result_colour}">{result_text}</td></tr>
      </table>
      {FOOTER}
    </div>
    """


def quali_expiry_email_html(rows: list[tuple[str, str, str, int]]) -> str:
    """rows: (cadet_name, qualification, expires_str, days_left), soonest first."""
    trs = "".join(
        f'<tr>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #eee">{name}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #eee">{qual}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #eee">{expires}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #eee;font-weight:bold;'
        f'color:{"#c62828" if days <= 30 else "#e65100"}">{days} days</td>'
        f'</tr>'
        for name, qual, expires, days in rows
    )
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:640px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Qualifications Expiring Soon</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>The following cadet qualifications expire within the next 3 months:</p>
      <table style="width:100%;border-collapse:collapse;font-size:14px">
        <tr>
          <th style="text-align:left;padding:6px 8px;border-bottom:2px solid #ccc">Cadet</th>
          <th style="text-align:left;padding:6px 8px;border-bottom:2px solid #ccc">Qualification</th>
          <th style="text-align:left;padding:6px 8px;border-bottom:2px solid #ccc">Expires</th>
          <th style="text-align:left;padding:6px 8px;border-bottom:2px solid #ccc">Time Left</th>
        </tr>
        {trs}
      </table>
      {FOOTER}
    </div>
    """


_COMPLIANCE_LABEL = {"expired": "Expired", "missing": "Not done", "expiring": "Due soon"}


def staff_compliance_email_html(name: str | None, rows: list[tuple[str, str, str, str]]) -> str:
    """rows: (person, item, status, expires_str), worst first. ``name`` greets
    one member of staff about their own items; None is the OC's digest."""
    trs = "".join(
        '<tr>'
        + ("" if name else f'<td style="padding:6px 8px;border-bottom:1px solid #eee">{_esc(person)}</td>')
        + f'<td style="padding:6px 8px;border-bottom:1px solid #eee">{_esc(item)}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #eee;font-weight:bold;'
        f'color:{"#e65100" if status == "expiring" else "#c62828"}">{_COMPLIANCE_LABEL.get(status, status)}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #eee">{_esc(expires)}</td>'
        f'</tr>'
        for person, item, status, expires in rows
    )
    th = 'style="text-align:left;padding:6px 8px;border-bottom:2px solid #ccc"'
    intro = (
        f"<p>Hi {_esc(name)},</p><p>The Volunteer Portal shows these are due or have lapsed. "
        "Please renew them on the portal, or tell the OC if the portal is wrong.</p>"
        if name else
        "<p>Staff whose DBS, BPSS or mandatory training is due within 60 days or has lapsed, "
        "from the last Volunteer Portal sync. Each has been emailed about their own.</p>"
    )
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:640px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">DBS and Mandatory Training</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      {intro}
      <table style="width:100%;border-collapse:collapse;font-size:14px">
        <tr>{"" if name else f"<th {th}>Staff</th>"}<th {th}>Item</th><th {th}>Status</th><th {th}>Expires</th></tr>
        {trs}
      </table>
      {FOOTER}
    </div>
    """


def exam_reminder_email_html(name: str, exams: list[str]) -> str:
    """The weekly nudge to a cadet with exams assigned on the Volunteer Portal."""
    items = "".join(f"<li>{_esc(e)}</li>" for e in exams)
    one = len(exams) == 1
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Exam Reminder</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>Hi {_esc(name)},</p>
      <p>You've been put in for {"this exam" if one else "these exams"} but we can't see that you've
      passed {"it" if one else "them"} yet:</p>
      <ul>{items}</ul>
      <p>Log in to the <a href="https://volunteers.bader.mod.uk/exams">Volunteer Portal</a> and sit
      {"it" if one else "them"} when you can. If you've already passed, ignore this: it can take a
      few days for us to catch up. Ask an NCO if you're stuck.</p>
      {FOOTER}
    </div>
    """


def ban_alert_email_html(rows: list[tuple[str, str]]) -> str:
    """rows: (cadet_name, event_title) — a banned cadet found signed up to an event."""
    trs = "".join(
        f'<tr>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #eee;font-weight:bold">{name}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #eee">{event}</td>'
        f'</tr>'
        for name, event in rows
    )
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:640px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Banned Cadet(s) On Events</h2>
      <hr style="border:none;border-top:2px solid #c62828;margin:0 0 20px">
      <p>The following banned cadet(s) are signed up to events on Bader:</p>
      <table style="width:100%;border-collapse:collapse;font-size:14px">
        <tr>
          <th style="text-align:left;padding:6px 8px;border-bottom:2px solid #ccc">Cadet</th>
          <th style="text-align:left;padding:6px 8px;border-bottom:2px solid #ccc">Event</th>
        </tr>
        {trs}
      </table>
      {FOOTER}
    </div>
    """


def ready_to_collect_email_html(cadet_name: str, item_name: str, item_kind: str, size: str = "") -> str:
    # The name is scraped from Bader and the item and size are typed in, so all
    # of them are escaped like any other free text.
    cadet_name, item_name, item_kind, size = map(_esc, (cadet_name, item_name, item_kind, size))
    size_line = f'<p style="font-size:14px;color:#555;margin:0 0 16px">Size: {size}</p>' if size else ""
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Item Ready to Collect</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>Hi {cadet_name},</p>
      <p>Your {item_kind} item is now ready to collect from the stores:</p>
      <p style="font-size:18px;font-weight:bold;margin:16px 0 4px">{item_name}</p>
      {size_line}
      <p>If you have any questions, speak to a member of staff.</p>
      {FOOTER}
    </div>
    """


def _gbp(amount: float) -> str:
    return f"£{amount:,.2f}"


def committee_request_submitted_html(reference: str, title: str, total: float,
                                     requester_name: str) -> str:
    """To the OC when a staff member submits a new committee request."""
    # Typed by staff or taken from a profile: escaped like any other free text.
    reference, title, requester_name = map(_esc, (reference, title, requester_name))
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">New Committee Request</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>There's a new purchase request for you to look at.</p>
      <table style="width:100%;border-collapse:collapse">
        <tr><td style="padding:6px 0;color:#555;width:140px">Reference</td><td style="padding:6px 0;font-weight:bold">{reference}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Title</td><td style="padding:6px 0">{title}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Requested by</td><td style="padding:6px 0">{requester_name}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Total</td><td style="padding:6px 0;font-weight:bold">{_gbp(total)}</td></tr>
      </table>
      <p style="font-size:14px;color:#555">The full request is attached as a PDF. Log in to 317 SMS to send it to the committee.</p>
      {FOOTER}
    </div>
    """


def committee_request_to_committee_html(reference: str, title: str, total: float,
                                        requester_name: str) -> str:
    """To the committee when the OC forwards a request for approval."""
    # Typed by staff or taken from a profile: escaped like any other free text.
    reference, title, requester_name = map(_esc, (reference, title, requester_name))
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Committee Purchase Request</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>The OC has sent this purchase request for the committee to approve.</p>
      <table style="width:100%;border-collapse:collapse">
        <tr><td style="padding:6px 0;color:#555;width:140px">Reference</td><td style="padding:6px 0;font-weight:bold">{reference}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Title</td><td style="padding:6px 0">{title}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Requested by</td><td style="padding:6px 0">{requester_name}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Total</td><td style="padding:6px 0;font-weight:bold">{_gbp(total)}</td></tr>
      </table>
      <p style="font-size:14px;color:#555">Full details are attached as a PDF.</p>
      {FOOTER}
    </div>
    """


def committee_request_decision_html(reference: str, title: str, approved: bool,
                                    reason: str | None = None) -> str:
    """To the requester when the OC approves or rejects a request."""
    # Typed by staff or taken from a profile: escaped like any other free text.
    reference, title, reason = _esc(reference), _esc(title), _esc(reason) if reason else reason
    colour = "#2e7d32" if approved else "#c62828"
    heading = "Committee Request Approved" if approved else "Committee Request Rejected"
    if approved:
        body = ("<p>Your committee request has been approved. You can go ahead and buy the items, then upload your receipts in 317 SMS and send "
                "them off for payment.</p>")
    else:
        reason_html = (f'<p style="margin:12px 0 0"><strong>Reason:</strong> {reason}</p>'
                       if reason else "")
        body = ("<p>Your committee request has been rejected. Speak to the OC if you "
                f"have any questions.</p>{reason_html}")
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px;color:{colour}">{heading}</h2>
      <hr style="border:none;border-top:2px solid {colour};margin:0 0 20px">
      <table style="width:100%;border-collapse:collapse">
        <tr><td style="padding:6px 0;color:#555;width:140px">Reference</td><td style="padding:6px 0;font-weight:bold">{reference}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Title</td><td style="padding:6px 0">{title}</td></tr>
      </table>
      {body}
      {FOOTER}
    </div>
    """


def committee_request_withdrawn_html(reference: str, title: str,
                                     requester_name: str) -> str:
    """To the OC when the requester withdraws a request."""
    # Typed by staff or taken from a profile: escaped like any other free text.
    reference, title, requester_name = map(_esc, (reference, title, requester_name))
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Committee Request Withdrawn</h2>
      <hr style="border:none;border-top:2px solid #6b7280;margin:0 0 20px">
      <p>{requester_name} has withdrawn a committee request.</p>
      <table style="width:100%;border-collapse:collapse">
        <tr><td style="padding:6px 0;color:#555;width:140px">Reference</td><td style="padding:6px 0;font-weight:bold">{reference}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Title</td><td style="padding:6px 0">{title}</td></tr>
      </table>
      <p style="font-size:14px;color:#555">No further action is needed.</p>
      {FOOTER}
    </div>
    """


def committee_request_payment_html(reference: str, title: str, total: float,
                                   requester_name: str, account_name: str,
                                   sort_code: str, account_number: str,
                                   receipt_count: int) -> str:
    """To the committee when the requester sends receipts off for payment."""
    # Typed by staff or taken from a profile: escaped like any other free text.
    reference, title, requester_name, account_name, sort_code, account_number = map(
        _esc, (reference, title, requester_name, account_name, sort_code, account_number))
    receipts_line = f"{receipt_count} receipt{'s' if receipt_count != 1 else ''}"
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Payment Request</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>{requester_name} has uploaded receipts for an approved committee request and would like to be paid back.</p>
      <table style="width:100%;border-collapse:collapse">
        <tr><td style="padding:6px 0;color:#555;width:150px">Reference</td><td style="padding:6px 0;font-weight:bold">{reference}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Title</td><td style="padding:6px 0">{title}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Amount</td><td style="padding:6px 0;font-weight:bold">{_gbp(total)}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Receipts attached</td><td style="padding:6px 0">{receipts_line}</td></tr>
      </table>
      <h3 style="margin:20px 0 4px;font-size:15px">Payment Details</h3>
      <table style="width:100%;border-collapse:collapse">
        <tr><td style="padding:6px 0;color:#555;width:150px">Account name</td><td style="padding:6px 0;font-weight:bold">{account_name}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Sort code</td><td style="padding:6px 0;font-weight:bold">{sort_code}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Account number</td><td style="padding:6px 0;font-weight:bold">{account_number}</td></tr>
      </table>
      <p style="font-size:14px;color:#555">The receipts and the original request are attached.</p>
      {FOOTER}
    </div>
    """


# ── NCO session plans ────────────────────────────────────────────────────────
# Unlike the committee templates above, these interpolate free-text a cadet NCO
# typed into a form, so every value goes through _esc before reaching the HTML.

def _esc(text: str | None) -> str:
    return html.escape(text or "")


def _plan_button(plan_id: int, label: str, colour: str = "#1565c0") -> str:
    return (
        f'<p style="margin:20px 0 0">'
        f'<a href="{SITE_BASE_URL}/session-plans/{plan_id}" '
        f'style="display:inline-block;background:{colour};color:#fff;text-decoration:none;'
        f'padding:10px 18px;border-radius:6px;font-size:14px">{label}</a></p>'
    )


def _plan_details_table(session_name: str, session_ic: str, session_date: str) -> str:
    return f"""
      <table style="width:100%;border-collapse:collapse">
        <tr><td style="padding:6px 0;color:#555;width:140px">Session</td><td style="padding:6px 0;font-weight:bold">{_esc(session_name)}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Session I/C</td><td style="padding:6px 0">{_esc(session_ic) or "—"}</td></tr>
        <tr><td style="padding:6px 0;color:#555">Date</td><td style="padding:6px 0">{_esc(session_date) or "—"}</td></tr>
      </table>
    """


def session_plan_submitted_html(plan_id: int, session_name: str, session_ic: str,
                                session_date: str, author_name: str,
                                resubmission: bool) -> str:
    """To staff when an NCO submits (or resubmits) a session plan for approval."""
    heading = "Session Plan Resubmitted" if resubmission else "Session Plan Submitted"
    lead = (
        f"{_esc(author_name)} has made the changes staff asked for and sent their session plan back for approval."
        if resubmission else
        f"{_esc(author_name)} has submitted a session plan for staff approval."
    )
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">{heading}</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>{lead}</p>
      {_plan_details_table(session_name, session_ic, session_date)}
      <p style="font-size:14px;color:#555">Review it in 317 SMS to approve it or send it back with
         the changes you want.</p>
      {_plan_button(plan_id, "Review session plan")}
      {FOOTER}
    </div>
    """


def session_plan_amendments_html(plan_id: int, session_name: str, session_ic: str,
                                 session_date: str, reviewer_name: str,
                                 amendment_note: str | None,
                                 section_feedback: list[tuple[str, str]]) -> str:
    """To the NCO when staff send a plan back for amendment.

    ``section_feedback`` is ``(section label, comment)`` for the sections the
    reviewer actually commented on — the paper sheet's "Staff Check & Feedback"
    column, so the NCO sees exactly which part needs work.
    """
    note_html = (
        f'<div style="margin:16px 0 0;padding:12px 14px;background:#fff4e5;'
        f'border-left:4px solid #e65100;border-radius:4px">'
        f'<p style="margin:0;white-space:pre-wrap">{_esc(amendment_note)}</p></div>'
        if amendment_note else ""
    )
    feedback_rows = "".join(
        f'<tr>'
        f'<td style="padding:8px;border-bottom:1px solid #eee;font-weight:bold;'
        f'width:170px;vertical-align:top">{_esc(label)}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #eee;white-space:pre-wrap">{_esc(comment)}</td>'
        f'</tr>'
        for label, comment in section_feedback
    )
    feedback_html = (
        f'<h3 style="margin:24px 0 6px;font-size:15px">Staff Feedback</h3>'
        f'<table style="width:100%;border-collapse:collapse;font-size:14px">{feedback_rows}</table>'
        if feedback_rows else ""
    )
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px;color:#e65100">Session Plan Needs Amending</h2>
      <hr style="border:none;border-top:2px solid #e65100;margin:0 0 20px">
      <p>{_esc(reviewer_name)} has reviewed your session plan and would like some changes
         before it can be approved.</p>
      {_plan_details_table(session_name, session_ic, session_date)}
      {note_html}
      {feedback_html}
      <p style="font-size:14px;color:#555">Make the changes in 317 SMS and submit it again. Staff will get an email.</p>
      {_plan_button(plan_id, "Open session plan", "#e65100")}
      {FOOTER}
    </div>
    """


def session_plan_approved_html(plan_id: int, session_name: str, session_ic: str,
                               session_date: str, reviewer_name: str,
                               amendment_note: str | None) -> str:
    """To the NCO when staff approve their session plan."""
    note_html = (
        f'<p style="margin:16px 0 0"><strong>Note from staff:</strong><br>'
        f'<span style="white-space:pre-wrap">{_esc(amendment_note)}</span></p>'
        if amendment_note else ""
    )
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px;color:#2e7d32">Session Plan Approved</h2>
      <hr style="border:none;border-top:2px solid #2e7d32;margin:0 0 20px">
      <p>{_esc(reviewer_name)} has approved your session plan. You can go ahead and run it.</p>
      {_plan_details_table(session_name, session_ic, session_date)}
      {note_html}
      {_plan_button(plan_id, "View session plan", "#2e7d32")}
      {FOOTER}
    </div>
    """


def leaver_removal_request_email_html(cadet_name: str, cin: int, last_attended: str | None,
                                      weeks_absent: int | None,
                                      attended: int, possible: int, notified_on: str,
                                      requested_by: str) -> str:
    """To the adjutant, asking them to remove a cadet who has stopped attending.

    Drops the shared FOOTER: it goes out with the OC as Reply-To, and the
    adjutant answering the OC is the point.
    """
    absent = f"{weeks_absent} weeks" if weeks_absent is not None else "an unknown time"
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Cadet removal request</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>Hi,</p>
      <p>Please remove <strong>{_esc(cadet_name)}</strong> (CIN {cin}) from the squadron.</p>
      <ul>
        <li>Last on parade: {_esc(last_attended or "no parade on record")}</li>
        <li>Last parade was {absent} ago; at {attended} of the last {possible} parade nights</li>
        <li>Parents were sent a leaver query on {_esc(notified_on)}, giving two weeks'
            notice, and the notice period has now passed.</li>
      </ul>
      <p style="margin-top:20px">Thanks,<br>{_esc(requested_by)}</p>
      <p style="margin:20px 0 0;font-size:12px;color:#999">
        Replies to this email go to {_esc(requested_by)}.</p>
    </div>
    """


def nco_appraisal_email_html(nco_name: str, appraisal_date: str, next_review: str,
                             appraised_by: str, reply_to: str | None = None) -> str:
    """To the NCO the appraisal is about, carrying the appraisal PDF.

    Drops the shared FOOTER when a reply_to is given: it goes out from the
    unmonitored noreply account, so with a real mailbox attached "do not reply"
    would be wrong — an NCO who wants to talk about their appraisal should.
    """
    tail = (
        f'<p style="margin:20px 0 0;font-size:12px;color:#999">'
        f"Replies to this email go to {_esc(reply_to)}.</p>"
        if reply_to else FOOTER
    )
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Your NCO Appraisal</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>Hi {_esc(nco_name)},</p>
      <p>Your NCO appraisal is attached as a PDF. It was completed on
         {_esc(appraisal_date)} by {_esc(appraised_by)}.</p>
      <p>Please read it through, especially the targets. We'll go over them at your next review in {_esc(next_review)}.</p>
      <p>If you disagree with anything in it, speak to a member of staff.</p>
      <p style="margin-top:20px">317 (Failsworth) Squadron</p>
      {tail}
    </div>
    """


def activity_log_complete_email_html(cadet_name: str, section: str, level: str, weeks: int,
                                     assessor_name: str, activity: str) -> str:
    """To staff when a cadet logs the last week a DofE section needs, carrying
    the activity log PDF for the assessor to sign off."""
    assessor = (f"<li>Assessor: {_esc(assessor_name)}</li>" if assessor_name
                else "<li>Assessor: <em>not filled in yet</em></li>")
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">DofE {_esc(section)} section finished</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p><strong>{_esc(cadet_name)}</strong> has logged at least an hour a week for
         {weeks} weeks and finished their {_esc(level)} DofE {_esc(section)} section.</p>
      <ul>
        <li>Activity: {_esc(activity)}</li>
        {assessor}
      </ul>
      <p>Their DofE activity log is attached as a PDF, ready for the assessor to check and initial.</p>
      {FOOTER}
    </div>
    """


def recruit_form_confirmation_html(cadet_first_name: str, forms: list[str],
                                   contact_name: str, contact_email: str) -> str:
    """To the parent once they submit a recruit's joining form, carrying a copy
    of what they signed (the 3822A, and the 3822H when there is one).

    Drops the shared FOOTER: it goes out with the recruiting contact as
    Reply-To, so a parent who spots a mistake can just reply.
    """
    attached = " and ".join(f"RAFAC {f}" for f in forms)
    name = _esc(cadet_first_name)
    contact = f'{_esc(contact_name)} at <a href="mailto:{_esc(contact_email)}">{_esc(contact_email)}</a>'
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Joining form received</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>Hello,</p>
      <p>Thank you for completing {name}'s joining form for 317 Squadron RAF Air Cadets.
         It has reached the squadron.</p>
      <p>A copy of the signed {attached} is attached for your records. Staff will add
         {name} to the Cadet Forces system and set up their Cadet Portal account.</p>
      <p>If anything on the forms is wrong, or you have any problems, please contact {contact}.
         If anything changes later, especially anything medical, let the squadron know.</p>
      <p style="margin:20px 0 0;font-size:12px;color:#999">
        Replies to this email go to {_esc(contact_name)}.</p>
    </div>
    """


def recruit_form_link_html(cadet_first_name: str, link: str, expires: str,
                           contact_name: str, contact_email: str) -> str:
    """To a parent who signed their child up on the recruitment-evening page:
    the link to the full joining form, to finish at home.

    Drops the shared FOOTER, like the confirmation: it goes out with the
    recruiting contact as Reply-To.
    """
    name = _esc(cadet_first_name)
    contact = f'{_esc(contact_name)} at <a href="mailto:{_esc(contact_email)}">{_esc(contact_email)}</a>'
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">{name}'s joining form</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p>Hello,</p>
      <p>Thank you for signing {name} up to join 317 Squadron RAF Air Cadets.</p>
      <p>The next step is the joining form (RAFAC 3822A, and the health declaration if it applies).
         It takes about 20 minutes and saves as you go, so you can come back to it.</p>
      <p style="margin:24px 0">
        <a href="{_esc(link)}" style="background:#1565c0;color:#fff;padding:12px 20px;border-radius:6px;text-decoration:none;font-weight:bold">Fill in the joining form</a>
      </p>
      <p>The link works until {_esc(expires)}. It is for {name}'s form only, so please don't share it.</p>
      <p>Any problems or questions, contact {contact}.</p>
      <p style="margin:20px 0 0;font-size:12px;color:#999">
        Replies to this email go to {_esc(contact_name)}.</p>
    </div>
    """


# ── Programme comments ───────────────────────────────────────────────────────
# Modelled on Google Docs' comment emails: who did what, the bit of the
# programme the thread is about, the thread itself with the new comment
# picked out, and buttons straight to it. Bodies are free text from staff and
# NCOs, so everything goes through _esc.

PROGRAMME_COMMENT_VERBS = {
    "mention": "mentioned you in a comment",
    "assigned": "assigned you an action item",
    "reply": "replied to a comment",
    "resolved": "resolved a comment",
    "reopened": "reopened a comment",
}

PROGRAMME_COMMENT_REASONS = {
    "mention": "You got this email because you were mentioned in this thread.",
    "assigned": "You got this email because this action item is assigned to you.",
    "reply": "You got this email because you're in this thread.",
    "resolved": "You got this email because you're in this thread.",
    "reopened": "You got this email because you're in this thread.",
}


def _initials(name: str) -> str:
    parts = [p for p in (name or "").split() if p[:1].isalpha()]
    return ((parts[0][0] if parts else "?") + (parts[-1][0] if len(parts) > 1 else "")).upper()


def programme_comment_subject(kind: str, actor: str, programme_name: str) -> str:
    return f"{actor} {PROGRAMME_COMMENT_VERBS[kind]} on the {programme_name}"


def programme_comment_email_html(kind: str, actor: str, programme_name: str, quote: str | None,
                                 thread: list[tuple[str, str, bool]], link: str,
                                 assignee: str | None = None) -> str:
    """One email for every kind of comment notification.

    ``thread`` is ``(author, body, is_new)`` oldest first, bodies already in
    plain text (mentions as "@Name"); the newest few are shown, as Docs does,
    with the comment this email is about highlighted. ``link`` opens the
    programme on the thread."""
    verb = PROGRAMME_COMMENT_VERBS[kind]
    shown = thread[-4:]
    earlier = len(thread) - len(shown)
    rows = []
    if earlier:
        rows.append(f'<p style="margin:0 0 10px;font-size:13px;color:#777">'
                    f'{earlier} earlier comment{"s" if earlier != 1 else ""}</p>')
    for author, body, is_new in shown:
        background = "#eef3fb" if is_new else "#ffffff"
        rows.append(
            f'<table role="presentation" style="width:100%;border-collapse:collapse;margin:0 0 8px;'
            f'background:{background};border-radius:8px"><tr>'
            f'<td style="width:40px;padding:10px 0 10px 10px;vertical-align:top">'
            f'<div style="width:30px;height:30px;border-radius:15px;background:#1f3a68;color:#fff;'
            f'font-size:12px;line-height:30px;text-align:center;font-weight:bold">{_esc(_initials(author))}</div></td>'
            f'<td style="padding:10px;vertical-align:top;font-size:14px">'
            f'<div style="font-weight:bold;margin:0 0 2px">{_esc(author)}</div>'
            f'<div style="white-space:pre-wrap;color:#222">{_esc(body)}</div></td></tr></table>'
        )
    quote_html = (
        f'<div style="margin:0 0 16px;padding:8px 12px;border-left:4px solid #f0b400;background:#fff8e1;'
        f'font-size:13px;color:#444">{_esc(quote)}</div>' if quote else ""
    )
    assignee_html = (
        f'<p style="margin:0 0 12px;font-size:13px;color:#1f3a68"><strong>Assigned to {_esc(assignee)}</strong></p>'
        if assignee else ""
    )
    button = ("display:inline-block;text-decoration:none;padding:9px 18px;border-radius:6px;"
              "font-size:14px;margin:0 8px 0 0")
    reply_link = f"{link}&reply=1" if "?" in link else f"{link}?reply=1"
    return f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px">
      <p style="margin:0 0 6px;font-size:12px;color:#777">317 SMS · Programme</p>
      <h2 style="margin:0 0 16px;font-size:18px;font-weight:normal">
        <strong>{_esc(actor)}</strong> {verb} on the
        <a href="{_esc(link)}" style="color:#1565c0">{_esc(programme_name)}</a></h2>
      {quote_html}
      {assignee_html}
      {''.join(rows)}
      <p style="margin:18px 0 0">
        <a href="{_esc(reply_link)}" style="{button}background:#1f3a68;color:#fff">Reply</a>
        <a href="{_esc(link)}" style="{button}border:1px solid #1f3a68;color:#1f3a68">Open</a>
      </p>
      <p style="margin:20px 0 0;font-size:12px;color:#777">{PROGRAMME_COMMENT_REASONS[kind]}
        Reply in 317 SMS: replies to this email aren't read.</p>
    </div>
    """


_PARADE_SECTIONS = (
    ("absent", "Absent", "#c62828"),
    ("authorised", "Authorised absence", "#e65100"),
    ("present", "Present", "#2e7d32"),
)


def parade_report_email_html(night_label: str, link: str, entries: list[dict]) -> str:
    """A parade night's cadet register for the report recipients.

    ``entries`` are {name, rank, flight, status, state}. Every cadet on the
    register is listed, absent first, then authorised absences, then present,
    so the people to follow up are at the top. Names come from Bader and are
    escaped like any other scraped text.
    """
    counts = {key: sum(1 for e in entries if e["state"] == key) for key, _, _ in _PARADE_SECTIONS}
    marked = len(entries)
    turnout = round(100 * counts["present"] / marked) if marked else 0
    th = 'style="text-align:left;padding:6px 8px;border-bottom:2px solid #ccc"'
    td = 'style="padding:6px 8px;border-bottom:1px solid #eee"'

    sections = []
    for key, title, colour in _PARADE_SECTIONS:
        rows = [e for e in entries if e["state"] == key]
        if not rows:
            body = '<p style="color:#555;margin:4px 0 0">None.</p>'
        else:
            trs = "".join(
                f"<tr><td {td}>{_esc(e['name'])}</td><td {td}>{_esc(e['rank'])}</td>"
                f"<td {td}>{_esc(e['flight'])}</td><td {td}>{_esc(e['status'])}</td></tr>"
                for e in rows
            )
            body = (
                '<table style="width:100%;border-collapse:collapse;font-size:14px">'
                f"<tr><th {th}>Cadet</th><th {th}>Rank</th><th {th}>Flight</th><th {th}>Bader status</th></tr>"
                f"{trs}</table>"
            )
        sections.append(
            f'<h3 style="margin:24px 0 4px;color:{colour}">{title} ({len(rows)})</h3>{body}'
        )

    return f"""
    <div style="font-family:Arial,sans-serif;max-width:640px;margin:0 auto;padding:24px">
      <h2 style="margin:0 0 4px">Parade night attendance: {_esc(night_label)}</h2>
      <hr style="border:none;border-top:2px solid #1565c0;margin:0 0 20px">
      <p style="margin:0">Cadets on the register: <b>{marked}</b>.
        Present <b>{counts["present"]}</b> ({turnout}%),
        authorised absence <b>{counts["authorised"]}</b>,
        absent <b>{counts["absent"]}</b>.</p>
      {"".join(sections)}
      <p style="margin:20px 0 0">
        <a href="{link}" style="display:inline-block;background:#1565c0;color:#fff;text-decoration:none;
          padding:10px 18px;border-radius:6px;font-size:14px">Open the report</a></p>
      {FOOTER}
    </div>
    """
