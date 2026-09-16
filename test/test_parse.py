"""Parse rules: dehyphenation (D32), math (D33), truncation (D34), and exact-slice spans (D21)."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.ingest.parse import (
    dehyphenate,
    parse_html,
    parse_pdf,
    truncate_at_references,
)

PDF = Path("data/probe/attention.pdf")
HTML = Path("data/probe/attention.html")


# --- D32 ------------------------------------------------------------------

def test_document_evidence_beats_the_wordlist():
    """The joined form appearing elsewhere settles it without any dictionary (69% of real breaks)."""
    text = "evaluating the model. We are evalu￾ating again."
    out, seen = dehyphenate(text)
    assert "evaluating again" in out
    assert seen == 1


def test_a_hyphenated_form_elsewhere_keeps_the_dash():
    text = "source-target attention. The source￾target pair."
    out, _ = dehyphenate(text)
    assert "source-target pair" in out


def test_the_wordlist_settles_what_the_document_cannot():
    out, _ = dehyphenate("under￾standing", wordlist=frozenset({"understanding"}))
    assert out == "understanding"


def test_both_halves_being_words_keeps_the_dash():
    out, _ = dehyphenate("well￾known", wordlist=frozenset({"well", "known"}))
    assert out == "well-known"


def test_concatenation_is_the_last_resort():
    out, _ = dehyphenate("qxz￾wvy")
    assert out == "qxzwvy"


def test_a_line_break_hyphen_is_repaired_too():
    out, seen = dehyphenate("evaluating now. The evalu-\nating case.")
    assert "evaluating case" in out and seen == 1


def test_text_with_no_breaks_is_returned_unchanged():
    assert dehyphenate("nothing to do here") == ("nothing to do here", 0)


# --- D34 ------------------------------------------------------------------

@pytest.mark.parametrize("heading", ["References", "REFERENCES", "7 References", "Bibliography"])
def test_truncation_fires_on_every_heading_spelling(heading):
    text = f"Body text.\n{heading}\n[1] Someone."
    out, cut = truncate_at_references(text)
    assert out == "Body text."
    assert cut is not None


def test_a_document_with_no_references_heading_is_untouched():
    out, cut = truncate_at_references("Body only.")
    assert (out, cut) == ("Body only.", None)


# --- the real corpus ------------------------------------------------------

def test_every_pdf_span_slices_doc_text_exactly():
    doc = parse_pdf(PDF)
    assert doc.spans
    for span in doc.spans:
        assert doc.doc_text[span.char_start : span.char_end] == span.text


def test_the_pdf_carries_no_unicode_noncharacters_after_repair():
    assert "￾" not in parse_pdf(PDF).doc_text


def test_the_pdf_is_truncated_before_the_bibliography():
    doc = parse_pdf(PDF)
    assert len(doc.doc_text) < 35_000
    assert "Attention Is All You Need" not in doc.doc_text[-200:]


def test_pages_are_separated_so_words_do_not_glue_across_them():
    """P0-F13: joining pages with nothing glued the last word of one to the first of the next."""
    doc = parse_pdf(PDF)
    assert "20231 Introduction" not in doc.doc_text


def test_every_html_span_slices_doc_text_exactly():
    doc = parse_html(HTML)
    assert doc.spans
    for span in doc.spans:
        assert doc.doc_text[span.char_start : span.char_end] == span.text


def test_html_keeps_the_latex_and_drops_the_rendered_math():
    """D33: the flattened rendered form is wrong, not merely lossy — `d^{2}` becomes `d 2`."""
    doc = parse_html(HTML)
    assert "\\" in doc.doc_text
    assert "⁡" not in doc.doc_text


# --- the vendored wordlist -------------------------------------------------

def test_the_wordlist_is_vendored_and_versioned():
    """D32: same input, same output on another machine — never /usr/share/dict."""
    from src.ingest.parse import WORDLIST_META, load_wordlist

    words = load_wordlist()
    assert len(words) == WORDLIST_META["entries"]
    assert "understanding" in words and "well" in words
    assert WORDLIST_META["license"] and WORDLIST_META["source"]


def test_the_extractor_version_carries_the_wordlist():
    """The wordlist changes doc_text, so it is answer-affecting and travels with the extractor id."""
    from src.ingest.parse import WORDLIST_META

    doc = parse_pdf(PDF)
    assert doc.extractor_version.startswith("pypdfium2 ")
    assert WORDLIST_META["wordlist_version"] in doc.extractor_version


def test_parse_uses_the_vendored_list_without_being_asked():
    """A caller that forgets the wordlist must not silently get D32 at tiers 1, 2 and 5 only."""
    from src.ingest.parse import load_wordlist

    assert dehyphenate("under￾standing", load_wordlist())[0] == "understanding"
    assert dehyphenate("under￾standing")[0] == "understanding"


# --- D40: running headers and footers -------------------------------------

def test_running_headers_are_stripped():
    """A venue line on every page gets spliced into any sentence crossing a page break (P0-F36)."""
    from src.ingest.parse import strip_running_lines

    pages = [f"CIDR'25, Amsterdam\nbody of page {n}\n{n}" for n in range(1, 7)]
    cleaned, removed = strip_running_lines(pages)
    assert all("CIDR" not in page for page in cleaned)
    assert all(f"body of page {n}" in cleaned[n - 1] for n in range(1, 7))
    assert len(removed) == 12  # header and numbered footer on each of six pages


def test_a_line_appearing_once_is_not_a_running_line():
    """attention.pdf's arXiv stamp is on page 1 only; stripping it would lose real text."""
    from src.ingest.parse import strip_running_lines

    pages = ["arXiv:1706.03762v7\nfirst page body", "second page body", "third page body", "fourth"]
    cleaned, removed = strip_running_lines(pages)
    assert "arXiv:1706.03762v7" in cleaned[0]
    assert removed == []


def test_a_short_document_is_left_alone():
    from src.ingest.parse import strip_running_lines

    pages = ["header\nbody one", "header\nbody two"]
    cleaned, _ = strip_running_lines(pages)
    assert cleaned == pages


def test_the_parse_rules_version_travels_in_the_extractor_version():
    from src.ingest.parse import PARSE_RULES_VERSION

    assert f"+pr{PARSE_RULES_VERSION}" in parse_pdf(PDF).extractor_version


def test_the_corpus_has_no_venue_line_spliced_into_a_sentence():
    doc = parse_pdf(Path("data/probe/palimpzest.pdf"))
    normalized = " ".join(doc.doc_text.split()).lower()
    assert "this method’s applicability is limited in scenarios without clear schemas" in normalized
