-- D106: `run.parent_run_id`, the run that opened this one (session -> consult, resume -> spawned
-- ingest). A nullable REFERENCES column is the one shape ADD COLUMN admits with foreign_keys ON,
-- so this is not a parent-table rebuild.
ALTER TABLE run ADD COLUMN parent_run_id TEXT REFERENCES run(id);

PRAGMA user_version = 8;
