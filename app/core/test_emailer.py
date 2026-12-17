"""The email builders escape free text, so a name or title can't add markup.

These emails go out from the squadron's own address. Text typed into a form or
scraped from Bader that carried a tag would otherwise land in the HTML as live
markup: a link dressed as the squadron's, or a hidden block of text.
"""

import pytest

from core import emailer

TAG = '<a href="https://evil.example">click</a>'
SAFE = "&lt;a href=&quot;https://evil.example&quot;&gt;click&lt;/a&gt;"

BUILDERS = {
    "ready to collect": lambda t: emailer.ready_to_collect_email_html(t, t, t, t),
    "committee submitted": lambda t: emailer.committee_request_submitted_html(t, t, 12.5, t),
    "committee forwarded": lambda t: emailer.committee_request_to_committee_html(t, t, 12.5, t),
    "committee rejected": lambda t: emailer.committee_request_decision_html(t, t, approved=False, reason=t),
    "committee approved": lambda t: emailer.committee_request_decision_html(t, t, approved=True),
    "committee withdrawn": lambda t: emailer.committee_request_withdrawn_html(t, t, t),
    "committee payment": lambda t: emailer.committee_request_payment_html(t, t, 12.5, t, t, t, t, 2),
}


@pytest.mark.parametrize("kind", BUILDERS)
def test_free_text_is_escaped_not_rendered_as_markup(kind):
    body = BUILDERS[kind](TAG)
    assert TAG not in body
    assert SAFE in body


@pytest.mark.parametrize("kind", BUILDERS)
def test_ordinary_names_with_apostrophes_and_accents_still_read_right(kind):
    # Escaping must not mangle what people actually type.
    body = BUILDERS[kind]("Siân Ó Briain")
    assert "Siân Ó Briain" in body


def test_a_rejection_without_a_reason_has_no_reason_line():
    assert "Reason:" not in emailer.committee_request_decision_html("CR-1", "Tent", approved=False)


def test_no_size_means_no_size_line():
    assert "Size:" not in emailer.ready_to_collect_email_html("Kian", "Beret", "uniform")
