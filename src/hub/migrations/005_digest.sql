-- The digest layer (D60, D61, D63): `kind` becomes text provenance (verbatim|synthesized), `role`
-- is the reader-facing four-value set, `tier` is dropped, and one claim resolves to at most one
-- finding (a unique index on finding_claim.claim_id). The 62 rows from the superseded tier design
-- are not carried over (D61); they are preserved in hub.db.pre-d60 and in the run/run_step rows
-- that produced them.
DROP TABLE finding_claim;
DROP TABLE finding;

CREATE TABLE finding (
    id                 INTEGER PRIMARY KEY,
    paper_id           INTEGER NOT NULL REFERENCES paper(id) ON DELETE CASCADE,
    text               TEXT    NOT NULL,
    kind               TEXT    NOT NULL CHECK (kind IN ('verbatim', 'synthesized')),
    role               TEXT    NOT NULL CHECK (role IN ('problem', 'approach', 'result', 'limitation')),
    rules_version      TEXT    NOT NULL,
    run_id             TEXT    NOT NULL REFERENCES run(id),
    canonical_claim_id INTEGER REFERENCES claim(id),
    CHECK ((kind = 'verbatim') = (canonical_claim_id IS NOT NULL))
);
CREATE INDEX finding_paper_idx ON finding(paper_id);

-- Support set, PK both columns; the unique index is D63's backstop, one claim in at most one
-- finding, structural rather than trusted.
CREATE TABLE finding_claim (
    finding_id INTEGER NOT NULL REFERENCES finding(id) ON DELETE CASCADE,
    claim_id   INTEGER NOT NULL REFERENCES claim(id),
    PRIMARY KEY (finding_id, claim_id)
);
CREATE UNIQUE INDEX finding_claim_claim_idx ON finding_claim(claim_id);

-- rejects is rebuilt again (as 004 did): rows and rejects_run_idx preserved, kind gains the two
-- mechanical checks the digest guard and the verbatim equality check can raise (D61, D63).
CREATE TABLE rejects_new (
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
INSERT INTO rejects_new SELECT * FROM rejects;
DROP TABLE rejects;
ALTER TABLE rejects_new RENAME TO rejects;
CREATE INDEX rejects_run_idx ON rejects(run_id);

PRAGMA user_version = 5;
