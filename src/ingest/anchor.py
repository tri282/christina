"""Locating a proposed quote in `doc_text`, so the anchor is derived and not asserted.

The model returns text; this module finds where that text actually is and which span contains it. A
quote that cannot be found is rejected. That is the difference between "no span, no row" as a schema
constraint and as a real check: previously the span index was assigned by the caller, so it always
resolved and the reject rate could not fail (P0-F34).

Matching is whitespace-normalized because a PDF line break turns one sentence into two lines, and an
exact substring test fails on text the model quoted correctly. See D41, D90.
"""

from __future__ import annotations

import re
import unicodedata

from src.hub.models import SpanInput

_WHITESPACE = re.compile(r"\s+")

#: Bumped when a rule here changes which quotes locate. Stamped into `extractor_version` beside the
#: parse rules, because it decides which claims reach the spine. a2 = D90's math fold.
ANCHOR_RULES_VERSION = "a2"

#: D90: the PDF extractor breaks lines inside formulas ("√\ndk", "(Q, K, V )"), so a space next to one of
#: these is formatting, not content. Applied to quote and document alike; letters stay separated.
_MATH_SYMBOLS = frozenset("√^=+-*/()[]{}·×∑Σ∏<>≤≥|")

#: Models emit typographic hyphens (U+2011 from gpt-oss) where the PDF has ASCII `-` (P0-F47).
_HYPHENS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2212": "-"})


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Whitespace-collapsed text, plus the original offset of each character kept.

    The map is what lets a match in normalized space become real `doc_text` offsets.
    """
    out: list[str] = []
    offsets: list[int] = []
    previous_was_space = False
    for index, char in enumerate(text):
        # NFKC folds the math italics a PDF uses for variables, ligatures and full-width forms
        # (P0-F56). One source character can expand to several, and every piece maps back to that
        # one original offset, which is what keeps the map usable for real doc_text spans.
        for piece in unicodedata.normalize("NFKC", char).lower().translate(_HYPHENS):
            if piece.isspace():
                if previous_was_space or not out:
                    continue
                out.append(" ")
                offsets.append(index)
                previous_was_space = True
            else:
                out.append(piece)
                offsets.append(index)
                previous_was_space = False
    return "".join(out), offsets


def _fold_math_spaces(text: str, offsets: list[int]) -> tuple[str, list[int]]:
    """Drop a space adjacent to a math symbol, keeping the offset map aligned (D90)."""
    out: list[str] = []
    kept: list[int] = []
    last = len(text) - 1
    for index, char in enumerate(text):
        if char == " " and (
            (index > 0 and text[index - 1] in _MATH_SYMBOLS)
            or (index < last and text[index + 1] in _MATH_SYMBOLS)
        ):
            continue
        out.append(char)
        kept.append(offsets[index])
    return "".join(out), kept


#: Trimmed from both ends of a quote before matching. A model that drops a stray closing paren from
#: `...future work).` is quoting correctly; rejecting it loses a true claim to one character
#: (P0-F35). Interior punctuation is untouched, so this cannot admit a paraphrase.
_EDGE_PUNCTUATION = " \t\n\r.,;:!?\"'()[]{}<>«»\u2018\u2019\u201c\u201d\u2013\u2014-"


def locate(quote: str, haystack: str, haystack_map: list[int], normalized_haystack: str) -> tuple[int, int] | None:
    """Return `(char_start, char_end)` in the original text, or None if the quote is not there."""
    needle, needle_offsets = normalize_with_map(quote)
    needle, _ = _fold_math_spaces(needle, needle_offsets)
    needle = needle.strip(_EDGE_PUNCTUATION)
    if not needle:
        return None
    normalized_haystack, haystack_map = _fold_math_spaces(normalized_haystack, haystack_map)

    # Word boundaries at both ends: `zations can be easily added` is a verbatim substring of
    # `optimizations can be easily added` and is not a quotable citation (P0-F37). Later occurrences
    # are tried, because a legitimate quote may also appear inside a longer word elsewhere.
    position = normalized_haystack.find(needle)
    while position != -1:
        before = normalized_haystack[position - 1] if position > 0 else " "
        after_index = position + len(needle)
        after = normalized_haystack[after_index] if after_index < len(normalized_haystack) else " "
        if not before.isalnum() and not after.isalnum():
            start = haystack_map[position]
            last = haystack_map[after_index - 1]
            return start, last + 1
        position = normalized_haystack.find(needle, position + 1)
    return None


def span_containing(spans: list[SpanInput], start: int, end: int) -> int | None:
    """Index of the span that holds all of `[start, end)`, or None.

    Whole containment only. Anchoring a quote to the span it merely *starts* in produces a citation
    that does not contain the sentence it cites, which is the defect this module exists to remove —
    and `validate` would reject it a step later anyway. A sentence crossing a page boundary is
    rejected as unresolvable and counted, which is a true statement about the extraction.
    """
    for index, span in enumerate(spans):
        if span.char_start <= start and end <= span.char_end:
            return index
    return None
