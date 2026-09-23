"""The digest's mechanical checks: the first-wins disjointness guard and the D52 number/marker
rules. Pure, no I/O. See docs/04-data-model.md, D60, D61, D63."""

from __future__ import annotations

import re

from src.ingest.anchor import normalize_with_map

CONSOLIDATION_RULES_VERSION = "cr5"

#: D71: a finding whose support exceeds this many claims, after the disjointness guard, is dropped
#: as `oversize_support` rather than persisted — the largest gold idea has 11 members, plus one.
MAX_FINDING_SUPPORT = 12

#: Trimmed from both ends of a normalized text before tokenizing, mirroring anchor.py's own edge
#: trim so two near-identical sentences that differ only by a trailing period still compare equal.
_EDGE_PUNCTUATION = " \t\n\r.,;:!?\"'()[]{}<>‘’“”–—-"

#: A number token: an integer or decimal, an optional percent sign, an optional x/× multiplier.
#: Applied to already-normalized (NFKC, lowercased, hyphen-folded) text.
_NUMBER = re.compile(r"\d+(?:\.\d+)?%?[x×]?")

#: A comma between digit groups ("8,000") is formatting, not two numbers: "8,000" and "8000" must
#: compare equal, or a correct merge is rejected for rewriting a figure.
_DIGIT_GROUP = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")

#: Vendored per D50: a boolean list, not tuned. Part of `cr1`, carried into `cr3` unchanged; any
#: edit is a new rules version.
NEGATION_CONTRAST_MARKERS: frozenset[str] = frozenset(
    {
        "not",
        "no",
        "never",
        "without",
        "cannot",
        "can't",
        "fail",
        "fails",
        "failed",
        "but",
        "however",
        "although",
        "though",
        "whereas",
        "unlike",
        "rather than",
        "despite",
        "except",
        "neither",
        "nor",
        "lack",
        "lacks",
        "lacking",
        "underperform",
        "underperforms",
        "underperforming",
        "diminish",
        "diminishes",
        "diminishing",
    }
)


def _normalize(text: str) -> str:
    normalized, _ = normalize_with_map(text)
    return normalized.strip(_EDGE_PUNCTUATION)


def extract_numbers(text: str) -> frozenset[str]:
    """The number extractor shared by the verbatim-vs-synthesized decision (D58) and the D52
    number-containment check."""
    return frozenset(_NUMBER.findall(_DIGIT_GROUP.sub("", _normalize(text))))


def _markers_in(text: str) -> frozenset[str]:
    # Word-boundary match, not substring: "no" must not fire inside "normalize".
    normalized = _normalize(text)
    return frozenset(
        marker
        for marker in NEGATION_CONTRAST_MARKERS
        if re.search(rf"\b{re.escape(marker)}\b", normalized)
    )


def validate_finding_indices(claim_indices: list[int], n_claims: int) -> str | None:
    """D61: a finding's support is >= 1 distinct, in-range claim index. Kind-specific rules
    (verbatim's canonical, synthesized's floor of 2) are decided after the guard, in
    `src/ingest/consolidate.py`; this is the shape check every finding must pass first."""
    if len(claim_indices) != len(set(claim_indices)) or len(claim_indices) < 1:
        return "unresolved_support"
    if any(not (0 <= i < n_claims) for i in claim_indices):
        return "unresolved_support"
    return None


def disjointness_guard(claim_indices: list[list[int]]) -> tuple[list[list[int]], int]:
    """D63: one claim, one finding, first-wins on listing order.

    `claim_indices` is one list per proposed finding, in the order the model listed them. A claim
    stays with the first finding that lists it and is dropped from every later one. Returns the
    surviving indices per finding (same order, same length) and the total number of (claim, later
    finding) memberships dropped (`overlap_dropped`, D63) — reported, may gate a prompt iteration,
    never gates within this function.
    """
    seen: set[int] = set()
    kept: list[list[int]] = []
    dropped = 0
    for indices in claim_indices:
        survivors = []
        for index in indices:
            if index in seen:
                dropped += 1
                continue
            seen.add(index)
            survivors.append(index)
        kept.append(survivors)
    return kept, dropped


def number_containment_ok(finding_text: str, support_texts: list[str]) -> bool:
    """D52 item 2. Every number token in `finding_text` must occur in the union of support texts."""
    support_numbers: set[str] = set()
    for text in support_texts:
        support_numbers |= extract_numbers(text)
    return extract_numbers(finding_text) <= support_numbers


def polarity_drift(finding_text: str, support_texts: list[str]) -> frozenset[str]:
    """D52: markers in the finding that no support member carries. Report only, never a reject."""
    finding_markers = _markers_in(finding_text)
    if not finding_markers:
        return frozenset()
    covered: set[str] = set()
    for text in support_texts:
        covered |= _markers_in(text)
    return finding_markers - covered
