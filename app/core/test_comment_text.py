"""The rules that decide when two inspection comments are the same one."""

import pytest

from core.comment_text import group_spellings, normalise, same_comment


def test_normalise_ignores_case_punctuation_spacing_and_ampersands():
    assert normalise("  Beret NOT shaped. ") == "beret not shaped"
    assert normalise("not-shaped,  badly") == "not shaped badly"
    assert normalise("Shirt & tie") == normalise("shirt and tie")
    assert normalise("Wispy hair ✂") == "wispy hair"
    assert normalise("Zoë’s beret") == "zoë s beret"
    assert normalise(None) == normalise("") == normalise("...") == ""


@pytest.mark.parametrize("a,b", [
    ("Beret not shaped", "beret not shaped."),
    ("Beret not shaped", "Beret not shapped"),     # an extra letter
    ("Beret not shaped", "Beret not sahped"),      # two letters swapped
    ("Beret not shaped", "Beret nto shaped"),
    ("Not shaped, beret", "beret not shaped"),     # same words, other order
    ("Trousers not pressed properly", "Trousers not presed propely"),  # two slips in a long one
    ("Boot laces", "Boot laces "),
])
def test_typos_and_tidying_are_the_same_comment(a, b):
    assert same_comment(a, b)
    assert same_comment(b, a)


@pytest.mark.parametrize("a,b", [
    ("Hat on", "Hat off"),            # short: no slack at all
    ("Dull", "Dill"),
    ("Shoes dull", "Shoes dirty"),    # different faults that look alike
    ("Tie missing", "Tie loose"),
    ("Shoes polished", "Shoes not polished"),
    ("Collar up", "Collar dirty"),
    ("Uppers", ""),
    ("", ""),
])
def test_different_comments_stay_apart(a, b):
    assert not same_comment(a, b)


def test_groups_lead_with_the_most_used_spelling_and_sum_the_counts():
    got = group_spellings({
        "beret not shaped": 1, "Beret not shaped": 4, "Beret not shapped": 2,
        "Shoes dull": 3, "Shoes dirty": 1,
    })
    assert got == [
        {"text": "Beret not shaped", "count": 7,
         "spellings": ["Beret not shaped", "Beret not shapped", "beret not shaped"]},
        {"text": "Shoes dull", "count": 3, "spellings": ["Shoes dull"]},
        {"text": "Shoes dirty", "count": 1, "spellings": ["Shoes dirty"]},
    ]


def test_grouping_does_not_depend_on_the_order_the_counts_came_in():
    counts = {"Laces undone": 2, "laces undone": 2, "Laces undnoe": 1, "Lace undone": 1}
    reordered = dict(reversed(list(counts.items())))
    assert group_spellings(counts) == group_spellings(reordered)
    # A tie on use goes alphabetically, capital first, so the leader is stable.
    assert group_spellings(counts)[0]["text"] == "Laces undone"


def test_a_chain_of_one_letter_steps_does_not_merge_unlike_comments():
    # "aaaaaa" → "aaaaab" → "aaaabb": each step is one slip, the ends are two.
    # Members only join the leader, so the far end starts its own group.
    got = group_spellings({"aaaaaa": 3, "aaaaab": 2, "aaaabb": 1})
    assert [g["spellings"] for g in got] == [["aaaaaa", "aaaaab"], ["aaaabb"]]


def test_blank_and_padded_texts():
    assert group_spellings({}) == []
    assert group_spellings({"": 2, "   ": 1}) == []
    # The same text with stray spaces is one spelling, not two.
    assert group_spellings({"Uppers": 1, " Uppers ": 2}) == [
        {"text": "Uppers", "count": 3, "spellings": ["Uppers"]},
    ]
