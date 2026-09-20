"""Section splitting: per-format, clamped both ways, and stamped (D26).

A bad split and a bad extractor both show up as an elevated reject rate, and `split_strategy` plus
the section count are the only things that separate them. Floor and ceiling come from config with no
default: the ceiling is a fan-out control.
"""

from __future__ import annotations

import logging

from src.hub.models import SpanInput
from src.ingest.parse import NUMBERED_HEADING
from src.ingest.state import Section

logger = logging.getLogger(__name__)


def split(
    doc_text: str,
    spans: list[SpanInput],
    *,
    source_format: str,
    char_floor: int,
    char_ceiling: int,
) -> tuple[list[Section], str]:
    """Return the sections and the strategy that produced them."""
    if source_format == "html" and spans and spans[0].locator_kind == "section":
        sections = [
            Section(idx=i, name=s.locator, char_start=s.char_start, char_end=s.char_end)
            for i, s in enumerate(spans)
        ]
        strategy = "html_elements"
    else:
        sections, strategy = _numbered_headings(doc_text)

    if not sections:
        sections = [Section(idx=0, name="whole document", char_start=0, char_end=len(doc_text))]
        strategy = "whole_document"

    sections = _front_matter(sections, char_floor)
    sections = _merge_small(sections, char_floor)
    sections = _split_large(sections, doc_text, char_ceiling)
    for index, section in enumerate(sections):
        section.idx = index

    logger.info("split into %d sections by %s", len(sections), strategy)
    return sections, strategy


def _numbered_headings(doc_text: str) -> tuple[list[Section], str]:
    """Numbered headings, filtered to a monotonic sequence.

    Unfiltered, the regex found 39 headings in a 7-section paper; the false positives are numeric
    table cells like `88.3 Petrov et al. (2006) [29]` (P-1-F10).
    """
    matches = list(NUMBERED_HEADING.finditer(doc_text))
    if not matches:
        return [], "numbered_headings"

    # Longest run of consecutive numbers, not a run that must start at 1: a paper's "1 Introduction"
    # can sit on the same line as an arXiv stamp and be missed, which would drop every later heading
    # and silently fall back to whole_document.
    # ponytail: O(n^2) over ~40 candidates; a linear scan if a paper ever has hundreds.
    best: list[tuple[int, str]] = []
    for start in range(len(matches)):
        run: list[tuple[int, str]] = []
        expected = int(matches[start].group(1))
        for match in matches[start:]:
            if int(match.group(1)) == expected:
                run.append((match.start(), match.group(0).strip()))
                expected += 1
        if len(run) > len(best):
            best = run
    kept = best

    if len(kept) < 2:
        return [], "numbered_headings"

    sections: list[Section] = []
    for index, (start, name) in enumerate(kept):
        end = kept[index + 1][0] if index + 1 < len(kept) else len(doc_text)
        sections.append(Section(idx=index, name=name, char_start=start, char_end=end))
    return sections, "numbered_headings"


def _front_matter(sections: list[Section], char_floor: int) -> list[Section]:
    """Give the text before the first section a home, so the abstract is extracted (P0-D1).

    Both paths start at their first heading or first `<section>`, which left the title and abstract
    unread on every P0 paper (P0-F57) — the abstract is where a paper states its headline claim. Over
    the floor it becomes section 0; under it, the first section simply starts at 0, because a 40-char
    preamble is not worth a fan-out slot and its own pair of model calls.
    """
    if not sections or sections[0].char_start == 0:
        return sections
    if sections[0].char_start >= char_floor:
        front = Section(idx=0, name="front matter", char_start=0, char_end=sections[0].char_start)
        return [front, *sections]
    sections[0].char_start = 0
    return sections


def _merge_small(sections: list[Section], char_floor: int) -> list[Section]:
    """A section under the floor merges forward, so a bare heading is not its own fan-out unit."""
    merged: list[Section] = []
    for section in sections:
        if merged and section.chars < char_floor:
            previous = merged[-1]
            merged[-1] = Section(
                idx=previous.idx,
                name=previous.name,
                char_start=previous.char_start,
                char_end=section.char_end,
            )
        else:
            merged.append(section)
    return merged


def _split_large(sections: list[Section], doc_text: str, char_ceiling: int) -> list[Section]:
    """A section over the ceiling splits on the nearest paragraph boundary."""
    out: list[Section] = []
    for section in sections:
        start = section.char_start
        part = 1
        while section.char_end - start > char_ceiling:
            window = doc_text[start : start + char_ceiling]
            boundary = window.rfind("\n\n")
            cut = start + (boundary if boundary > char_ceiling // 2 else char_ceiling)
            out.append(Section(idx=0, name=f"{section.name} ({part})", char_start=start, char_end=cut))
            start = cut
            part += 1
        name = section.name if part == 1 else f"{section.name} ({part})"
        out.append(Section(idx=0, name=name, char_start=start, char_end=section.char_end))
    return out
