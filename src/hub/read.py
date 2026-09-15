"""Read side of the hub, including the span resolver every citation verifies through.

No writes reachable from here. See docs/04-data-model.md.
"""

from __future__ import annotations

import sqlite3

from src.hub.models import Claim, KeystoneViolation, Paper, Span


def resolve_span(conn: sqlite3.Connection, span_id: int) -> str:
    """Return the span's text sliced live out of `doc_text`, asserting it equals the stored text.

    The one primitive everything downstream rests on (D21): a citation is verified here, never
    against a re-parse of the source file.
    """
    row = conn.execute(
        "SELECT s.char_start, s.char_end, s.text, d.text AS doc "
        "FROM span s JOIN doc_text d ON d.paper_id = s.paper_id WHERE s.id = ?",
        (span_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"no span {span_id}")

    sliced = row["doc"][row["char_start"] : row["char_end"]]
    if sliced != row["text"]:
        raise KeystoneViolation(f"span {span_id} no longer slices its doc_text")
    return sliced


def get_paper(conn: sqlite3.Connection, paper_id: int) -> Paper | None:
    row = conn.execute("SELECT * FROM paper WHERE id = ?", (paper_id,)).fetchone()
    return _paper(row) if row else None


def get_paper_by_sha256(conn: sqlite3.Connection, sha256: str) -> Paper | None:
    row = conn.execute("SELECT * FROM paper WHERE sha256 = ?", (sha256,)).fetchone()
    return _paper(row) if row else None


def get_spans(conn: sqlite3.Connection, paper_id: int) -> list[Span]:
    rows = conn.execute(
        "SELECT * FROM span WHERE paper_id = ? ORDER BY char_start", (paper_id,)
    ).fetchall()
    return [
        Span(
            id=r["id"],
            paper_id=r["paper_id"],
            locator_kind=r["locator_kind"],
            locator=r["locator"],
            char_start=r["char_start"],
            char_end=r["char_end"],
            text=r["text"],
        )
        for r in rows
    ]


def get_claims(conn: sqlite3.Connection, paper_id: int) -> list[Claim]:
    rows = conn.execute("SELECT * FROM claim WHERE paper_id = ? ORDER BY id", (paper_id,)).fetchall()
    return [
        Claim(id=r["id"], paper_id=r["paper_id"], text=r["text"], kind=r["kind"], span_id=r["span_id"])
        for r in rows
    ]


def get_doc_text(conn: sqlite3.Connection, paper_id: int) -> str | None:
    row = conn.execute("SELECT text FROM doc_text WHERE paper_id = ?", (paper_id,)).fetchone()
    return row["text"] if row else None


def verify_hub(conn: sqlite3.Connection) -> list[str]:
    """Return every integrity problem found, empty when the hub is sound.

    Called by the tests and by P0's C5 gate. Covers the full keystone equality, which no schema
    CHECK can express, and the FTS row counts, which would catch a delete path the triggers missed.
    """
    problems: list[str] = []

    bad_spans = conn.execute(
        "SELECT s.id FROM span s JOIN doc_text d ON d.paper_id = s.paper_id "
        "WHERE substr(d.text, s.char_start + 1, s.char_end - s.char_start) != s.text"
    ).fetchall()
    problems += [f"span {r['id']}: does not slice its doc_text" for r in bad_spans]

    orphans = conn.execute(
        "SELECT id FROM span WHERE paper_id NOT IN (SELECT paper_id FROM doc_text)"
    ).fetchall()
    problems += [f"span {r['id']}: paper has no doc_text" for r in orphans]

    for kind, table in (("claim", "claim"), ("method", "method"), ("prose", "prose")):
        expected = conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
        actual = conn.execute(
            "SELECT count(*) AS n FROM spine_fts WHERE kind = ?", (kind,)
        ).fetchone()["n"]
        if expected != actual:
            problems.append(f"spine_fts {kind}: {actual} rows for {expected} {table} rows")

    return problems


def _paper(row: sqlite3.Row) -> Paper:
    return Paper(
        id=row["id"],
        source=row["source"],
        source_id=row["source_id"],
        source_format=row["source_format"],
        title=row["title"],
        year=row["year"],
        sha256=row["sha256"],
        ingested_at=row["ingested_at"],
        status=row["status"],
    )
