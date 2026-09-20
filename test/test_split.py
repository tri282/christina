"""Section splitting (D26): strategy stamped, clamped both ways, false positives filtered."""

from __future__ import annotations

from pathlib import Path

from src.hub.models import SpanInput
from src.ingest.parse import parse_pdf
from src.ingest.split import split

FLOOR, CEILING = 500, 12_000


def body(*parts: str) -> str:
    return "\n".join(parts)


def test_numbered_headings_become_sections():
    text = body("1 Introduction", "x" * 900, "2 Background", "y" * 900, "3 Method", "z" * 900)
    sections, strategy = split(text, [], source_format="pdf", char_floor=FLOOR, char_ceiling=CEILING)
    assert strategy == "numbered_headings"
    assert [s.name for s in sections] == ["1 Introduction", "2 Background", "3 Method"]


def test_a_run_may_start_at_any_number():
    """P0-F14: when heading 1 is unmatchable, the run from 2 must still be found.

    A filter anchored at 1 returns nothing here and the whole paper falls back to whole_document —
    which is what happened before the fix. Recovering heading 1 itself is P0-F13's page-separator
    fix, tested in test_parse.py.
    """
    text = body("arXiv:1706.03762v7 [cs.CL] 2 Aug 20231 Introduction", "x" * 900, "2 Background", "y" * 900, "3 Method", "z" * 900)
    sections, strategy = split(text, [], source_format="pdf", char_floor=FLOOR, char_ceiling=CEILING)
    assert strategy == "numbered_headings"
    # The unmatched heading 1 and its body now land in front matter rather than being dropped (P0-D1).
    assert [s.name for s in sections] == ["front matter", "2 Background", "3 Method"]


def test_numeric_table_cells_do_not_become_sections():
    """P-1-F10: unfiltered, the regex found 39 headings in a 7-section paper."""
    text = body("1 Introduction", "x" * 900, "88.3 Petrov Et Al Reported", "y" * 50, "2 Background", "z" * 900)
    sections, _ = split(text, [], source_format="pdf", char_floor=FLOOR, char_ceiling=CEILING)
    assert all("Petrov" not in s.name for s in sections)


def test_a_figure_tick_label_is_not_a_heading():
    doc = ("1. Introduction\n" + "a" * 600 + "\n7\nGeneration Budget\n20\n" + "b" * 600
           + "\n2. Method\n" + "c" * 600)
    sections, _ = split(doc, [], source_format="pdf", char_floor=10, char_ceiling=10_000)
    assert [s.name for s in sections] == ["1. Introduction", "2. Method"]


def test_a_document_with_no_headings_falls_back_to_whole_document():
    sections, strategy = split("no headings here", [], source_format="pdf", char_floor=FLOOR, char_ceiling=CEILING)
    assert strategy == "whole_document"
    assert len(sections) == 1


def test_html_uses_the_extractor_supplied_sections():
    spans = [
        SpanInput("section", "§One", 0, 600, "a" * 600),
        SpanInput("section", "§Two", 600, 1200, "b" * 600),
    ]
    sections, strategy = split("a" * 600 + "b" * 600, spans, source_format="html", char_floor=FLOOR, char_ceiling=CEILING)
    assert strategy == "html_elements"
    assert [s.name for s in sections] == ["§One", "§Two"]


def test_a_section_under_the_floor_merges_forward():
    """A bare heading whose body lives in its subsections is not its own fan-out unit."""
    text = body("1 Introduction", "x" * 900, "2 Results", "3 Conclusion", "z" * 900)
    sections, _ = split(text, [], source_format="pdf", char_floor=FLOOR, char_ceiling=CEILING)
    assert all(s.chars >= FLOOR or s is sections[0] for s in sections)


def test_a_section_over_the_ceiling_splits():
    text = body("1 Introduction", "x" * 30_000, "2 Background", "y" * 900)
    sections, _ = split(text, [], source_format="pdf", char_floor=FLOOR, char_ceiling=CEILING)
    assert all(s.chars <= CEILING for s in sections)
    assert len(sections) > 2


def test_section_indexes_are_contiguous_after_clamping():
    text = body("1 Introduction", "x" * 30_000, "2 Background", "y" * 900)
    sections, _ = split(text, [], source_format="pdf", char_floor=FLOOR, char_ceiling=CEILING)
    assert [s.idx for s in sections] == list(range(len(sections)))


def test_the_real_paper_splits_into_its_top_level_sections():
    """P0-F12: top-level only, so the PDF path is comparable to HTML's top-level sections."""
    doc = parse_pdf(Path("data/probe/attention.pdf"))
    sections, strategy = split(doc.doc_text, doc.spans, source_format="pdf", char_floor=FLOOR, char_ceiling=CEILING)
    assert strategy == "numbered_headings"
    assert [s.name for s in sections] == [
        "front matter", "1 Introduction", "2 Background", "3 Model Architecture",
        "4 Why Self-Attention", "5 Training", "6 Results", "7 Conclusion",
    ]
    # P0-D1: the title and abstract are the front-matter section, and it starts at the document start.
    assert sections[0].char_start == 0
    assert "Abstract" in doc.doc_text[sections[0].char_start : sections[0].char_end]


def test_front_matter_under_the_floor_is_absorbed_rather_than_given_a_slot():
    """A short preamble is not worth a fan-out slot and its own two model calls (P0-D1)."""
    text = body("preamble", "1 Introduction", "x" * 900, "2 Background", "y" * 900)
    sections, _ = split(text, [], source_format="pdf", char_floor=FLOOR, char_ceiling=CEILING)
    assert [s.name for s in sections] == ["1 Introduction", "2 Background"]
    assert sections[0].char_start == 0


def test_front_matter_over_the_floor_becomes_section_zero():
    text = body("t" * 900, "1 Introduction", "x" * 900, "2 Background", "y" * 900)
    sections, _ = split(text, [], source_format="pdf", char_floor=FLOOR, char_ceiling=CEILING)
    assert [s.name for s in sections] == ["front matter", "1 Introduction", "2 Background"]
    # 900 chars plus the newline `body` joins on; front matter ends where the heading starts.
    assert (sections[0].char_start, sections[0].char_end) == (0, 901)
