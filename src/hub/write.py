"""The only module that writes the hub spine.

Holds WRITE for the whole system (docs/03-security-model.md §V): `src/consult/` must contain no
import path reaching this module. One transaction per paper, opened IMMEDIATE because a deferred
read-then-write transaction fails instantly with SQLITE_BUSY and never consults busy_timeout
(P0-F5). Callers pass a connection; this module never opens one.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime

from src.hub.models import FindingInput, IngestRecord, KeystoneViolation

logger = logging.getLogger(__name__)


def _last_id(cur: sqlite3.Cursor) -> int:
    if cur.lastrowid is None:
        raise RuntimeError("insert reported no rowid")
    return cur.lastrowid


def _check_keystone(record: IngestRecord) -> None:
    doc = record.doc_text.text
    for i, span in enumerate(record.spans):
        if doc[span.char_start : span.char_end] != span.text:
            raise KeystoneViolation(
                f"span {i} ({span.locator_kind} {span.locator}) does not slice doc_text"
            )

    # A row's own extent must sit inside the span it cites. Without this, a page-sized span makes
    # "the cited span contains the assertion" true by construction (P1-F7).
    rows: list[tuple[str, int | None, int | None, int]] = [
        *(("claim", c.char_start, c.char_end, c.span_index) for c in record.claims),
        *(("method", m.char_start, m.char_end, m.span_index) for m in record.methods),
        *(("mention", n.char_start, n.char_end, n.span_index) for n in record.mentions),
    ]
    for kind, start, end, span_index in rows:
        if start is None or end is None:
            continue
        span = record.spans[span_index]
        if start < span.char_start or end > span.char_end:
            raise KeystoneViolation(
                f"{kind} extent [{start}, {end}) is not inside its span [{span.char_start}, {span.char_end})"
            )


def _check_screen(record: IngestRecord, run_id: str | None) -> None:
    if record.screen is None:
        raise ValueError("no screen result for this paper: persist refuses an unscreened record (D187)")
    if run_id is None:
        raise ValueError("run_id is required to persist a screen result (span_screen.run_id)")


def persist(
    conn: sqlite3.Connection,
    record: IngestRecord,
    *,
    replace: bool = False,
    findings: list[FindingInput] | None = None,
    run_id: str | None = None,
    new_entities_out: list[int] | None = None,
) -> int:
    """Write one paper and its spine in a single transaction. Returns the new paper id.

    `replace` deletes any existing paper with the same sha256 first; the cascade takes the spine and,
    through the FTS triggers, the search rows with it.

    `findings` are consolidation output for this same ingest. Insert-only: a finding whose support does not resolve is a `rejects` row, never
    a partial insert (D46, D52). `run_id` is required: it stamps `finding.run_id`,
    `rejects.run_id`, `span_screen.run_id` and `paper_hold.run_id`.

    `record.screen` is required (D187): its rows and the paper's hold, if any, land in this same
    transaction, so a paper is never retrievable before its screen result exists.

    `new_entities_out`, if given, receives one value: the exact count of `entity` rows this call
    created (D126). Captured inside this transaction, so it is exact, unlike a snapshot re-read
    afterwards (`entity` carries no paper/run column to query it back by, F16).
    """
    _check_keystone(record)
    _check_screen(record, run_id)
    assert record.screen is not None and run_id is not None

    conn.execute("BEGIN IMMEDIATE")
    try:
        if replace:
            conn.execute("DELETE FROM paper WHERE sha256 = ?", (record.paper.sha256,))

        paper = record.paper
        now = datetime.now(UTC).isoformat(timespec="seconds")
        cur = conn.execute(
            "INSERT INTO paper (source, source_id, source_format, title, year, sha256, ingested_at, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                paper.source,
                paper.source_id,
                paper.source_format,
                paper.title,
                paper.year,
                paper.sha256,
                now,
                paper.status,
            ),
        )
        paper_id = _last_id(cur)

        doc = record.doc_text
        conn.execute(
            "INSERT INTO doc_text (paper_id, text, extractor, extractor_version, chars) VALUES (?, ?, ?, ?, ?)",
            (paper_id, doc.text, doc.extractor, doc.extractor_version, len(doc.text)),
        )

        span_ids: list[int] = []
        for span in record.spans:
            cur = conn.execute(
                "INSERT INTO span (paper_id, locator_kind, locator, char_start, char_end, text) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (paper_id, span.locator_kind, span.locator, span.char_start, span.char_end, span.text),
            )
            span_ids.append(_last_id(cur))

        claim_ids: list[int] = []
        for claim in record.claims:
            cur = conn.execute(
                "INSERT INTO claim (paper_id, text, kind, span_id, char_start, char_end) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (paper_id, claim.text, claim.kind, span_ids[claim.span_index],
                 claim.char_start, claim.char_end),
            )
            claim_ids.append(_last_id(cur))

        if findings:
            if run_id is None:
                raise ValueError("run_id is required to persist findings")
            _write_findings(conn, paper_id, run_id, claim_ids, findings, now)

        for method in record.methods:
            conn.execute(
                "INSERT INTO method (paper_id, name, description, span_id, char_start, char_end) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (paper_id, method.name, method.description, span_ids[method.span_index],
                 method.char_start, method.char_end),
            )

        new_entity_count = 0
        for mention in record.mentions:
            entity_id, created = _upsert_entity(conn, mention.canonical_name, mention.entity_kind)
            new_entity_count += int(created)
            conn.execute(
                "INSERT OR IGNORE INTO mention (entity_id, paper_id, span_id, surface, "
                "char_start, char_end) VALUES (?, ?, ?, ?, ?, ?)",
                (entity_id, paper_id, span_ids[mention.span_index], mention.surface,
                 mention.char_start, mention.char_end),
            )

        for prose in record.prose:
            conn.execute(
                "INSERT INTO prose (paper_id, section, markdown) VALUES (?, ?, ?)",
                (paper_id, prose.section, prose.markdown),
            )

        conn.executemany(
            "INSERT INTO span_screen (span_id, run_id, stage, model, question_version, p, outcome, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (span_ids[r.span_index], run_id, r.stage, r.model, r.question_version, r.p, r.outcome, now)
                for r in record.screen.rows
            ],
        )
        if record.screen.hold_reason is not None:
            conn.execute(
                "INSERT INTO paper_hold (paper_id, paper_sha256, run_id, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                (paper_id, paper.sha256, run_id, record.screen.hold_reason, now),
            )

        conn.commit()
    except BaseException:
        conn.rollback()
        raise

    logger.info(
        "persisted paper %s: %d spans, %d claims, %d methods, %d mentions, %d prose",
        paper_id,
        len(record.spans),
        len(record.claims),
        len(record.methods),
        len(record.mentions),
        len(record.prose),
    )
    if new_entities_out is not None:
        new_entities_out.append(new_entity_count)
    return paper_id


def _resolve_finding(conn: sqlite3.Connection, finding: FindingInput, claim_ids: list[int]) -> str | None:
    """Return a `rejects.kind` reason, or None if the finding resolves (D46, D61, D63).

    Mirrors `src/ingest/consolidate_rules.validate_finding_indices`: `src/hub/` imports nothing
    outside itself. `kind`-specific checks live only here — the guard upstream decides overlap, not
    verbatim/synthesized shape.
    """
    indices = finding.claim_indices
    if len(indices) != len(set(indices)) or len(indices) < 1:
        return "unresolved_support"
    if any(not (0 <= i < len(claim_ids)) for i in indices):
        return "unresolved_support"

    if finding.kind == "verbatim":
        if finding.canonical_claim_index is None or finding.canonical_claim_index not in indices:
            return "unresolved_support"
        canonical_text = conn.execute(
            "SELECT text FROM claim WHERE id = ?", (claim_ids[finding.canonical_claim_index],)
        ).fetchone()["text"]
        if finding.text != canonical_text:
            return "verbatim_mismatch"
        return None
    if finding.kind == "synthesized":
        if len(indices) < 2 or finding.canonical_claim_index is not None:
            return "unresolved_support"
        return None
    return "unresolved_support"


def _write_findings(
    conn: sqlite3.Connection,
    paper_id: int,
    run_id: str,
    claim_ids: list[int],
    findings: list[FindingInput],
    created_at: str,
) -> None:
    """INSERT-only. A finding that does not resolve becomes a `rejects` row instead."""
    for finding in findings:
        reason = _resolve_finding(conn, finding, claim_ids)
        if reason is not None:
            conn.execute(
                "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
                "VALUES (?, ?, 'persist', ?, ?, ?, ?)",
                (
                    paper_id,
                    run_id,
                    reason,
                    json.dumps({"text": finding.text, "claim_indices": finding.claim_indices}),
                    reason,
                    created_at,
                ),
            )
            continue

        canonical_id = (
            claim_ids[finding.canonical_claim_index]
            if finding.canonical_claim_index is not None
            else None
        )
        cur = conn.execute(
            "INSERT INTO finding (paper_id, text, title, kind, role, rules_version, run_id, canonical_claim_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (paper_id, finding.text, finding.title, finding.kind, finding.role, finding.rules_version, run_id, canonical_id),
        )
        finding_id = _last_id(cur)
        conn.executemany(
            "INSERT INTO finding_claim (finding_id, claim_id) VALUES (?, ?)",
            [(finding_id, claim_ids[i]) for i in sorted(set(finding.claim_indices))],
        )


def replace_findings(
    conn: sqlite3.Connection,
    paper_id: int,
    run_id: str,
    claim_ids: list[int],
    findings: list[FindingInput],
) -> None:
    """Consolidate-entry replace branch (D47 B): wholesale swap of one paper's findings.

    One transaction, touches only `finding`/`finding_claim`/`rejects` — no spine table. `claim_ids`
    is that paper's claim ids, in the order `findings`' local indices address (the order the
    consolidate node showed the model, i.e. `claim.id ORDER BY id` for a persisted paper).
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM finding WHERE paper_id = ?", (paper_id,))
        now = datetime.now(UTC).isoformat(timespec="seconds")
        _write_findings(conn, paper_id, run_id, claim_ids, findings, now)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _upsert_entity(conn: sqlite3.Connection, canonical_name: str, kind: str) -> tuple[int, bool]:
    """Converge on one entity row rather than race two ingests proposing the same canonical (D7).

    Returns `(id, created)`; `created` is exact (the insert's own `rowcount`), the only way D126's
    audit can count new entities without a heuristic re-read of the hub afterwards."""
    cur = conn.execute(
        "INSERT INTO entity (canonical_name, kind) VALUES (?, ?) ON CONFLICT DO NOTHING",
        (canonical_name, kind),
    )
    created = cur.rowcount == 1
    row = conn.execute(
        "SELECT id FROM entity WHERE canonical_name = ? AND kind = ?", (canonical_name, kind)
    ).fetchone()
    return int(row["id"]), created


def delete_paper(conn: sqlite3.Connection, sha256: str) -> bool:
    """Delete one paper and everything anchored to it. Returns whether a row was removed."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute("DELETE FROM paper WHERE sha256 = ?", (sha256,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return cur.rowcount > 0
