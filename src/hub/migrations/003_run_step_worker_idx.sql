-- P1/B4 prep: attribute a call to its fan-out worker, so a failed extract names its section.
-- Without it a 429 is "an extract call failed" and no query can say which section to re-run;
-- args_hash does not decode back to a section. Operator ask, 2026-09-21.
ALTER TABLE run_step ADD COLUMN worker_idx INTEGER;

PRAGMA user_version = 3;
