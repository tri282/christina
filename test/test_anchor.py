"""D90: a space beside a math symbol is formatting; letters are never joined."""

from __future__ import annotations

from src.ingest.anchor import locate, normalize_with_map


def _find(quote: str, doc: str) -> str | None:
    normalized, offsets = normalize_with_map(doc)
    found = locate(quote, doc, offsets, normalized)
    return doc[found[0]:found[1]] if found else None


def test_a_formula_broken_across_lines_by_the_pdf_still_anchors():
    doc = "We compute the dot products of the\nquery with all keys, divide each by √\ndk, and apply a softmax."
    quote = "We compute the dot products of the query with all keys, divide each by √dk, and apply a softmax"
    assert _find(quote, doc) == doc[: doc.index(" softmax") + len(" softmax")]


def test_a_space_before_a_closing_paren_is_formatting():
    doc = "Attention(Q, K, V ) is computed per head."
    assert _find("Attention(Q, K, V) is computed per head", doc) is not None


def test_words_are_never_joined_by_the_fold():
    assert _find("thepaper", "We read the paper twice.") is None
    assert _find("the paper", "We read thepaper twice.") is None


def test_the_anchored_slice_is_still_an_exact_substring_of_the_document():
    doc = "lrate = d\n−0.5\nmodel · min(step_num, 4000)"
    sliced = _find("lrate = d−0.5 model · min(step_num, 4000)", doc)
    assert sliced is not None and sliced in doc
