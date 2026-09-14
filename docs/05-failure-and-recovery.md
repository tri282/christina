# Failure, Degradation and Recovery

## I. Failure matrix

| failure | detected by | ingest behavior | consult behavior |
|---|---|---|---|
| fetch 429 | `TransportError.retry_after` | honor `retry_after`, bounded attempts, then `failed` | n/a |
| fetch 4xx/5xx | status | `failed`, nothing written | n/a |
| source unparseable | zero spans | hard fail, no `paper` row | n/a |
| section extract 429 | `TransportError` | retry within the section's attempt budget | same, per worker |
| section extract exhausts retries | attempt budget | marked hole, `ingest_section.status='held'` | worker returns empty w/ reason |
| structured output invalid | schema validation | repair once, then `rejects(schema_invalid)` | repair once, then empty |
| span unresolvable | `validate` | `rejects(unresolvable_span)`, row dropped | citation dropped, answer marked |
| provider capability gone | `caps` mismatch | see `02-provider-seam.md` §IV | same |
| budget trip | `BudgetTripped` | persist completed sections, `partial` | reduce partial, `partial=true` |
| wall-clock trip | budget | same | same |
| process killed | absence | resume from checkpoint (§III) | run lost unless suspended at `approve_fetch`, which is checkpointed and survives; other consults are cheap and are not resumed |
| hub locked / disk full | SQLite error | transaction rolls back, `failed` | read fails, `ask_hub` returns an error with the run id |
| deep model unavailable | adapter | n/a | degradation ladder (§II) |

Two rules across the whole matrix: **a failed section never fails the paper**, and **a failure is never
silent** — it lands in `rejects`, `ingest_section`, or `run_step.error`, with a run id.

## II. Consult degradation ladder

Ordered, fixed, written as a pure function over a readiness snapshot:

```txt
1. FULL         deep synthesis over sufficient evidence
2. CHEAP_SYNTH  cheap-tier synthesis (deep tier unavailable, or its lease denied while a cheap lease is still grantable)
3. EXTRACTIVE   no synthesis: the retrieved spans with their citations, no prose
4. GAP          "the hub cannot answer this", plus the named gaps from judge
5. UNAVAILABLE  hub unreadable
```

The rung is a **field on the response and a column on `run`**, never inferred from the answer's shape —
a degraded answer that looks like a full answer is the failure mode this exists to prevent. `GAP` is a
successful outcome, not an error: the hub saying so is the promise, not fetching on its own.

Readiness inputs: `hub_readable`, `deep_available`, `cheap_available`, `budget_remaining`. Health
("should this process restart?") and readiness ("can it serve rung 1 right now?") are separate probes
over the same state — see §IV.

## III. Checkpoint vs. SQLite transaction

Two independent mechanisms with one ordering rule; neither subsumes the other.

* **The checkpointer is the resume unit.** It stores graph state — critically, the *extracted payloads*
  of completed sections — so a resume never re-pays for LLM work. It knows nothing about the hub.
* **The hub transaction is the commit unit.** It runs once, in `persist`, and writes the whole paper. Its
  purpose is that a partial paper is never readable.
* **The ordering rule:** the hub is written exactly once per paper, at the end, in one transaction. There
  is no per-section hub write, so there is no window in which the checkpoint and the hub can disagree
  about half a paper.

The one real hazard is a crash between `COMMIT` and the checkpointer recording that `persist` finished.
On resume, `persist` runs again — made harmless by **idempotency, not two-phase commit**:

```sql
-- schematic
BEGIN IMMEDIATE;
  -- --replace only: DELETE FROM paper WHERE sha256 = :sha;  (cascades the spine)
  INSERT INTO paper(id, ..., sha256, status) VALUES (:paper_id, ..., :sha, :final)
    ON CONFLICT(sha256) DO NOTHING;
  -- changes() == 0: a prior run committed this paper. ROLLBACK, record
  -- run_step 'persist:already-committed', run.status = 'complete'. Nothing else runs.
  ... insert spans, claims, methods, mentions, prose, rejects, suspect_span ...
  ... entity: INSERT ... ON CONFLICT(canonical_name, kind) DO NOTHING, then SELECT id ...
COMMIT;
```

`paper.sha256 UNIQUE` alone makes persist at-least-once *and* effectively-once. The row is inserted and
finalized inside one transaction, so no other transaction can ever observe an intermediate state to
re-enter, and `BEGIN IMMEDIATE` takes the write lock up front rather than discovering it mid-write.

Crash windows, walked:

* **Mid-transaction** — SQLite rolls back; no `paper` row, no spine, no `rejects`. The run is `failed`
  with the error on `run_step`; the checkpoint still holds the extracted payloads, so `--resume` re-runs
  only `persist`.
* **After `COMMIT`, before the checkpoint records `persist`** — resume re-runs `persist`; the insert
  conflicts; `changes()==0`; already-committed. Zero model tokens spent.
* **Changed source at the same source id** — invisible to `--resume`, which restores `fetch`/`parse`
  output from the checkpoint and never re-fetches. Started fresh, it is a different `sha256` and a
  second `paper` row (`(source, source_id)` is deliberately not unique: arXiv v1 and v2 are two papers).
* **Two concurrent ingests of one paper** — `dedupe` catches the case where one already committed; if
  both are past `dedupe`, `BEGIN IMMEDIATE` serializes them and the second finds `changes()==0`. One
  run's tokens are wasted. Accepted; a cross-process run lock is not built for a one-operator system.
* **Re-ingest of a `partial` paper to fill holes** — `christina ingest <target> --replace` deletes the
  paper's rows and re-inserts inside the same transaction. It is an operator CLI flag, not a tool; no
  model can reach a delete.

Consequences accepted: the checkpoint can only be *behind* the hub, never ahead (safe, because the
recovery action — re-run persist — is a no-op); a resume that finds a `paper` row for its sha256 exits
successfully without re-running anything; `ingest_section` is rebuilt from the checkpoint on resume and
never consulted for correctness.

## IV. WAL and concurrent access

Both `christina ingest` and `christina serve` open `hub.db` in WAL mode. SQLite's write lock is **per
database file, not per table**: the two writers serialize on every commit, so both connections set
`PRAGMA busy_timeout` (config, no default) and every write transaction is kept short — `persist` is the
longest, and is one paper. Readers never block: a consult read during an ingest commit sees the
pre-commit snapshot. `serve` never holds a read transaction open across an `await` (autocommit reads
only), because a long-lived reader is what starves the WAL checkpoint and grows the `-wal` file without
bound. The same rules apply to `checkpoints.db`, which also has two writers once a consult run can
suspend at an approval.

## V. Resume semantics

`christina ingest <target> --resume <run_id>` restores graph state from `checkpoints.db`. Sections with
`status='extracted'` are not re-run. Sections with `status='held'` **are** retried on resume (the
failure may have been transient); a section that holds twice stays held and the paper commits `partial`.
Prior egress approvals are not carried forward. A resume is a **new `run` row** with `resumed_from` set,
so its token columns are its own — the P1 resume-pays-nothing-twice check is a column read, not a
subtraction.

## VI. Health and readiness

`christina serve` exposes both, split because an orchestrator's "restart this?" and the degradation
ladder's "can it serve rung 1?" are different questions:

* **health** — process alive, event loop responsive. Never touches the hub.
* **readiness** — `hub.db` openable, schema version matches, FTS5 index present, at least one adapter
  bound per tier. Reports each dependency separately, not a rolled-up boolean — a rolled-up boolean makes
  "hub missing" indistinguishable from "no provider configured."

Transport: one readiness function, exposed twice — MCP tool `hub_status()` and CLI subcommand
`christina status`. No HTTP side-channel: an MCP server over stdio has no port and nothing on this
machine polls one.

**Verify:** kill `christina ingest` mid-run (`SIGTERM`) after at least one section has completed; `--resume`
on the same run must record zero cheap-tier tokens and must persist a paper whose completed sections
match what ran before the kill.
