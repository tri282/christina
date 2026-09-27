-- D131: `run.issued_ids`, the executor's identity set (paper/claim/span/finding ids) serialised by
-- `serve` at session close. Persisted so an arm B eval session (D131-D134) can be scored on the
-- `issued` term after the process that issued the ids has exited. Nullable: NULL means never
-- written (a plain consult run, or a session killed before close), never "empty set".
ALTER TABLE run ADD COLUMN issued_ids TEXT;

PRAGMA user_version = 9;
