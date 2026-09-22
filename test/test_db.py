"""Schema-level guarantees for `hub.db`: no unanchored row, closed enums, cascade on replace."""

from __future__ import annotations

import sqlite3

import pytest

from src.hub.db import (
    EXPECTED_USER_VERSION,
    SCHEMA_PATH,
    connect,
    open_hub,
    user_version,
)

BUSY_TIMEOUT_MS = 5_000


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS)
    yield c
    c.close()


def _paper(conn: sqlite3.Connection, sha256: str = "a" * 64, status: str = "complete") -> int:
    cur = conn.execute(
        "INSERT INTO paper (source, source_id, source_format, title, year, sha256, ingested_at, status) "
        "VALUES ('local', 'x', 'pdf', 'T', 2017, ?, '2026-09-15T00:00:00Z', ?)",
        (sha256, status),
    )
    return int(cur.lastrowid)


def _span(conn: sqlite3.Connection, paper_id: int, text: str = "hello", start: int = 0) -> int:
    cur = conn.execute(
        "INSERT INTO span (paper_id, locator_kind, locator, char_start, char_end, text) "
        "VALUES (?, 'page', 'p. 1', ?, ?, ?)",
        (paper_id, start, start + len(text), text),
    )
    return int(cur.lastrowid)


def _run(conn: sqlite3.Connection, run_id: str = "r1") -> None:
    conn.execute(
        "INSERT INTO run (id, kind, target, started_at, status, config_version, prompt_set_version, code_rev) "
        "VALUES (?, 'ingest', 'x.pdf', '2026-09-15T00:00:00Z', 'running', 'c1', 'p1', 'abc-dirty')",
        (run_id,),
    )


# `004` inverted: applied after `schema.sql` it yields the v3 shape, so the migration test needs
# neither a copy of the old schema nor git history.
_DOWNGRADE_TO_V3 = """
DROP TABLE finding_claim;
DROP TABLE finding;
CREATE TABLE rejects_v3 (
    id           INTEGER PRIMARY KEY,
    paper_id     INTEGER REFERENCES paper(id) ON DELETE CASCADE,
    run_id       TEXT    NOT NULL REFERENCES run(id),
    node         TEXT    NOT NULL,
    kind         TEXT    NOT NULL CHECK (kind IN ('unresolvable_span', 'schema_invalid',
                                                  'empty_extraction', 'duplicate_claim')),
    payload_json TEXT    NOT NULL,
    reason       TEXT    NOT NULL,
    created_at   TEXT    NOT NULL
);
DROP TABLE rejects;
ALTER TABLE rejects_v3 RENAME TO rejects;
CREATE INDEX rejects_run_idx ON rejects(run_id);
PRAGMA user_version = 3;
"""


def test_migrate_is_idempotent(tmp_path):
    path = tmp_path / "hub.db"
    first = open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS)
    assert user_version(first) == EXPECTED_USER_VERSION
    first.close()
    second = open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS)
    assert user_version(second) == EXPECTED_USER_VERSION
    second.close()


def test_busy_timeout_is_required():
    with pytest.raises(TypeError):
        connect(":memory:")  # type: ignore[call-arg]


def test_foreign_keys_are_on(conn):
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


# --- no span, no row ------------------------------------------------------

def test_claim_without_span_is_rejected(conn):
    paper_id = _paper(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO claim (paper_id, text, kind, span_id) VALUES (?, 'c', 'result', NULL)",
            (paper_id,),
        )


def test_claim_with_a_dangling_span_is_rejected(conn):
    paper_id = _paper(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO claim (paper_id, text, kind, span_id) VALUES (?, 'c', 'result', 9999)",
            (paper_id,),
        )


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO method (paper_id, name, description, span_id) VALUES (?, 'm', 'd', NULL)",
        "INSERT INTO mention (entity_id, paper_id, span_id, surface) VALUES (1, ?, NULL, 's')",
    ],
)
def test_every_anchored_table_refuses_a_null_span(conn, sql):
    paper_id = _paper(conn)
    conn.execute("INSERT INTO entity (canonical_name, kind) VALUES ('BERT', 'model')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, (paper_id,))


# --- span offsets ---------------------------------------------------------

def test_span_text_length_must_match_its_offsets(conn):
    paper_id = _paper(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO span (paper_id, locator_kind, locator, char_start, char_end, text) "
            "VALUES (?, 'page', 'p. 1', 0, 5, 'hello world')",
            (paper_id,),
        )


def test_empty_and_inverted_spans_are_rejected(conn):
    paper_id = _paper(conn)
    for start, end in [(5, 5), (7, 3)]:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO span (paper_id, locator_kind, locator, char_start, char_end, text) "
                "VALUES (?, 'page', 'p. 1', ?, ?, '')",
                (paper_id, start, end),
            )


def test_doc_text_chars_must_match_its_text(conn):
    paper_id = _paper(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO doc_text (paper_id, text, extractor, extractor_version, chars) "
            "VALUES (?, 'hello', 'pypdfium2', '4.30.0', 99)",
            (paper_id,),
        )


# --- closed sets and keys -------------------------------------------------

def test_paper_sha256_is_the_idempotency_key(conn):
    _paper(conn, sha256="b" * 64)
    with pytest.raises(sqlite3.IntegrityError):
        _paper(conn, sha256="b" * 64)


def test_paper_status_is_a_closed_set(conn):
    with pytest.raises(sqlite3.IntegrityError):
        _paper(conn, sha256="c" * 64, status="failed")


def test_entity_canonical_name_and_kind_are_unique(conn):
    conn.execute("INSERT INTO entity (canonical_name, kind) VALUES ('BERT', 'model')")
    conn.execute("INSERT INTO entity (canonical_name, kind) VALUES ('BERT', 'metric')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO entity (canonical_name, kind) VALUES ('BERT', 'model')")


def test_run_step_decision_accepts_deny_reasons_and_rejects_junk(conn):
    conn.execute(
        "INSERT INTO run (id, kind, target, started_at, status, config_version, prompt_set_version, code_rev) "
        "VALUES ('r1', 'ingest', 'x.pdf', '2026-09-15T00:00:00Z', 'running', 'c1', 'p1', 'abc-dirty')"
    )
    conn.execute(
        "INSERT INTO run_step (run_id, seq, node, tool, args_hash, decision, decide_version, checks_applied, created_at) "
        "VALUES ('r1', 1, 'extract', 'model.complete', 'h', 'deny:budget', 'v1', 'cap,budget', '2026-09-15T00:00:00Z')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO run_step (run_id, seq, node, tool, args_hash, decision, decide_version, checks_applied, created_at) "
            "VALUES ('r1', 2, 'extract', 'model.complete', 'h', 'maybe', 'v1', 'cap', '2026-09-15T00:00:00Z')"
        )


# --- cascade --------------------------------------------------------------

def test_deleting_a_paper_takes_its_spine_with_it(conn):
    paper_id = _paper(conn)
    span_id = _span(conn, paper_id)
    conn.execute(
        "INSERT INTO claim (paper_id, text, kind, span_id) VALUES (?, 'c', 'result', ?)",
        (paper_id, span_id),
    )
    conn.execute("DELETE FROM paper WHERE id = ?", (paper_id,))
    assert conn.execute("SELECT count(*) FROM claim").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM span").fetchone()[0] == 0


def test_a_reader_sees_the_pre_commit_snapshot_while_a_write_is_open(tmp_path):
    """WAL, C3: `serve` reading during an ingest's commit is never blocked and never sees a torn
    write — it sees the snapshot from before the transaction (D8, docs/05 §IV)."""
    writer = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS)
    reader = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS)
    try:
        before = reader.execute("SELECT count(*) FROM paper").fetchone()[0]
        writer.execute("BEGIN IMMEDIATE")
        _paper(writer)
        # The reader is not blocked by the open write transaction, and does not see it yet.
        assert reader.execute("SELECT count(*) FROM paper").fetchone()[0] == before
        writer.commit()
        assert reader.execute("SELECT count(*) FROM paper").fetchone()[0] == before + 1
    finally:
        writer.close()
        reader.close()


# --- migration 004: finding, rejects.kind (P1b B0, C0) ---------------------

def test_fresh_hub_is_at_user_version_4(conn):
    assert user_version(conn) == 4 == EXPECTED_USER_VERSION


def test_v3_hub_migrates_to_v4_with_rejects_rows_byte_equal(tmp_path):
    path = tmp_path / "hub.db"
    pre = sqlite3.connect(path)
    pre.row_factory = sqlite3.Row
    pre.execute("PRAGMA foreign_keys = ON")
    pre.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    pre.executescript(_DOWNGRADE_TO_V3)
    assert int(pre.execute("PRAGMA user_version").fetchone()[0]) == 3
    _run(pre)
    pre.execute(
        "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
        "VALUES (NULL, 'r1', 'validate', 'unresolvable_span', '{}', 'gone', '2026-09-15T00:00:00Z')"
    )
    pre.commit()
    before = [tuple(r) for r in pre.execute("SELECT * FROM rejects ORDER BY id").fetchall()]
    pre.close()

    migrated = open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS)
    assert user_version(migrated) == 4
    after = [tuple(r) for r in migrated.execute("SELECT * FROM rejects ORDER BY id").fetchall()]
    assert after == before
    migrated.close()


def test_migration_004_accepts_new_reject_kinds_and_refuses_unknown(conn):
    _run(conn)
    conn.execute(
        "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
        "VALUES (NULL, 'r1', 'persist', 'unresolved_support', '{}', 'x', '2026-09-15T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
        "VALUES (NULL, 'r1', 'persist', 'number_not_in_support', '{}', 'x', '2026-09-15T00:00:00Z')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
            "VALUES (NULL, 'r1', 'persist', 'bogus_kind', '{}', 'x', '2026-09-15T00:00:00Z')"
        )


def test_finding_cascades_from_paper(conn):
    paper_id = _paper(conn)
    span_id = _span(conn, paper_id)
    claim_id = int(
        conn.execute(
            "INSERT INTO claim (paper_id, text, kind, span_id) VALUES (?, 'c', 'result', ?)",
            (paper_id, span_id),
        ).lastrowid
    )
    _run(conn)
    finding_id = int(
        conn.execute(
            "INSERT INTO finding (paper_id, text, kind, tier, rules_version, run_id) "
            "VALUES (?, 'f', 'merge', 1, 'cr1', 'r1')",
            (paper_id,),
        ).lastrowid
    )
    conn.execute("INSERT INTO finding_claim (finding_id, claim_id) VALUES (?, ?)", (finding_id, claim_id))
    conn.execute("DELETE FROM paper WHERE id = ?", (paper_id,))
    assert conn.execute("SELECT count(*) FROM finding").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM finding_claim").fetchone()[0] == 0


def test_finding_kind_is_a_closed_set(conn):
    paper_id = _paper(conn)
    _run(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO finding (paper_id, text, kind, tier, rules_version, run_id) "
            "VALUES (?, 'f', 'bogus', 1, 'cr1', 'r1')",
            (paper_id,),
        )


def test_finding_tier_is_a_closed_set(conn):
    paper_id = _paper(conn)
    _run(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO finding (paper_id, text, kind, tier, rules_version, run_id) "
            "VALUES (?, 'f', 'merge', 9, 'cr1', 'r1')",
            (paper_id,),
        )
