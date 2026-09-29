-- P8-D5 / operator ruling (Gap 1, plans/christina/04-plan/phase-8-retrieval-architecture.md):
-- `run.kind` gains 'embed' for `christina embed` fill runs. A CHECK cannot be altered in place, so
-- this rebuilds `run` a second time (007's shape, 007_session_kind.sql). `run_step` gains three
-- nullable columns via plain ALTER (no FK, no rebuild needed) plus the new `embedding` table.
--
-- PRAGMA foreign_keys=OFF is set by the migration runner (src/hub/db.py) before this script and
-- restored ON after, outside this script's own transaction (D99). Row-count assertions on
-- run/run_step run in Python after this script (db.py), not in SQL.

BEGIN;

CREATE TABLE run_new (
    id                       TEXT    PRIMARY KEY,
    kind                     TEXT    NOT NULL CHECK (kind IN ('ingest', 'consult', 'eval', 'session', 'embed')),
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
-- Named columns, not `SELECT *` (007's B1 defect: physical column order can differ from schema.sql).
INSERT INTO run_new (
    id, kind, target, started_at, ended_at, status, steps,
    proposed_claims, proposed_methods, proposed_mentions,
    cheap_prompt_tokens, cheap_completion_tokens, deep_prompt_tokens, deep_completion_tokens,
    usd_actual, usd_notional, usd_notional_unpriced, rate_card,
    config_version, prompt_set_version, code_rev, retriever, degradation_rung,
    partial, resumed_from, eval_arm, output_json, parent_run_id, issued_ids
)
SELECT
    id, kind, target, started_at, ended_at, status, steps,
    proposed_claims, proposed_methods, proposed_mentions,
    cheap_prompt_tokens, cheap_completion_tokens, deep_prompt_tokens, deep_completion_tokens,
    usd_actual, usd_notional, usd_notional_unpriced, rate_card,
    config_version, prompt_set_version, code_rev, retriever, degradation_rung,
    partial, resumed_from, eval_arm, output_json, parent_run_id, issued_ids
FROM run;
DROP TABLE run;
ALTER TABLE run_new RENAME TO run;

ALTER TABLE run_step ADD COLUMN args_json   TEXT;  -- granular READ tools, allow rows only (D160)
ALTER TABLE run_step ADD COLUMN result_refs TEXT;  -- search_hub allow rows, rank order
ALTER TABLE run_step ADD COLUMN upstream    TEXT;  -- router-reported host

-- D157: cosine similarity over rows checked at hub-connect time; no sqlite extension loaded.
CREATE TABLE embedding (
    model          TEXT    NOT NULL,
    kind           TEXT    NOT NULL CHECK (kind IN ('claim', 'method', 'prose')),
    ref_id         TEXT    NOT NULL,
    paper_id       INTEGER NOT NULL REFERENCES paper(id) ON DELETE CASCADE,
    content_sha256 TEXT    NOT NULL,
    doc_template   TEXT    NOT NULL,
    dims           INTEGER NOT NULL,
    vector         BLOB    NOT NULL,
    created_at     TEXT    NOT NULL,
    PRIMARY KEY (model, kind, paper_id, ref_id)
);

PRAGMA user_version = 10;

COMMIT;
