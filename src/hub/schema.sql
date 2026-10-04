-- hub.db schema, version 11. See docs/04-data-model.md.
-- citation, author and embedding tables are out of scope by decision, not omission.

PRAGMA user_version = 11;

-- ---------------------------------------------------------------- spine

CREATE TABLE paper (
    id            INTEGER PRIMARY KEY,
    source        TEXT    NOT NULL,
    source_id     TEXT    NOT NULL,
    source_format TEXT    NOT NULL CHECK (source_format IN ('html', 'latex', 'pdf')),
    title         TEXT    NOT NULL,
    year          INTEGER,
    sha256        TEXT    NOT NULL UNIQUE,          -- ingest idempotency key
    ingested_at   TEXT    NOT NULL,
    status        TEXT    NOT NULL CHECK (status IN ('complete', 'partial'))
);

-- Written once at persist, never re-derived (D21).
CREATE TABLE doc_text (
    paper_id          INTEGER PRIMARY KEY REFERENCES paper(id) ON DELETE CASCADE,
    text              TEXT    NOT NULL,
    extractor         TEXT    NOT NULL,
    extractor_version TEXT    NOT NULL,
    chars             INTEGER NOT NULL CHECK (chars = length(text))
);

-- locator/locator_kind are presentational; char_start/char_end are authoritative (D21).
-- The length CHECK is the schema-level half of doc_text.text[char_start:char_end] == span.text;
-- the full equality is asserted by the span resolver.
CREATE TABLE span (
    id           INTEGER PRIMARY KEY,
    paper_id     INTEGER NOT NULL REFERENCES paper(id) ON DELETE CASCADE,
    locator_kind TEXT    NOT NULL CHECK (locator_kind IN ('page', 'section', 'element')),
    locator      TEXT    NOT NULL,
    char_start   INTEGER NOT NULL CHECK (char_start >= 0),
    char_end     INTEGER NOT NULL,
    text         TEXT    NOT NULL,
    CHECK (char_end > char_start),
    CHECK (length(text) = char_end - char_start)
);
CREATE INDEX span_paper_idx ON span(paper_id);

-- char_start/char_end are the row's OWN extent in doc_text, from locate() (P1-F7). A span is
-- page-sized, so "the cited span contains the assertion" is nearly free; the extent is what makes a
-- citation resolve to the sentence and what lets recall be scored on position.
CREATE TABLE claim (
    id         INTEGER PRIMARY KEY,
    paper_id   INTEGER NOT NULL REFERENCES paper(id) ON DELETE CASCADE,
    text       TEXT    NOT NULL,
    kind       TEXT    NOT NULL CHECK (kind IN ('result', 'assertion', 'limitation')),
    span_id    INTEGER NOT NULL REFERENCES span(id) ON DELETE CASCADE,
    char_start INTEGER,
    char_end   INTEGER,
    CHECK (char_start IS NULL OR char_end > char_start)
);
CREATE INDEX claim_paper_idx ON claim(paper_id);

CREATE TABLE method (
    id          INTEGER PRIMARY KEY,
    paper_id    INTEGER NOT NULL REFERENCES paper(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    description TEXT    NOT NULL,
    span_id     INTEGER NOT NULL REFERENCES span(id) ON DELETE CASCADE,
    char_start  INTEGER,
    char_end    INTEGER,
    CHECK (char_start IS NULL OR char_end > char_start)
);
CREATE INDEX method_paper_idx ON method(paper_id);

-- The only cross-paper key; ingests converge here via ON CONFLICT DO NOTHING at persist (D7).
CREATE TABLE entity (
    id             INTEGER PRIMARY KEY,
    canonical_name TEXT    NOT NULL,
    kind           TEXT    NOT NULL CHECK (kind IN ('model', 'dataset', 'metric', 'technique')),
    UNIQUE (canonical_name, kind)
);

-- A mention's extent is NULL when its surface form could not be located: unlike a claim, a mention
-- that does not anchor still belongs to the section it was read from, so the row survives (nodes.py).
CREATE TABLE mention (
    entity_id  INTEGER NOT NULL REFERENCES entity(id),
    paper_id   INTEGER NOT NULL REFERENCES paper(id) ON DELETE CASCADE,
    span_id    INTEGER NOT NULL REFERENCES span(id) ON DELETE CASCADE,
    surface    TEXT    NOT NULL,
    char_start INTEGER,
    char_end   INTEGER,
    PRIMARY KEY (entity_id, paper_id, span_id),
    CHECK (char_start IS NULL OR char_end > char_start)
);
CREATE INDEX mention_paper_idx ON mention(paper_id);

CREATE TABLE prose (
    paper_id INTEGER NOT NULL REFERENCES paper(id) ON DELETE CASCADE,
    section  TEXT    NOT NULL,
    markdown TEXT    NOT NULL,
    PRIMARY KEY (paper_id, section)
);

-- Consolidated over claims, not spine (D46). Never in claim, never re-extracted; the only DELETE
-- reaching it outside a paper cascade is the consolidate-entry replace branch (D47 B). `kind` is
-- text provenance (verbatim = byte-equal to its canonical claim, synthesized = model-written over
-- >= 2 claims); `role` is the reader-facing four-value set, model-supplied, report-only (D61).
CREATE TABLE finding (
    id                 INTEGER PRIMARY KEY,
    paper_id           INTEGER NOT NULL REFERENCES paper(id) ON DELETE CASCADE,
    text               TEXT    NOT NULL,
    title              TEXT    NOT NULL DEFAULT '',                                   -- D72, model-supplied, report-only
    kind               TEXT    NOT NULL CHECK (kind IN ('verbatim', 'synthesized')),
    role               TEXT    NOT NULL CHECK (role IN ('problem', 'approach', 'result', 'limitation')),
    rules_version      TEXT    NOT NULL,
    run_id             TEXT    NOT NULL REFERENCES run(id),
    canonical_claim_id INTEGER REFERENCES claim(id),                                  -- nullable, verbatim only
    CHECK ((kind = 'verbatim') = (canonical_claim_id IS NOT NULL))
);
CREATE INDEX finding_paper_idx ON finding(paper_id);

-- Support set, PK both columns; both FKs NOT NULL, cascade from finding (D46). The unique index is
-- D63's backstop: one claim resolves to at most one finding, a DB constraint, not trusted app code.
CREATE TABLE finding_claim (
    finding_id INTEGER NOT NULL REFERENCES finding(id) ON DELETE CASCADE,
    claim_id   INTEGER NOT NULL REFERENCES claim(id),
    PRIMARY KEY (finding_id, claim_id)
);
CREATE UNIQUE INDEX finding_claim_claim_idx ON finding_claim(claim_id);

-- No spine_fts row for finding.text (D52 item 4).

-- ---------------------------------------------------------------- search
--
-- One plain FTS5 table over all three sources: the Retriever (D23) ranks them against one query.
-- The tokenizer is answer-affecting and part of what `retriever` stamps.
CREATE VIRTUAL TABLE spine_fts USING fts5(
    text,
    kind     UNINDEXED,   -- claim | method | prose
    ref_id   UNINDEXED,   -- claim.id | method.id | prose.section
    paper_id UNINDEXED,
    tokenize = 'porter unicode61 remove_diacritics 2'
);

-- Triggers, not writes in persist: ON DELETE CASCADE fires DELETE triggers regardless of
-- recursive_triggers (P0-F4), so --replace stays one delete and no path can leave a stale row.
CREATE TRIGGER claim_ai AFTER INSERT ON claim BEGIN
    INSERT INTO spine_fts (text, kind, ref_id, paper_id)
    VALUES (new.text, 'claim', new.id, new.paper_id);
END;
CREATE TRIGGER claim_ad AFTER DELETE ON claim BEGIN
    DELETE FROM spine_fts WHERE kind = 'claim' AND ref_id = old.id AND paper_id = old.paper_id;
END;
CREATE TRIGGER claim_au AFTER UPDATE ON claim BEGIN
    DELETE FROM spine_fts WHERE kind = 'claim' AND ref_id = old.id AND paper_id = old.paper_id;
    INSERT INTO spine_fts (text, kind, ref_id, paper_id)
    VALUES (new.text, 'claim', new.id, new.paper_id);
END;

CREATE TRIGGER method_ai AFTER INSERT ON method BEGIN
    INSERT INTO spine_fts (text, kind, ref_id, paper_id)
    VALUES (new.description, 'method', new.id, new.paper_id);
END;
CREATE TRIGGER method_ad AFTER DELETE ON method BEGIN
    DELETE FROM spine_fts WHERE kind = 'method' AND ref_id = old.id AND paper_id = old.paper_id;
END;
CREATE TRIGGER method_au AFTER UPDATE ON method BEGIN
    DELETE FROM spine_fts WHERE kind = 'method' AND ref_id = old.id AND paper_id = old.paper_id;
    INSERT INTO spine_fts (text, kind, ref_id, paper_id)
    VALUES (new.description, 'method', new.id, new.paper_id);
END;

-- prose.ref_id is the section name, unique only within a paper, so every clause carries paper_id.
CREATE TRIGGER prose_ai AFTER INSERT ON prose BEGIN
    INSERT INTO spine_fts (text, kind, ref_id, paper_id)
    VALUES (new.markdown, 'prose', new.section, new.paper_id);
END;
CREATE TRIGGER prose_ad AFTER DELETE ON prose BEGIN
    DELETE FROM spine_fts WHERE kind = 'prose' AND ref_id = old.section AND paper_id = old.paper_id;
END;
CREATE TRIGGER prose_au AFTER UPDATE ON prose BEGIN
    DELETE FROM spine_fts WHERE kind = 'prose' AND ref_id = old.section AND paper_id = old.paper_id;
    INSERT INTO spine_fts (text, kind, ref_id, paper_id)
    VALUES (new.markdown, 'prose', new.section, new.paper_id);
END;

-- ---------------------------------------------------------------- operational

-- The extraction-quality metric; run_id gives it a denominator across re-ingests.
CREATE TABLE rejects (
    id           INTEGER PRIMARY KEY,
    paper_id     INTEGER REFERENCES paper(id) ON DELETE CASCADE,  -- null before any paper committed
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
CREATE INDEX rejects_run_idx ON rejects(run_id);

-- One row per (span, rule) hit; a span may have several.
CREATE TABLE suspect_span (
    span_id      INTEGER NOT NULL REFERENCES span(id) ON DELETE CASCADE,
    run_id       TEXT    NOT NULL REFERENCES run(id),
    rule         TEXT    NOT NULL,
    matched_text TEXT    NOT NULL,
    severity     TEXT    NOT NULL,
    created_at   TEXT    NOT NULL,
    PRIMARY KEY (span_id, rule)
);

-- D187: per-span screen trail, one row per stage (jev, second).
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

-- D187: an open (decision NULL) or dropped hold excludes the paper from every read path.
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

-- Tokens are split by tier and never pooled. usd_notional_unpriced disambiguates a NULL
-- usd_notional from "not yet written".
CREATE TABLE run (
    id                       TEXT    PRIMARY KEY,
    kind                     TEXT    NOT NULL CHECK (kind IN ('ingest', 'consult', 'eval', 'session', 'embed')),
    target                   TEXT    NOT NULL,
    started_at               TEXT    NOT NULL,
    ended_at                 TEXT,
    status                   TEXT    NOT NULL,
    steps                    INTEGER NOT NULL DEFAULT 0,
    -- Rows the model offered, per kind: the reject rate's denominator, which P0 had to reconstruct
    -- as a lower bound because it was logged and never stored (P0-D5).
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
    -- The run that opened this one: session -> consult, resume -> spawned ingest (D106).
    parent_run_id            TEXT    REFERENCES run(id),
    -- The executor's issued-id set at session close, JSON {"paper":[...],...} sorted ints (D131).
    issued_ids               TEXT,
    consult_mode             TEXT
);

-- A model call is a step too (tool='model.complete'). decide_version/checks_applied stamp which
-- decide() steps were live (D24).
CREATE TABLE run_step (
    run_id              TEXT    NOT NULL REFERENCES run(id) ON DELETE CASCADE,
    seq                 INTEGER NOT NULL,
    node                TEXT    NOT NULL,
    tool                TEXT    NOT NULL,
    args_hash           TEXT    NOT NULL,
    -- The fan-out worker, i.e. the section index; NULL for a linear node. Without it a failed
    -- extract is "a call failed" and no query can say which section to re-run.
    worker_idx          INTEGER,
    decision            TEXT    NOT NULL CHECK (
                            decision IN ('allow', 'allow:memo', 'needs_approval', 'approved', 'rejected')
                            OR decision LIKE 'deny:%'),
    decide_version      TEXT    NOT NULL,
    checks_applied      TEXT    NOT NULL,
    tier                TEXT,
    model               TEXT,
    prompt_id           TEXT,
    prompt_version      TEXT,
    prompt_tokens       INTEGER,
    completion_tokens   INTEGER,
    usage_estimated     INTEGER NOT NULL DEFAULT 0 CHECK (usage_estimated IN (0, 1)),
    usd_actual          REAL,
    usd_notional        REAL,
    degraded_capability TEXT,
    latency_ms          INTEGER,  -- holds fractional ms as REAL (INTEGER affinity keeps non-integral values)
    error               TEXT,
    created_at          TEXT    NOT NULL,
    args_json           TEXT,  -- granular READ tools, allow rows only (D160)
    result_refs         TEXT,  -- search_hub allow rows, rank order
    upstream            TEXT,  -- router-reported host
    PRIMARY KEY (run_id, seq)
);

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
