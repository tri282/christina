"""Locating a proposed quote in `doc_text`, so the anchor is derived and not asserted.

The model returns text; this module finds where that text actually is and which span contains it. A
quote that cannot be found is rejected. That is the difference between "no span, no row" as a schema
constraint and as a real check: previously the span index was assigned by the caller, so it always
resolved and the reject rate could not fail (P0-F34).

Matching is whitespace-normalized because a PDF line break turns one sentence into two lines, and an
exact substring test fails on text the model quoted correctly.
"""

from __future__ import annotations

import re
import unicodedata

from src.hub.models import SpanInput

_WHITESPACE = re.compile(r"\s+")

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


#: Trimmed from both ends of a quote before matching. A model that drops a stray closing paren from
#: `...future work).` is quoting correctly; rejecting it loses a true claim to one character
#: (P0-F35). Interior punctuation is untouched, so this cannot admit a paraphrase.
_EDGE_PUNCTUATION = " \t\n\r.,;:!?\"'()[]{}<>«»\u2018\u2019\u201c\u201d\u2013\u2014-"


def locate(quote: str, haystack: str, haystack_map: list[int], normalized_haystack: str) -> tuple[int, int] | None:
    """Return `(char_start, char_end)` in the original text, or None if the quote is not there."""
    needle, _ = normalize_with_map(quote)
    needle = needle.strip(_EDGE_PUNCTUATION)
    if not needle:
        return None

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
