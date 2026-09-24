-- D99: `run.kind` gains 'session' (an MCP server session with no question, no tokens, no rung).
-- `run` is an FK parent (run_step ON DELETE CASCADE, plus finding, ingest_section, suspect_span,
-- rejects, run.resumed_from); a CHECK cannot be altered in place, so this is a parent-table
-- rebuild, the first one in the project (004-006 rebuilt `rejects`, a child).
--
-- PRAGMA foreign_keys=OFF is set by the migration runner (src/hub/db.py) before this script and
-- restored ON after, outside this script's own transaction: with foreign_keys ON, DROP TABLE run
-- would cascade every child row instead of failing, which is the hazard D99 names. Row-count
-- assertions on run/run_step run in Python after this script (db.py), not in SQL.

-- One transaction: a failure after DROP TABLE must not leave the hub without `run`.
BEGIN;

CREATE TABLE run_new (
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
    output_json              TEXT
);
-- Named columns, not `SELECT *`: the hub of record's physical column order (proposed_claims and
-- friends appended by an earlier ALTER TABLE) does not match schema.sql's declared order, and a
-- positional SELECT * silently transposed values across columns (caught by the trial migration,
-- B1 findings).
INSERT INTO run_new (
    id, kind, target, started_at, ended_at, status, steps,
    proposed_claims, proposed_methods, proposed_mentions,
    cheap_prompt_tokens, cheap_completion_tokens, deep_prompt_tokens, deep_completion_tokens,
    usd_actual, usd_notional, usd_notional_unpriced, rate_card,
    config_version, prompt_set_version, code_rev, retriever, degradation_rung,
    partial, resumed_from, eval_arm, output_json
)
SELECT
    id, kind, target, started_at, ended_at, status, steps,
    proposed_claims, proposed_methods, proposed_mentions,
    cheap_prompt_tokens, cheap_completion_tokens, deep_prompt_tokens, deep_completion_tokens,
    usd_actual, usd_notional, usd_notional_unpriced, rate_card,
    config_version, prompt_set_version, code_rev, retriever, degradation_rung,
    partial, resumed_from, eval_arm, output_json
FROM run;
DROP TABLE run;
ALTER TABLE run_new RENAME TO run;

PRAGMA user_version = 7;

COMMIT;
