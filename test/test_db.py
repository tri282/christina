"""Schema-level guarantees for `hub.db`: no unanchored row, closed enums, cascade on replace."""

from __future__ import annotations

import re
import sqlite3

import pytest

from src.hub.db import (
    APPLICATION_IDS,
    EXPECTED_USER_VERSION,
    SCHEMA_PATH,
    HubRoleError,
    HubVersionError,
    connect,
    hub_role,
    migrate,
    open_hub,
    user_version,
)

BUSY_TIMEOUT_MS = 5_000


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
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


# `011` inverted: `schema.sql` is born at v11, so every older fixture drops 011's two tables and
# column first and the migration chain re-adds them.
_STRIP_V11 = """
DROP TABLE span_screen;
DROP TABLE paper_hold;
ALTER TABLE run DROP COLUMN consult_mode;
"""

# `schema.sql` now bakes in 010's shape too (run_step's three columns, `embedding`); every
# downgrade-below-v10 fixture strips those first so the later migration steps that re-add them
# (up through 010) do not collide with a column/table schema.sql already created.
_STRIP_V10 = _STRIP_V11 + """
DROP TABLE embedding;
ALTER TABLE run_step DROP COLUMN args_json;
ALTER TABLE run_step DROP COLUMN result_refs;
ALTER TABLE run_step DROP COLUMN upstream;
"""

# `004` inverted: applied after `schema.sql` it yields the v3 shape, so the migration test needs
# neither a copy of the old schema nor git history.
_DOWNGRADE_TO_V3 = _STRIP_V10 + """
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

# `005` inverted the same way: applied after `schema.sql` it yields the v4 (tier-based) shape.
_DOWNGRADE_TO_V4 = _STRIP_V10 + """
DROP INDEX finding_claim_claim_idx;
DROP TABLE finding_claim;
DROP TABLE finding;
CREATE TABLE finding (
    id                 INTEGER PRIMARY KEY,
    paper_id           INTEGER NOT NULL REFERENCES paper(id) ON DELETE CASCADE,
    text               TEXT    NOT NULL,
    kind               TEXT    NOT NULL CHECK (kind IN ('dedupe', 'merge')),
    tier               INTEGER NOT NULL CHECK (tier IN (1, 2, 3)),
    rules_version      TEXT    NOT NULL,
    run_id             TEXT    NOT NULL REFERENCES run(id),
    canonical_claim_id INTEGER REFERENCES claim(id)
);
CREATE INDEX finding_paper_idx ON finding(paper_id);
CREATE TABLE finding_claim (
    finding_id INTEGER NOT NULL REFERENCES finding(id) ON DELETE CASCADE,
    claim_id   INTEGER NOT NULL REFERENCES claim(id),
    PRIMARY KEY (finding_id, claim_id)
);
CREATE TABLE rejects_v4 (
    id           INTEGER PRIMARY KEY,
    paper_id     INTEGER REFERENCES paper(id) ON DELETE CASCADE,
    run_id       TEXT    NOT NULL REFERENCES run(id),
    node         TEXT    NOT NULL,
    kind         TEXT    NOT NULL CHECK (kind IN ('unresolvable_span', 'schema_invalid',
                                                  'empty_extraction', 'duplicate_claim',
                                                  'unresolved_support', 'number_not_in_support')),
    payload_json TEXT    NOT NULL,
    reason       TEXT    NOT NULL,
    created_at   TEXT    NOT NULL
);
INSERT INTO rejects_v4 SELECT * FROM rejects;
DROP TABLE rejects;
ALTER TABLE rejects_v4 RENAME TO rejects;
CREATE INDEX rejects_run_idx ON rejects(run_id);
PRAGMA user_version = 4;
"""


def _migrated(path) -> sqlite3.Connection:
    """The v(N-1) fixtures go through `migrate()` directly: `open_hub` never migrates (D178)."""
    conn = connect(path, busy_timeout_ms=BUSY_TIMEOUT_MS)
    migrate(conn)
    return conn


def test_migrate_is_idempotent(tmp_path):
    path = tmp_path / "hub.db"
    first = open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    assert user_version(first) == EXPECTED_USER_VERSION
    first.close()
    second = open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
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
    writer = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    reader = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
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

def test_fresh_hub_is_at_expected_user_version(conn):
    assert user_version(conn) == EXPECTED_USER_VERSION == 11


def test_v3_hub_migrates_to_v5_with_rejects_rows_byte_equal(tmp_path):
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

    migrated = _migrated(path)
    assert user_version(migrated) == EXPECTED_USER_VERSION
    after = [tuple(r) for r in migrated.execute("SELECT * FROM rejects ORDER BY id").fetchall()]
    assert after == before
    migrated.close()


def test_v4_hub_migrates_to_v5_dropping_the_old_findings(tmp_path):
    """D61: `005` does not carry the 62-shaped rows over; `finding`/`finding_claim` land empty."""
    path = tmp_path / "hub.db"
    pre = sqlite3.connect(path)
    pre.row_factory = sqlite3.Row
    pre.execute("PRAGMA foreign_keys = ON")
    pre.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    pre.executescript(_DOWNGRADE_TO_V4)
    assert int(pre.execute("PRAGMA user_version").fetchone()[0]) == 4
    _run(pre)
    paper_id = _paper(pre)
    span_id = _span(pre, paper_id)
    claim_id = int(
        pre.execute(
            "INSERT INTO claim (paper_id, text, kind, span_id) VALUES (?, 'c', 'result', ?)",
            (paper_id, span_id),
        ).lastrowid
    )
    finding_id = int(
        pre.execute(
            "INSERT INTO finding (paper_id, text, kind, tier, rules_version, run_id) "
            "VALUES (?, 'old finding', 'dedupe', 1, 'cr1', 'r1')", (paper_id,),
        ).lastrowid
    )
    pre.execute("INSERT INTO finding_claim (finding_id, claim_id) VALUES (?, ?)", (finding_id, claim_id))
    pre.commit()
    pre.close()

    migrated = _migrated(path)
    assert user_version(migrated) == EXPECTED_USER_VERSION
    assert migrated.execute("SELECT count(*) FROM finding").fetchone()[0] == 0
    assert migrated.execute("SELECT count(*) FROM finding_claim").fetchone()[0] == 0
    # the claim itself is untouched: 005 drops derived findings, never spine rows
    assert migrated.execute("SELECT count(*) FROM claim WHERE id = ?", (claim_id,)).fetchone()[0] == 1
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
            "INSERT INTO finding (paper_id, text, kind, role, rules_version, run_id, canonical_claim_id) "
            "VALUES (?, 'c', 'verbatim', 'result', 'cr3', 'r1', ?)",
            (paper_id, claim_id),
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
            "INSERT INTO finding (paper_id, text, kind, role, rules_version, run_id) "
            "VALUES (?, 'f', 'bogus', 'result', 'cr3', 'r1')",
            (paper_id,),
        )


def test_finding_role_is_a_closed_set(conn):
    paper_id = _paper(conn)
    _run(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO finding (paper_id, text, kind, role, rules_version, run_id) "
            "VALUES (?, 'f', 'synthesized', 'bogus', 'cr3', 'r1')",
            (paper_id,),
        )


def test_a_verbatim_finding_with_no_canonical_is_refused(conn):
    paper_id = _paper(conn)
    _run(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO finding (paper_id, text, kind, role, rules_version, run_id, canonical_claim_id) "
            "VALUES (?, 'f', 'verbatim', 'result', 'cr3', 'r1', NULL)",
            (paper_id,),
        )


def test_a_synthesized_finding_with_a_canonical_is_refused(conn):
    paper_id = _paper(conn)
    span_id = _span(conn, paper_id)
    claim_id = int(
        conn.execute(
            "INSERT INTO claim (paper_id, text, kind, span_id) VALUES (?, 'c', 'result', ?)",
            (paper_id, span_id),
        ).lastrowid
    )
    _run(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO finding (paper_id, text, kind, role, rules_version, run_id, canonical_claim_id) "
            "VALUES (?, 'f', 'synthesized', 'result', 'cr3', 'r1', ?)",
            (paper_id, claim_id),
        )


def test_a_second_finding_claim_for_one_claim_is_refused(conn):
    """D63's structural backstop: `finding_claim_claim_idx` is UNIQUE on `claim_id`."""
    paper_id = _paper(conn)
    span_id = _span(conn, paper_id)
    claim_id = int(
        conn.execute(
            "INSERT INTO claim (paper_id, text, kind, span_id) VALUES (?, 'c', 'result', ?)",
            (paper_id, span_id),
        ).lastrowid
    )
    _run(conn)
    first = int(
        conn.execute(
            "INSERT INTO finding (paper_id, text, kind, role, rules_version, run_id, canonical_claim_id) "
            "VALUES (?, 'a', 'verbatim', 'result', 'cr3', 'r1', ?)", (paper_id, claim_id),
        ).lastrowid
    )
    conn.execute("INSERT INTO finding_claim (finding_id, claim_id) VALUES (?, ?)", (first, claim_id))
    second = int(
        conn.execute(
            "INSERT INTO finding (paper_id, text, kind, role, rules_version, run_id, canonical_claim_id) "
            "VALUES (?, 'b', 'verbatim', 'result', 'cr3', 'r1', ?)", (paper_id, claim_id),
        ).lastrowid
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO finding_claim (finding_id, claim_id) VALUES (?, ?)", (second, claim_id))


def test_migration_005_accepts_new_reject_kinds_and_refuses_unknown(conn):
    _run(conn)
    conn.execute(
        "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
        "VALUES (NULL, 'r1', 'persist', 'verbatim_mismatch', '{}', 'x', '2026-09-15T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
        "VALUES (NULL, 'r1', 'consolidate', 'overlapping_support', '{}', 'x', '2026-09-15T00:00:00Z')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
            "VALUES (NULL, 'r1', 'persist', 'bogus_kind', '{}', 'x', '2026-09-15T00:00:00Z')"
        )


# --- migration 006: finding.title, rejects.kind gains oversize_support (D71, D72) ----------------

# `006` inverted, the same trick as `004`/`005`: applied after `schema.sql` it yields the v5 shape.
_DOWNGRADE_TO_V5 = _STRIP_V10 + """
ALTER TABLE finding DROP COLUMN title;
CREATE TABLE rejects_v5 (
    id           INTEGER PRIMARY KEY,
    paper_id     INTEGER REFERENCES paper(id) ON DELETE CASCADE,
    run_id       TEXT    NOT NULL REFERENCES run(id),
    node         TEXT    NOT NULL,
    kind         TEXT    NOT NULL CHECK (kind IN ('unresolvable_span', 'schema_invalid',
                                                  'empty_extraction', 'duplicate_claim',
                                                  'unresolved_support', 'number_not_in_support',
                                                  'verbatim_mismatch', 'overlapping_support')),
    payload_json TEXT    NOT NULL,
    reason       TEXT    NOT NULL,
    created_at   TEXT    NOT NULL
);
INSERT INTO rejects_v5 SELECT * FROM rejects;
DROP TABLE rejects;
ALTER TABLE rejects_v5 RENAME TO rejects;
CREATE INDEX rejects_run_idx ON rejects(run_id);
PRAGMA user_version = 5;
"""


def test_v5_hub_migrates_to_v6_with_rejects_rows_byte_equal(tmp_path):
    path = tmp_path / "hub.db"
    pre = sqlite3.connect(path)
    pre.row_factory = sqlite3.Row
    pre.execute("PRAGMA foreign_keys = ON")
    pre.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    pre.executescript(_DOWNGRADE_TO_V5)
    assert int(pre.execute("PRAGMA user_version").fetchone()[0]) == 5
    _run(pre)
    pre.execute(
        "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
        "VALUES (NULL, 'r1', 'validate', 'unresolvable_span', '{}', 'gone', '2026-09-15T00:00:00Z')"
    )
    pre.commit()
    before = [tuple(r) for r in pre.execute("SELECT * FROM rejects ORDER BY id").fetchall()]
    pre.close()

    migrated = _migrated(path)
    assert user_version(migrated) == EXPECTED_USER_VERSION
    after = [tuple(r) for r in migrated.execute("SELECT * FROM rejects ORDER BY id").fetchall()]
    assert after == before
    # `finding` is empty at this point on every path (005 wiped it), so `title` lands NOT NULL with
    # no backfill question.
    assert any(row[1] == "title" for row in migrated.execute("PRAGMA table_info(finding)"))
    migrated.close()


def test_migration_006_accepts_oversize_support_and_refuses_unknown(conn):
    _run(conn)
    conn.execute(
        "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
        "VALUES (NULL, 'r1', 'consolidate', 'oversize_support', '{}', 'x', '2026-09-15T00:00:00Z')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
            "VALUES (NULL, 'r1', 'persist', 'bogus_kind', '{}', 'x', '2026-09-15T00:00:00Z')"
        )


def test_finding_title_is_not_null(conn):
    paper_id = _paper(conn)
    _run(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO finding (paper_id, text, title, kind, role, rules_version, run_id) "
            "VALUES (?, 'f', NULL, 'synthesized', 'result', 'cr5', 'r1')",
            (paper_id,),
        )


# `007` inverted: `schema.sql`'s `run` table minus 'session' from the CHECK, at v6. Only `run`
# differs between v6 and v7 (D99), so no other table needs a downgrade script.
_DOWNGRADE_TO_V6 = _STRIP_V10 + """
CREATE TABLE run_v6 (
    id                       TEXT    PRIMARY KEY,
    kind                     TEXT    NOT NULL CHECK (kind IN ('ingest', 'consult', 'eval')),
    target                   TEXT    NOT NULL,
    started_at               TEXT    NOT NULL,
    ended_at                 TEXT,
    status                   TEXT    NOT NULL,
    steps                    INTEGER NOT NULL DEFAULT 0,
    proposed_claims          INTEGER NOT NULL DEFAULT 0,
    proposed_methods         INTEGER NOT NULL DEFAULT 0,
    proposed_mentions        INTEGER NOT NULL DEFAULT 0,
    cheap_prompt_tokens      INTEGER NOT NULL DEFAULT 0,
    cheap_completion_tokens  INTEGER NOT NULL DEFAULT 0,
    deep_prompt_tokens       INTEGER NOT NULL DEFAULT 0,
    deep_completion_tokens   INTEGER NOT NULL DEFAULT 0,
    usd_actual               REAL,
    usd_notional             REAL,
    usd_notional_unpriced    INTEGER NOT NULL DEFAULT 0 CHECK (usd_notional_unpriced IN (0, 1)),
    rate_card                TEXT,
    config_version           TEXT    NOT NULL,
    prompt_set_version       TEXT    NOT NULL,
    code_rev                 TEXT    NOT NULL,
    retriever                TEXT,
    degradation_rung         TEXT,
    partial                  INTEGER NOT NULL DEFAULT 0 CHECK (partial IN (0, 1)),
    resumed_from             TEXT    REFERENCES run(id),
    eval_arm                 TEXT,
    output_json              TEXT
);
PRAGMA foreign_keys = OFF;
INSERT INTO run_v6 SELECT
    id, kind, target, started_at, ended_at, status, steps, proposed_claims, proposed_methods,
    proposed_mentions, cheap_prompt_tokens, cheap_completion_tokens, deep_prompt_tokens, deep_completion_tokens, usd_actual, usd_notional,
    usd_notional_unpriced, rate_card, config_version, prompt_set_version, code_rev, retriever,
    degradation_rung, partial, resumed_from, eval_arm, output_json
FROM run;
DROP TABLE run;
ALTER TABLE run_v6 RENAME TO run;
PRAGMA foreign_keys = ON;
PRAGMA user_version = 6;
"""


def test_migration_007_accepts_session_kind_and_preserves_run_and_run_step(tmp_path):
    """D99: the first parent-table rebuild. run/run_step counts and FK children survive; a fourth
    kind, 'session', is now accepted."""
    path = tmp_path / "hub.db"
    pre = sqlite3.connect(path)
    pre.row_factory = sqlite3.Row
    pre.execute("PRAGMA foreign_keys = ON")
    pre.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    pre.executescript(_DOWNGRADE_TO_V6)
    assert int(pre.execute("PRAGMA user_version").fetchone()[0]) == 6
    with pytest.raises(sqlite3.IntegrityError):
        pre.execute(
            "INSERT INTO run (id, kind, target, started_at, status, config_version, "
            "prompt_set_version, code_rev) VALUES ('s1', 'session', 'mcp.stdio', "
            "'2026-09-24T00:00:00Z', 'running', 'n/a', 'n/a', 'abc')"
        )
    pre.rollback()
    _run(pre, run_id="r1")
    pre.execute(
        "INSERT INTO run_step (run_id, seq, node, tool, args_hash, decision, decide_version, "
        "checks_applied, created_at) VALUES ('r1', 1, 'extract', 'model.complete:deep', 'h1', "
        "'allow', 'p0.1', 'capability,budget', '2026-09-15T00:00:00Z')"
    )
    pre.commit()
    pre.close()

    migrated = _migrated(path)
    assert user_version(migrated) == EXPECTED_USER_VERSION == 11
    assert migrated.execute("SELECT count(*) FROM run").fetchone()[0] == 1
    assert migrated.execute("SELECT count(*) FROM run_step").fetchone()[0] == 1
    migrated.execute(
        "INSERT INTO run (id, kind, target, started_at, status, config_version, "
        "prompt_set_version, code_rev) VALUES ('s1', 'session', 'mcp.stdio', "
        "'2026-09-24T00:00:00Z', 'running', 'n/a', 'n/a', 'abc')"
    )
    migrated.commit()
    assert migrated.execute("SELECT kind FROM run WHERE id = 's1'").fetchone()[0] == "session"
    migrated.close()


def test_migration_008_adds_parent_run_id_without_rebuild(tmp_path):
    """D106: an old hub gains a nullable run.parent_run_id; rows survive and the FK is enforced."""
    path = tmp_path / "hub.db"
    pre = sqlite3.connect(path)
    pre.execute("PRAGMA foreign_keys = ON")
    pre.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    pre.executescript(_DOWNGRADE_TO_V6)
    _run(pre, run_id="r1")
    pre.commit()
    pre.close()

    migrated = _migrated(path)
    assert user_version(migrated) == EXPECTED_USER_VERSION == 11
    assert migrated.execute("SELECT parent_run_id FROM run WHERE id = 'r1'").fetchone()[0] is None
    insert = (
        "INSERT INTO run (id, kind, target, started_at, status, config_version, prompt_set_version, "
        "code_rev, parent_run_id) VALUES (?, 'consult', 'question:x', '2026-09-24T00:00:00Z', "
        "'running', 'c', 'p', 'abc', ?)"
    )
    migrated.execute(insert, ("c1", "r1"))
    with pytest.raises(sqlite3.IntegrityError):
        migrated.execute(insert, ("c2", "no-such-run"))
    migrated.close()


def test_migration_009_adds_run_issued_ids_without_rebuild(tmp_path):
    """D131: an old hub gains a nullable run.issued_ids; existing rows survive, untouched (NULL)."""
    path = tmp_path / "hub.db"
    pre = sqlite3.connect(path)
    pre.execute("PRAGMA foreign_keys = ON")
    # SQLite's DROP COLUMN chokes on the inline `--` comment ahead of `issued_ids` (it reconstructs
    # the CREATE TABLE text and leaves the comment dangling), so the v8 shape is built directly.
    v8_schema = SCHEMA_PATH.read_text(encoding="utf-8").replace(
        "    parent_run_id            TEXT    REFERENCES run(id),\n"
        "    -- The executor's issued-id set at session close, JSON {\"paper\":[...],...} sorted ints (D131).\n"
        "    issued_ids               TEXT,\n"
        "    consult_mode             TEXT\n"
        ");",
        "    parent_run_id            TEXT    REFERENCES run(id),\n"
        "    consult_mode             TEXT\n);",
    )
    pre.executescript(v8_schema)
    pre.executescript(_STRIP_V10)
    pre.executescript("PRAGMA user_version = 8;")
    _run(pre, run_id="r1")
    pre.commit()
    row_count_before = pre.execute("SELECT count(*) FROM run").fetchone()[0]
    pre.close()

    migrated = _migrated(path)
    assert user_version(migrated) == EXPECTED_USER_VERSION == 11
    assert migrated.execute("SELECT count(*) FROM run").fetchone()[0] == row_count_before
    assert migrated.execute("SELECT issued_ids FROM run WHERE id = 'r1'").fetchone()[0] is None
    migrated.execute("UPDATE run SET issued_ids = '{\"paper\": [1]}' WHERE id = 'r1'")
    migrated.commit()
    assert migrated.execute("SELECT issued_ids FROM run WHERE id = 'r1'").fetchone()[0] == '{"paper": [1]}'
    migrated.close()


# `010` inverted: v9 shape minus 'embed' from run.kind, minus run_step's three new columns, minus
# the embedding table. `run_step` needs no rebuild (plain columns), so only `run` is downgraded.
_DOWNGRADE_TO_V9 = _STRIP_V11 + """
CREATE TABLE run_v9 (
    id                       TEXT    PRIMARY KEY,
    kind                     TEXT    NOT NULL CHECK (kind IN ('ingest', 'consult', 'eval', 'session')),
    target                   TEXT    NOT NULL,
    started_at               TEXT    NOT NULL,
    ended_at                 TEXT,
    status                   TEXT    NOT NULL,
    steps                    INTEGER NOT NULL DEFAULT 0,
    proposed_claims          INTEGER NOT NULL DEFAULT 0,
    proposed_methods         INTEGER NOT NULL DEFAULT 0,
    proposed_mentions        INTEGER NOT NULL DEFAULT 0,
    cheap_prompt_tokens      INTEGER NOT NULL DEFAULT 0,
    cheap_completion_tokens  INTEGER NOT NULL DEFAULT 0,
    deep_prompt_tokens       INTEGER NOT NULL DEFAULT 0,
    deep_completion_tokens   INTEGER NOT NULL DEFAULT 0,
    usd_actual               REAL,
    usd_notional             REAL,
    usd_notional_unpriced    INTEGER NOT NULL DEFAULT 0 CHECK (usd_notional_unpriced IN (0, 1)),
    rate_card                TEXT,
    config_version           TEXT    NOT NULL,
    prompt_set_version       TEXT    NOT NULL,
    code_rev                 TEXT    NOT NULL,
    retriever                TEXT,
    degradation_rung         TEXT,
    partial                  INTEGER NOT NULL DEFAULT 0 CHECK (partial IN (0, 1)),
    resumed_from             TEXT    REFERENCES run(id),
    eval_arm                 TEXT,
    output_json              TEXT,
    parent_run_id            TEXT    REFERENCES run(id),
    issued_ids               TEXT
);
PRAGMA foreign_keys = OFF;
INSERT INTO run_v9 SELECT
    id, kind, target, started_at, ended_at, status, steps, proposed_claims, proposed_methods,
    proposed_mentions, cheap_prompt_tokens, cheap_completion_tokens, deep_prompt_tokens,
    deep_completion_tokens, usd_actual, usd_notional, usd_notional_unpriced, rate_card,
    config_version, prompt_set_version, code_rev, retriever, degradation_rung, partial,
    resumed_from, eval_arm, output_json, parent_run_id, issued_ids
FROM run;
DROP TABLE run;
ALTER TABLE run_v9 RENAME TO run;
DROP TABLE embedding;
ALTER TABLE run_step DROP COLUMN args_json;
ALTER TABLE run_step DROP COLUMN result_refs;
ALTER TABLE run_step DROP COLUMN upstream;
PRAGMA foreign_keys = ON;
PRAGMA user_version = 9;
"""


def test_migration_010_accepts_embed_kind_and_preserves_run_and_run_step(tmp_path):
    """Gap 1 ruling: run.kind gains 'embed', 007's rebuild shape. run/run_step counts and FK
    children survive; embedding lands empty; run_step gains args_json/result_refs/upstream."""
    path = tmp_path / "hub.db"
    pre = sqlite3.connect(path)
    pre.row_factory = sqlite3.Row
    pre.execute("PRAGMA foreign_keys = ON")
    pre.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    pre.executescript(_DOWNGRADE_TO_V9)
    assert int(pre.execute("PRAGMA user_version").fetchone()[0]) == 9
    with pytest.raises(sqlite3.IntegrityError):
        pre.execute(
            "INSERT INTO run (id, kind, target, started_at, status, config_version, "
            "prompt_set_version, code_rev) VALUES ('e1', 'embed', 'qwen/qwen3-embedding-8b', "
            "'2026-09-28T00:00:00Z', 'running', 'n/a', 'n/a', 'abc')"
        )
    pre.rollback()
    _run(pre, run_id="r1")
    pre.execute(
        "INSERT INTO run_step (run_id, seq, node, tool, args_hash, decision, decide_version, "
        "checks_applied, created_at) VALUES ('r1', 1, 'extract', 'model.complete:deep', 'h1', "
        "'allow', 'p0.1', 'capability,budget', '2026-09-15T00:00:00Z')"
    )
    pre.commit()
    pre.close()

    migrated = _migrated(path)
    assert user_version(migrated) == EXPECTED_USER_VERSION == 11
    assert migrated.execute("SELECT count(*) FROM run").fetchone()[0] == 1
    assert migrated.execute("SELECT count(*) FROM run_step").fetchone()[0] == 1
    assert migrated.execute("SELECT count(*) FROM embedding").fetchone()[0] == 0
    assert migrated.execute("PRAGMA foreign_key_check").fetchall() == []
    migrated.execute(
        "INSERT INTO run (id, kind, target, started_at, status, config_version, "
        "prompt_set_version, code_rev) VALUES ('e1', 'embed', 'qwen/qwen3-embedding-8b', "
        "'2026-09-28T00:00:00Z', 'running', 'n/a', 'n/a', 'abc')"
    )
    migrated.commit()
    assert migrated.execute("SELECT kind FROM run WHERE id = 'e1'").fetchone()[0] == "embed"
    with pytest.raises(sqlite3.IntegrityError):
        migrated.execute(
            "INSERT INTO run (id, kind, target, started_at, status, config_version, "
            "prompt_set_version, code_rev) VALUES ('e2', 'bogus', 'x', "
            "'2026-09-28T00:00:00Z', 'running', 'n/a', 'n/a', 'abc')"
        )
    migrated.rollback()
    migrated.execute(
        "UPDATE run_step SET args_json = '{\"query\":\"x\"}', result_refs = '[\"claim:1\"]', "
        "upstream = 'anthropic' WHERE run_id = 'r1' AND seq = 1"
    )
    migrated.commit()
    row = migrated.execute("SELECT args_json, result_refs, upstream FROM run_step WHERE run_id = 'r1'").fetchone()
    assert tuple(row) == ('{"query":"x"}', '["claim:1"]', "anthropic")
    migrated.close()


_DOWNGRADE_TO_V10 = _STRIP_V11 + "PRAGMA user_version = 10;\n"


def _v10_fixture(path) -> None:
    pre = sqlite3.connect(path)
    pre.execute("PRAGMA foreign_keys = ON")
    pre.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    pre.executescript(_DOWNGRADE_TO_V10)
    _run(pre, run_id="r1")
    pre.execute(
        "INSERT INTO run_step (run_id, seq, node, tool, args_hash, decision, decide_version, "
        "checks_applied, created_at) VALUES ('r1', 1, 'extract', 'model.complete:deep', 'h1', "
        "'allow', 'p0.1', 'capability,budget', '2026-09-15T00:00:00Z')"
    )
    pre.commit()
    pre.close()


def test_migration_011_adds_screen_tables_and_consult_mode_without_rebuild(tmp_path):
    """D187: span_screen + paper_hold + run.consult_mode; run/run_step survive, FKs stay clean."""
    path = tmp_path / "hub.db"
    _v10_fixture(path)

    migrated = _migrated(path)
    assert user_version(migrated) == EXPECTED_USER_VERSION == 11
    assert migrated.execute("SELECT count(*) FROM run").fetchone()[0] == 1
    assert migrated.execute("SELECT count(*) FROM run_step").fetchone()[0] == 1
    assert migrated.execute("PRAGMA foreign_key_check").fetchall() == []
    assert migrated.execute("SELECT consult_mode FROM run WHERE id = 'r1'").fetchone()[0] is None
    assert migrated.execute("SELECT count(*) FROM span_screen").fetchone()[0] == 0
    assert migrated.execute("SELECT count(*) FROM paper_hold").fetchone()[0] == 0
    migrated.close()


def _ddl(conn: sqlite3.Connection) -> dict[tuple[str, str], str]:
    # ADD COLUMN rewrites the stored CREATE TABLE text; only its whitespace differs from schema.sql.
    def norm(sql: str | None) -> str:
        return re.sub(r"\s*([(),])\s*", r"\1", re.sub(r"\s+", " ", sql or "")).strip()

    return {(r[0], r[1]): norm(r[2]) for r in conn.execute("SELECT type, name, sql FROM sqlite_master")}


def test_schema_sql_matches_a_migrated_v10_fixture_ddl(tmp_path):
    path = tmp_path / "hub.db"
    _v10_fixture(path)
    migrated = _migrated(path)
    fresh = sqlite3.connect(":memory:")
    fresh.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert _ddl(migrated) == _ddl(fresh)
    migrated.close()
    fresh.close()


def test_schema_sql_matches_a_migrated_v9_fixture_ddl(tmp_path):
    """P8a step 1 verify: `schema.sql` and a migrated v9 fixture agree on every table's columns.
    Raw DDL text is not compared byte for byte - a rebuilt table's `CREATE TABLE` loses schema.sql's
    inline comments and gains SQLite's `"run"` quoting, neither a real difference (007 precedent)."""
    path = tmp_path / "hub.db"
    pre = sqlite3.connect(path)
    pre.row_factory = sqlite3.Row
    pre.execute("PRAGMA foreign_keys = ON")
    pre.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    pre.executescript(_DOWNGRADE_TO_V9)
    pre.close()

    migrated = _migrated(path)
    migrated_cols = {
        r["name"]: [c["name"] for c in migrated.execute(f'PRAGMA table_info("{r["name"]}")')]
        for r in migrated.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    migrated.close()

    fresh = sqlite3.connect(":memory:")
    fresh.row_factory = sqlite3.Row
    fresh.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    fresh_cols = {
        r["name"]: [c["name"] for c in fresh.execute(f'PRAGMA table_info("{r["name"]}")')]
        for r in fresh.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    fresh.close()
    assert migrated_cols == fresh_cols


# --- D177/D178: role tag, and an opener that never migrates ---------------------------------------

@pytest.mark.parametrize("role", ["main", "dev"])
def test_an_empty_file_is_born_current_and_tagged(tmp_path, role):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role=role)
    assert user_version(conn) == EXPECTED_USER_VERSION
    assert conn.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_IDS[role]
    assert hub_role(conn) == role
    conn.close()


def _set_pragma(path, pragma: str) -> None:
    raw = sqlite3.connect(path)
    raw.execute(pragma)
    raw.commit()
    raw.close()


@pytest.mark.parametrize("version", [1, EXPECTED_USER_VERSION - 1, EXPECTED_USER_VERSION + 1])
def test_a_hub_at_another_version_is_refused_not_migrated(tmp_path, version):
    path = tmp_path / "hub.db"
    open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev").close()
    _set_pragma(path, f"PRAGMA user_version = {version}")
    with pytest.raises(HubVersionError, match="christina migrate"):
        open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    raw = sqlite3.connect(path)
    assert raw.execute("PRAGMA user_version").fetchone()[0] == version
    raw.close()


def test_an_untagged_hub_is_refused_naming_christina_migrate(tmp_path):
    path = tmp_path / "hub.db"
    open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev").close()
    _set_pragma(path, "PRAGMA application_id = 0")
    with pytest.raises(HubRoleError, match="untagged: christina migrate"):
        open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")


def test_a_role_mismatch_is_refused(tmp_path):
    path = tmp_path / "hub.db"
    open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev").close()
    with pytest.raises(HubRoleError, match="tagged 'dev', CHRISTINA_HUB_ROLE is 'main'"):
        open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS, role="main")


def test_an_unknown_role_creates_nothing(tmp_path):
    path = tmp_path / "hub.db"
    with pytest.raises(HubRoleError):
        open_hub(path, busy_timeout_ms=BUSY_TIMEOUT_MS, role="prod")
    assert not path.exists()
