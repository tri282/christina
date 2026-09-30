-- D187: the screen cascade's trail (`span_screen`), the hold (`paper_hold`) and `run.consult_mode`
-- (D182). CREATE TABLE plus one ADD COLUMN, no parent rebuild, foreign keys stay ON.

BEGIN;

CREATE TABLE span_screen (
    span_id          INTEGER NOT NULL REFERENCES span(id) ON DELETE CASCADE,
    run_id           TEXT    NOT NULL REFERENCES run(id),
    stage            TEXT    NOT NULL CHECK (stage IN ('jev', 'second')),
    model            TEXT    NOT NULL,
    question_version TEXT    NOT NULL,
    p                REAL,                     -- NULL unless outcome = 'scored'
    outcome          TEXT    NOT NULL CHECK (outcome IN ('scored', 'flag', 'pass', 'invalid', 'blocked')),
    created_at       TEXT    NOT NULL,
    PRIMARY KEY (span_id, stage)
);
CREATE TABLE paper_hold (
    id           INTEGER PRIMARY KEY,
    paper_id     INTEGER NOT NULL,             -- no FK: the trail survives `ingest --replace`
    paper_sha256 TEXT    NOT NULL,
    run_id       TEXT    NOT NULL,
    reason       TEXT    NOT NULL CHECK (reason IN ('score', 'second_look', 'blocked')),
    created_at   TEXT    NOT NULL,
    decision     TEXT    CHECK (decision IN ('release', 'drop')),   -- NULL = open
    decided_at   TEXT,
    decided_by   TEXT,
    spans_shown  TEXT                          -- JSON list of span ids displayed
);
ALTER TABLE run ADD COLUMN consult_mode TEXT;

PRAGMA user_version = 11;

COMMIT;
