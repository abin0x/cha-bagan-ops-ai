"""The piece of a text shown beside a passage found in it."""
from __future__ import annotations

from typing import Optional

MARK = "..."
# A run of characters longer than this without white space is not treated as a word:
# it may be cut, and the cut is marked, so one endless token cannot fill the answer.
LONGEST_WORD = 40


def _inside_a_word(text: str, at: int) -> bool:
    return 0 < at < len(text) and not text[at - 1].isspace() and not text[at].isspace()


def _word_start(text: str, at: int) -> Optional[int]:
    """Where the word holding position `at` begins, or None when that is too far back."""
    found = at
    while found > 0 and not text[found - 1].isspace():
        found -= 1
        if at - found > LONGEST_WORD:
            return None
    return found


def _word_end(text: str, at: int) -> Optional[int]:
    found = at
    while found < len(text) and not text[found].isspace():
        found += 1
        if found - at > LONGEST_WORD:
            return None
    return found


def excerpt_around(text: str, start: int, end: int, lead: int = 20, trail: int = 60) -> str:
    """`text[start:end]` with about `lead` characters before it and `trail` after it.

    The piece is made of whole words: a cut that would fall inside a word moves outwards
    to the edge of that word, so the word is kept. An end where text was left out carries
    MARK; an end that reaches the end of the text does not. Line breaks and runs of
    spaces become one space. Only a run longer than LONGEST_WORD is ever cut: around the
    passage it is left out, and inside the passage it is cut at that length.
    """
    size = len(text)
    start, end = max(0, min(start, size)), max(0, min(end, size))
    whole = _word_start(text, start)
    start = max(0, start - LONGEST_WORD) if whole is None else whole
    whole = _word_end(text, end)
    end = min(size, end + LONGEST_WORD) if whole is None else whole

    begin = max(0, start - lead)
    if _inside_a_word(text, begin):
        whole = _word_start(text, begin)
        if whole is not None:
            begin = whole
        else:
            while begin < start and not text[begin].isspace():
                begin += 1
    stop = min(size, end + trail)
    if _inside_a_word(text, stop):
        whole = _word_end(text, stop)
        if whole is not None:
            stop = whole
        else:
            while stop > end and not text[stop - 1].isspace():
                stop -= 1

    body = " ".join(text[begin:stop].split())
    before = MARK + " " if text[:begin].strip() else ""
    after = " " + MARK if text[stop:].strip() else ""
    return f"{before}{body}{after}"
