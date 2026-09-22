-- The finding layer (D46, D48) and rejects.kind gains two mechanical reject kinds (D52).
-- rejects is rebuilt because SQLite cannot ALTER a CHECK constraint in place; rows, columns and
-- rejects_run_idx are preserved (the only index on the table).

CREATE TABLE finding (
    id                 INTEGER PRIMARY KEY,
    paper_id           INTEGER NOT NULL REFERENCES paper(id) ON DELETE CASCADE,
    text               TEXT    NOT NULL,
    kind               TEXT    NOT NULL CHECK (kind IN ('dedupe', 'merge')),          -- D48
    tier               INTEGER NOT NULL CHECK (tier IN (1, 2, 3)),
    rules_version      TEXT    NOT NULL,
    run_id             TEXT    NOT NULL REFERENCES run(id),
    canonical_claim_id INTEGER REFERENCES claim(id)                                   -- nullable, dedupe only
);
CREATE INDEX finding_paper_idx ON finding(paper_id);

-- Support set, PK both columns; both FKs NOT NULL, cascade from finding (D46).
CREATE TABLE finding_claim (
    finding_id INTEGER NOT NULL REFERENCES finding(id) ON DELETE CASCADE,
    claim_id   INTEGER NOT NULL REFERENCES claim(id),
    PRIMARY KEY (finding_id, claim_id)
);

-- No spine_fts row for finding.text (D52 item 4).

CREATE TABLE rejects_new (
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
INSERT INTO rejects_new SELECT * FROM rejects;
DROP TABLE rejects;
ALTER TABLE rejects_new RENAME TO rejects;
CREATE INDEX rejects_run_idx ON rejects(run_id);

PRAGMA user_version = 4;
