"""Telling inspection comments apart from typos of each other.

The marking sheet's quick-pick list is built from every comment ever typed,
so "Beret not shaped", "beret not shaped." and "Beret not shapped" used to be
three entries. These rules decide, without any AI, when two comments are the
same one: the same words once case, punctuation and spacing are ignored, or
the same words in another order, or a slip of a key or two apart.

The site has the same rules in ``lib/comment-text.ts`` so a comment typed on
tonight's sheet groups the same way before the sheet is sent: change both.
"""

import re
import unicodedata

# Anything that isn't a letter or digit separates words, so "not-shaped",
# "not shaped," and "not  shaped" are the same.
_NON_WORD = re.compile(r"[^\w]+|_+")


def normalise(text: str | None) -> str:
    """Lower-case words separated by single spaces; '&' reads as 'and'."""
    t = unicodedata.normalize("NFKC", text or "").casefold().replace("&", " and ")
    return " ".join(_NON_WORD.sub(" ", t).split())


def _distance(a: str, b: str, limit: int) -> int:
    """Edit distance counting a swap of two neighbouring letters as one slip
    (optimal string alignment). Stops early once past ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > limit:
            return limit + 1
        prev2, prev = prev, cur
    return prev[-1]


def _allowed_slips(a: str, b: str) -> int:
    # Short comments get no slack: "hat on" and "hat off" are different faults.
    # One slip from 6 letters, two from 14.
    shortest = min(len(a), len(b))
    return 2 if shortest >= 14 else 1 if shortest >= 6 else 0


def same_comment(a: str, b: str) -> bool:
    """Whether two comments are the same one, by the rules above."""
    na, nb = normalise(a), normalise(b)
    if not na or not nb:
        return False
    if na == nb or sorted(na.split()) == sorted(nb.split()):
        return True
    slips = _allowed_slips(na, nb)
    return slips > 0 and _distance(na, nb, slips) <= slips


def group_spellings(counts: dict[str, int]) -> list[dict]:
    """Group the spellings of one region's faults (or positives).

    ``counts`` maps each text as typed to how often it was used. Returns one
    group per comment, most used first: ``{"text", "count", "spellings"}``,
    where ``text`` is the most used spelling and ``spellings`` every text in
    the group, most used first.

    Deterministic: spellings are taken most used first (ties alphabetically)
    and each joins the first group whose leading spelling it matches, so the
    same counts always give the same groups. Matching the leader only, not
    every member, stops a chain of one-letter steps merging unlike comments.
    """
    ordered = sorted(
        ((t.strip(), n) for t, n in counts.items() if t and t.strip()),
        key=lambda tn: (-tn[1], tn[0].casefold(), tn[0]),
    )
    merged: dict[str, int] = {}
    for text, n in ordered:  # the same text with stray spaces counts once
        merged[text] = merged.get(text, 0) + n
    groups: list[dict] = []
    for text, n in sorted(merged.items(), key=lambda tn: (-tn[1], tn[0].casefold(), tn[0])):
        home = next((g for g in groups if same_comment(g["text"], text)), None)
        if home:
            home["count"] += n
            home["spellings"].append(text)
        else:
            groups.append({"text": text, "count": n, "spellings": [text]})
    groups.sort(key=lambda g: (-g["count"], g["text"].casefold()))
    return groups
