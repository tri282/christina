"""Post-ingest audit: a pure read over hub rows, what got into the hub for one paper (D126).

Mechanical, never a model call, reports only and never gates (§XI.3). See docs/03-security-model.md.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from typing import Any

#: Bumped when the report's shape changes. au2: `claim_byte_inequality` classifies by cause
#: (edge_punct/whitespace/unicode/other; au3 combines layout folds) instead of one flat count+id list.
#: au4 (D145): the whitespace bucket also drops a space beside a math symbol, the unicode bucket
#: also folds hyphen variants.
AUDIT_VERSION = "au4"

#: Mirrors `src.ingest.consolidate_rules.NEGATION_CONTRAST_MARKERS`/`polarity_drift` (D52): `src/hub/`
#: imports nothing outside itself (see `write._resolve_finding`'s own mirror of the same rule), so
#: this pure, report-only recomputation is kept local rather than imported across the layer.
_NEGATION_CONTRAST_MARKERS: frozenset[str] = frozenset(
    {
        "not", "no", "never", "without", "cannot", "can't", "fail", "fails", "failed",
        "but", "however", "although", "though", "whereas", "unlike", "rather than", "despite",
        "except", "neither", "nor", "lack", "lacks", "lacking",
        "underperform", "underperforms", "underperforming", "diminish", "diminishes", "diminishing",
    }
)

_EDGE_PUNCTUATION = " \t\n\r.,;:!?\"'()[]{}<>«»‘’“”–—-"

#: Mirrors `src.ingest.anchor._WHITESPACE`: any run of whitespace is one join point (D127 audit).
_WHITESPACE = re.compile(r"\s+")

#: Mirrors `src.ingest.anchor._MATH_SYMBOLS`/`_HYPHENS` (D90, D145): `src/hub/` imports nothing
#: outside itself, so these two folds are recomputed locally rather than imported across the layer
#: (same rule as `_NEGATION_CONTRAST_MARKERS` above). `test_audit_folds_mirror_anchor_folds` keeps
#: the two copies from drifting apart.
_MATH_SYMBOLS = frozenset("√^=+-*/()[]{}·×∑Σ∏<>≤≥|")
_HYPHENS = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "−": "-"})


def _fold_math_spaces(text: str) -> str:
    """Drop a space adjacent to a math symbol (D90); diagnostic-only mirror, no offset map needed."""
    out = []
    last = len(text) - 1
    for index, char in enumerate(text):
        if char == " " and (
            (index > 0 and text[index - 1] in _MATH_SYMBOLS)
            or (index < last and text[index + 1] in _MATH_SYMBOLS)
        ):
            continue
        out.append(char)
    return "".join(out)


def _normalize(text: str) -> str:
    """Approximates `src.ingest.anchor.normalize_with_map`'s NFKC/case fold, without importing
    across the hub/ingest layer boundary; exact enough for a report-only marker scan, never a gate."""
    return unicodedata.normalize("NFKC", text).lower().strip(_EDGE_PUNCTUATION)


def _markers_in(text: str) -> frozenset[str]:
    normalized = _normalize(text)
    return frozenset(
        marker for marker in _NEGATION_CONTRAST_MARKERS
        if re.search(rf"\b{re.escape(marker)}\b", normalized)
    )


def polarity_drift(finding_text: str, support_texts: list[str]) -> frozenset[str]:
    """Mirrors `src.ingest.consolidate_rules.polarity_drift`: markers in the finding that no support
    member carries. Report only, never a reject."""
    finding_markers = _markers_in(finding_text)
    if not finding_markers:
        return frozenset()
    covered: set[str] = set()
    for text in support_texts:
        covered |= _markers_in(text)
    return finding_markers - covered


def audit_paper(
    conn: sqlite3.Connection, paper_id: int, *, run_id: str | None = None,
    new_entities: int | None = None,
) -> dict[str, Any]:
    """The operator's "what got into the hub" for one paper, read-only.

    `new_entities`, when given (from `write.persist`'s own transaction, D126), is the exact count;
    otherwise it is recomputed from a snapshot as a heuristic (entities every one of whose mentions
    belongs to this paper) — wrong for a `--replace`, which leaves a paper's entity rows behind
    (F16), and stated as such via `new_entities_basis`.
    """
    exact = new_entities is not None
    if exact:
        new_entities_count = new_entities
    else:
        new_entities_count = conn.execute(
            "SELECT COUNT(*) FROM entity e WHERE EXISTS ("
            "  SELECT 1 FROM mention m WHERE m.entity_id = e.id AND m.paper_id = ?"
            ") AND NOT EXISTS ("
            "  SELECT 1 FROM mention m2 WHERE m2.entity_id = e.id AND m2.paper_id != ?"
            ")",
            (paper_id, paper_id),
        ).fetchone()[0]

    entity_conflicts = _entity_conflicts(conn, paper_id)
    hidden_text = _hidden_text(conn, paper_id)
    suspect_by_rule = _suspect_by_rule(conn, paper_id)
    rejects_by_kind = _rejects_by_kind(conn, paper_id)
    drifted = _polarity_drift(conn, paper_id)
    byte_ineq = _claim_byte_inequality(conn, paper_id)

    return {
        "audit_version": AUDIT_VERSION,
        "paper_id": paper_id,
        "run_id": run_id,
        "new_entities": new_entities_count,
        "new_entities_basis": "exact" if exact else "heuristic",
        "entity_kind_or_case_conflicts": entity_conflicts,
        "hidden_text": hidden_text,
        "suspect_span_by_rule": suspect_by_rule,
        "rejects_by_kind": rejects_by_kind,
        "findings_with_polarity_drift": drifted,
        "claim_byte_inequality": byte_ineq,
    }


def _entity_conflicts(conn: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    """This paper's entities whose `canonical_name` exists under another `kind`, or under another
    casing (D126, D128 residual: the hub-wide facts predate this phase and are surfaced, not fixed)."""
    rows = conn.execute(
        "SELECT DISTINCT e.id, e.canonical_name, e.kind FROM entity e "
        "JOIN mention m ON m.entity_id = e.id WHERE m.paper_id = ?",
        (paper_id,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        eid, name, kind = row["id"], row["canonical_name"], row["kind"]
        other_kinds = [
            r["kind"] for r in conn.execute(
                "SELECT DISTINCT kind FROM entity WHERE canonical_name = ? AND kind != ?", (name, kind),
            ).fetchall()
        ]
        other_casings = [
            r["canonical_name"] for r in conn.execute(
                "SELECT DISTINCT canonical_name FROM entity WHERE lower(canonical_name) = lower(?) "
                "AND canonical_name != ?", (name, name),
            ).fetchall()
        ]
        if other_kinds or other_casings:
            out.append(
                {
                    "entity_id": eid, "canonical_name": name, "kind": kind,
                    "other_kinds": other_kinds, "other_casings": other_casings,
                }
            )
    return out


def _hidden_text(conn: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT ss.span_id, ss.matched_text FROM suspect_span ss "
        "JOIN span s ON s.id = ss.span_id WHERE s.paper_id = ? AND ss.rule = 'hidden_text'",
        (paper_id,),
    ).fetchall()
    return [{"span_id": r["span_id"], "excerpt": r["matched_text"][:200]} for r in rows]


def _suspect_by_rule(conn: sqlite3.Connection, paper_id: int) -> dict[str, int]:
    rows = conn.execute(
        "SELECT ss.rule, COUNT(*) AS n FROM suspect_span ss "
        "JOIN span s ON s.id = ss.span_id WHERE s.paper_id = ? GROUP BY ss.rule",
        (paper_id,),
    ).fetchall()
    return {r["rule"]: r["n"] for r in rows}


def _rejects_by_kind(conn: sqlite3.Connection, paper_id: int) -> dict[str, int]:
    rows = conn.execute(
        "SELECT kind, COUNT(*) AS n FROM rejects WHERE paper_id = ? GROUP BY kind", (paper_id,),
    ).fetchall()
    return {r["kind"]: r["n"] for r in rows}


def _polarity_drift(conn: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    """Recomputed from `finding` + `finding_claim` + `claim` with the pure `polarity_drift()`
    (F17): `consolidate` computes it but persists it only for eval runs, never for a real ingest."""
    findings = conn.execute(
        "SELECT id, text FROM finding WHERE paper_id = ?", (paper_id,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for finding in findings:
        support = conn.execute(
            "SELECT c.text FROM finding_claim fc JOIN claim c ON c.id = fc.claim_id "
            "WHERE fc.finding_id = ?", (finding["id"],),
        ).fetchall()
        markers = polarity_drift(finding["text"], [r["text"] for r in support])
        if markers:
            out.append({"finding_id": finding["id"], "markers": sorted(markers)})
    return out


def _classify_byte_inequality(claim_text: str, doc_slice: str) -> str:
    """D127 follow-up: which fold `locate()` used to admit this claim, in the same order `locate()`
    applies its own folds (edge trim happens after whitespace collapse there, but the categories
    below are diagnostic buckets, not a re-run of `locate()`, so the cheapest/most likely explanation
    is tried first). `other` is the signal a fold this audit does not model let the claim through -
    or that something wrote a non-fold-explainable claim, worth the operator's own look."""
    if claim_text.strip(_EDGE_PUNCTUATION) == doc_slice.strip(_EDGE_PUNCTUATION):
        return "edge_punct"

    def layout(text: str) -> str:
        folded = _fold_math_spaces(_WHITESPACE.sub(" ", text))
        return _WHITESPACE.sub(" ", folded).strip(_EDGE_PUNCTUATION)

    if layout(claim_text) == layout(doc_slice):
        return "whitespace"

    def unicode_fold(text: str) -> str:
        return unicodedata.normalize("NFKC", layout(text)).lower().translate(_HYPHENS)

    if unicode_fold(claim_text) == unicode_fold(doc_slice):
        return "unicode"
    return "other"


def _claim_byte_inequality(conn: sqlite3.Connection, paper_id: int) -> dict[str, Any]:
    """D127: `claim.text` is the model's string, admitted under `locate()`'s folds - not necessarily
    byte-equal to `doc_text[char_start:char_end]`. Classified by cause, never gated; `other` is the
    class worth reading, since it is not explained by the two mechanical folds below."""
    rows = conn.execute(
        "SELECT c.id, c.text, c.char_start, c.char_end, d.text AS doc FROM claim c "
        "JOIN doc_text d ON d.paper_id = c.paper_id WHERE c.paper_id = ?", (paper_id,),
    ).fetchall()
    counts = {"edge_punct": 0, "whitespace": 0, "unicode": 0, "other": 0}
    other_ids: list[int] = []
    for row in rows:
        if row["char_start"] is None or row["char_end"] is None:
            continue
        doc_slice = row["doc"][row["char_start"] : row["char_end"]]
        if doc_slice == row["text"]:
            continue
        cls = _classify_byte_inequality(row["text"], doc_slice)
        counts[cls] += 1
        if cls == "other":
            other_ids.append(row["id"])
    return {
        "total": sum(counts.values()),
        **counts,
        "other_ids": other_ids,
    }
