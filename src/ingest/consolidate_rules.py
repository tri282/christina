"""Tier-1 near-verbatim clustering and the mechanical finding checks (D50, D52). Pure, no I/O."""

from __future__ import annotations

import re

from src.ingest.anchor import normalize_with_map

CONSOLIDATION_RULES_VERSION = "cr2"

#: Trimmed from both ends of a normalized text before tokenizing, mirroring anchor.py's own edge
#: trim so two near-identical sentences that differ only by a trailing period still compare equal.
_EDGE_PUNCTUATION = " \t\n\r.,;:!?\"'()[]{}<>‘’“”–—-"

#: A number token: an integer or decimal, an optional percent sign, an optional x/× multiplier.
#: Applied to already-normalized (NFKC, lowercased, hyphen-folded) text.
_NUMBER = re.compile(r"\d+(?:\.\d+)?%?[x×]?")

#: Vendored per D50: a boolean list, not tuned. Part of `cr1`; any edit is a new rules version.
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
    """The tier-1 number extractor, shared with the D52 number-containment check."""
    return frozenset(_NUMBER.findall(_normalize(text)))


def _markers_in(text: str) -> frozenset[str]:
    # Word-boundary match, not substring: "no" must not fire inside "normalize".
    normalized = _normalize(text)
    return frozenset(
        marker
        for marker in NEGATION_CONTRAST_MARKERS
        if re.search(rf"\b{re.escape(marker)}\b", normalized)
    )


def _is_contiguous_subsequence(a: list[str], b: list[str]) -> bool:
    """Whether token list `a` is equal to, or a contiguous run inside, `b` (order-preserving)."""
    if len(a) > len(b):
        a, b = b, a
    n = len(a)
    if n == 0:
        return False
    return any(b[i : i + n] == a for i in range(len(b) - n + 1))


def near_verbatim(a: str, b: str) -> bool:
    """D50: two claims are near-verbatim iff, after normalization, one's tokens are equal to or a
    contiguous subsequence of the other's, AND the number sets are identical, AND neither carries a
    negation/contrast marker the other lacks. Three booleans, no threshold.
    """
    tokens_a = _normalize(a).split()
    tokens_b = _normalize(b).split()
    if not _is_contiguous_subsequence(tokens_a, tokens_b):
        return False
    if extract_numbers(a) != extract_numbers(b):
        return False
    return _markers_in(a) == _markers_in(b)


def tier1_clusters(texts: list[str]) -> list[list[int]]:
    """Transitive near-verbatim grouping over `texts`, by input index. Deterministic: union-find
    keyed on index order, so equal input always yields equal output. Singletons are not clusters.
    """
    parent = list(range(len(texts)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            if near_verbatim(texts[i], texts[j]):
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(len(texts)):
        groups.setdefault(find(i), []).append(i)
    return [members for root, members in sorted(groups.items()) if len(members) >= 2]


def validate_support(
    claim_indices: list[int], n_claims: int, *, kind: str, canonical_index: int | None
) -> str | None:
    """D52 item 1. Returns a `rejects.kind` reason, or None if the support set resolves."""
    if len(claim_indices) != len(set(claim_indices)) or len(set(claim_indices)) < 2:
        return "unresolved_support"
    if any(not (0 <= i < n_claims) for i in claim_indices):
        return "unresolved_support"
    if kind == "dedupe" and canonical_index not in claim_indices:
        return "unresolved_support"
    return None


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
