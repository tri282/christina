-- P1 step 7: the resume unit's queryable face (docs/04-data-model.md §II.4).
-- Derived state: rebuilt from the run's own results, never consulted for correctness. The queryable
-- face of the resume unit, so "which sections held?" needs no checkpoint blob (docs/04-data-model.md
-- §II.4). paper_id is NULL for a run that held everything and committed no paper.
CREATE TABLE ingest_section (
    run_id         TEXT    NOT NULL REFERENCES run(id),
    paper_id       INTEGER REFERENCES paper(id) ON DELETE CASCADE,
    idx            INTEGER NOT NULL,
    name           TEXT    NOT NULL,
    status         TEXT    NOT NULL CHECK (status IN ('pending', 'extracted', 'failed', 'held')),
    checkpoint_ref TEXT    NOT NULL,   -- the checkpointer thread id, i.e. the ORIGINAL run's id
    created_at     TEXT    NOT NULL,
    PRIMARY KEY (run_id, idx)
);
CREATE INDEX ingest_section_paper_idx ON ingest_section(paper_id);

PRAGMA user_version = 2;
