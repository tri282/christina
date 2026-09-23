-- `finding.title` (D72) and `rejects.kind` gains `oversize_support` (D71). `finding` is empty at
-- this point on every path that reaches here (005 dropped its 62 rows), so `title` is NOT NULL with
-- no backfill question — SQLite still requires a DEFAULT on a NOT NULL column added by ALTER TABLE
-- regardless of row count; the default is never read since every future insert supplies a title.
ALTER TABLE finding ADD COLUMN title TEXT NOT NULL DEFAULT '';

-- rejects is rebuilt again (as 004/005 did): rows and rejects_run_idx preserved, kind gains the
-- oversize-support discard (D71: a finding whose support exceeds 12 claims after the disjointness
-- guard is dropped, not persisted).
CREATE TABLE rejects_new (
    id           INTEGER PRIMARY KEY,
    paper_id     INTEGER REFERENCES paper(id) ON DELETE CASCADE,
    run_id       TEXT    NOT NULL REFERENCES run(id),
    node         TEXT    NOT NULL,
    kind         TEXT    NOT NULL CHECK (kind IN ('unresolvable_span', 'schema_invalid',
                                                  'empty_extraction', 'duplicate_claim',
                                                  'unresolved_support', 'number_not_in_support',
                                                  'verbatim_mismatch', 'overlapping_support',
                                                  'oversize_support')),
    payload_json TEXT    NOT NULL,
    reason       TEXT    NOT NULL,
    created_at   TEXT    NOT NULL
);
INSERT INTO rejects_new SELECT * FROM rejects;
DROP TABLE rejects;
ALTER TABLE rejects_new RENAME TO rejects;
CREATE INDEX rejects_run_idx ON rejects(run_id);

PRAGMA user_version = 6;
