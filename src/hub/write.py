"""The only module that writes the hub spine.

Holds WRITE for the whole system (docs/03-security-model.md §V): `src/consult/` must contain no
import path reaching this module. One transaction per paper, opened IMMEDIATE because a deferred
read-then-write transaction fails instantly with SQLITE_BUSY and never consults busy_timeout
(P0-F5). Callers pass a connection; this module never opens one.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime

from src.hub.models import IngestRecord, KeystoneViolation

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


def persist(conn: sqlite3.Connection, record: IngestRecord, *, replace: bool = False) -> int:
    """Write one paper and its spine in a single transaction. Returns the new paper id.

    `replace` deletes any existing paper with the same sha256 first; the cascade takes the spine and,
    through the FTS triggers, the search rows with it.
    """
    _check_keystone(record)

    conn.execute("BEGIN IMMEDIATE")
    try:
        if replace:
            conn.execute("DELETE FROM paper WHERE sha256 = ?", (record.paper.sha256,))

        paper = record.paper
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
                datetime.now(UTC).isoformat(timespec="seconds"),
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

        for claim in record.claims:
            conn.execute(
                "INSERT INTO claim (paper_id, text, kind, span_id, char_start, char_end) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (paper_id, claim.text, claim.kind, span_ids[claim.span_index],
                 claim.char_start, claim.char_end),
            )

        for method in record.methods:
            conn.execute(
                "INSERT INTO method (paper_id, name, description, span_id, char_start, char_end) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (paper_id, method.name, method.description, span_ids[method.span_index],
                 method.char_start, method.char_end),
            )

        for mention in record.mentions:
            entity_id = _upsert_entity(conn, mention.canonical_name, mention.entity_kind)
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
    return paper_id


def _upsert_entity(conn: sqlite3.Connection, canonical_name: str, kind: str) -> int:
    """Converge on one entity row rather than race two ingests proposing the same canonical (D7)."""
    conn.execute(
        "INSERT INTO entity (canonical_name, kind) VALUES (?, ?) ON CONFLICT DO NOTHING",
        (canonical_name, kind),
    )
    row = conn.execute(
        "SELECT id FROM entity WHERE canonical_name = ? AND kind = ?", (canonical_name, kind)
    ).fetchone()
    return int(row["id"])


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
