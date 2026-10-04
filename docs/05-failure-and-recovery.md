# Failure, Degradation and Recovery

Goal: every failure lands in a named place, degrades along a fixed ladder, or resumes without re-paying.  
*Requirements: `src/consult/ladder.py`, `src/mcp/consult.py`, `src/readiness.py`, `src/hub/db.py`, `src/cli.py`, `src/hub/schema.sql`.*  

---

## I. Failure matrix

Two rules across the whole matrix: a failed section never fails the paper, and a failure is never silent. It lands in `rejects`, `ingest_section`, `paper_hold`, or `run_step.error`, with a run id.

### 1. Model and transport

| failure | detected by | response | recorded where |
|---|---|---|---|
| fetch 429 | `TransportError.retry_after` | ingest honors `retry_after`, bounded attempts, then `failed` | `run.status` |
| fetch 4xx/5xx; final URL off `{arxiv.org}` | status; `geturl()` host check (`D193`) | ingest `failed`, nothing written, off-host body discarded | `run.status`, `run_step.error` |
| source unparseable | zero spans | hard fail, no `paper` row | `run.status` |
| section extract 429 | `TransportError` | retry inside the section's attempt budget (`MAX_ATTEMPTS`, `02-provider-seam.md` §V) | `run_step` |
| extract exhausts retries | attempt budget | marked hole; the section is retried once on resume | `ingest_section.status='held'` |
| structured output invalid | schema validation | repair once, then reject (ingest) or empty result (consult worker) | `rejects(schema_invalid)` |
| span unresolvable | `validate` | row dropped (ingest); citation dropped and answer marked (consult) | `rejects(unresolvable_span)` |
| provider capability gone | `caps` mismatch | `02-provider-seam.md` §IV | `run_step` degradation stamp |
| provider fatal (401/403, quota) | `CallFailed.fatal` | ingest stops; consult aborts, `ask_hub` returns `is_error model_unavailable`, never a degraded answer | `run.status='failed'` |
| zero successful model calls by judge time | count over the run's own rows | same abort: `model_unavailable: no model call succeeded` | `run.status='failed'` |
| keyless server | `Settings.from_env()` fails at boot | `ask_hub` refused `is_error model_unavailable: <missing names>`; no consult run opens; `hub_status` still answers | none (no run) |
| deep model unavailable at call time | the failed call itself, not readiness | consult ladder (§II) | `run.degradation_rung` |

### 2. Budget and quota

| failure | detected by | response | recorded where |
|---|---|---|---|
| per-run ceiling trip (steps, wall, tokens, usd, unpriced) | `BudgetExceeded` in `BudgetLedger.reserve` | ingest persists completed sections as `partial`; consult reduces to a partial answer | `run.status`, trip reason on the step |
| process USD ceiling | `deny:budget:process_usd` | consult `partial`; `serve` keeps answering `hub_status` (`D176`) | `run_step` |
| `CHRISTINA_PROCESS_MAX_USD` unset on `serve` | `ask_hub` config check | consults refused with a config error | none (no run) |
| shared `rpd` spent | `QuotaExhausted` | run stops; counter resets at the UTC date change (`D175`) | `run_step.error` |
| lookup `rpd` spent, HTTP 429, or `X-RateLimit-Remaining` 0 | `LookupFailed` class `quota` | 0 candidates; OpenAlex fails over to arXiv unless pinned (`D204`) | lookup row `error=quota` |
| quota row inside an evaluation repeat | harness check | repeat marked `voided`, rows kept and excluded from metrics, rerun whole the next UTC day (`D209`); 429s arrived with credits left at ~1 s spacing ([E286](EVIDENCE.md#E286)) | harness result file |

### 3. Hub, role and storage

| failure | detected by | response | recorded where |
|---|---|---|---|
| process killed | absence of a closing row | ingest resumes from checkpoint (§V); a consult is lost unless suspended at `approve`, which is checkpointed and survives | `run.status` stays `running` |
| hub locked / disk full | SQLite error | transaction rolls back, ingest `failed`; consult read fails and `ask_hub` returns an error with the run id | `run.status`, `run_step.error` |
| role mismatch, untagged or stale hub | `open_hub` / `readiness` (`D177`, `D178`) | refuse before any write; message names the fix | `hub_status.hub.role`, `.matches` |
| migration fails midway | `migrate()` raises | transaction rolled back per script; restore the `.backup` file | stderr, backup file |
| dense coverage gap | per-`search_hub` check | `hub_unavailable: embedding coverage n/m`, fails closed, never a silent FTS5 fallback (`D157`) | `run_step.error` on the `search_hub` row |
| embed route down | `CallFailed` on `retrieve.embed` | `embed_unavailable`, fail closed; `low` mode answers `GAP` with a hint naming `medium` (`D183`) | `run_step.error` |
| embed fails during ingest | `CallFailed`, `Denied` (quota, budget) on the `ingest.embed` node | the run ends `partial`; the paper stays committed with `paper.status = 'complete'`; the CLI prints an `EMBED FAILED` block with cause, rows covered n/m and the `christina embed --max-steps ...` retry command; `low` keeps answering the coverage `GAP` until the retry succeeds (`D217`) | `run.partial`, failed `run_step` on `ingest.embed`, log line |
| mode needs unset embed fields | `ask_hub` mode check | `mode_unavailable` before any run opens (`D211`) | none (no run) |

### 4. Screen, review and lookup

| failure | detected by | response | recorded where |
|---|---|---|---|
| screen 403 content filter | `CallFailed` on the screen model | span `blocked`, then `screen.second`, else paper held `blocked` (`D186`) | `paper_hold` |
| screen other failure after one retry per span | `CallFailed` | ingest fails at `screen`, before extract spend, nothing persisted (`D185`); rerun | `run.status` |
| second stage invalid or unavailable | `screen.second` result | paper held `second_look` or `blocked` | `paper_hold` |
| screen model outage | as above | ingests stop at `screen` until the route returns | `run.status` |
| long PDF trips `ingest_max_steps` at `screen` | `budget:steps` | stops before extract spend; rerun with a restated ceiling | `run.status` |
| review interrupted | compare-and-set per paper | no row written; rerun `christina review` (`D188`) | none |
| lookup host unreachable, timeout | `LookupFailed` class `transport` | that query yields 0 candidates, others proceed; OpenAlex fails over to arXiv (`D204`) | lookup row `error`, engine, failover flag |
| lookup 429/503 on arXiv, or after failover | `LookupFailed` | no in-consult retry; `retry_after` recorded | lookup row |
| OpenAlex returns empty | none | no failover; 0 candidates (`D204`) | lookup row |
| lookup malformed, oversize or 3xx | parse and redirect guards (`D193`) | 0 candidates; `error=malformed` or `redirect_refused` | lookup row |
| record with no recoverable arXiv id | `Candidate` validation | record dropped and counted | `output_json` |
| queried id unknown to the engine | `by_id` returns `None` | counted `unindexed` (`D199`) | lookup row |
| query non-ASCII or over 120 characters | schema deny | no network call | `deny:schema` row |
| every lookup failed by transport | propose tail | run suspends so the operator can search at approve (`D199`) | `run.status='suspended'` |
| every lookup failed by deny (schema, budget, quota) | propose tail | run completes `GAP`, no suspend | `run.degradation_rung` |
| `pick` fails or returns no valid index | `pick` row | unresolved suggestions; run completes | `propose`/`pick` rows |
| enrichment finds no record at approve | `enrich` result | prints `enrichment unavailable (<reason>)`; prompt still shown (`D196`, `D207`) | operator terminal |

Rollback of the lookup path is `CHRISTINA_PAPER_LOOKUP=off` (no code change, stamped in `config_version`); the approve loop still works.

---

## II. Consult degradation ladder

`rung()` in `src/consult/ladder.py` is a pure function over a readiness snapshot, evaluated once after the graph has attempted its calls. Order of checks:

```txt
hub_readable?  --no--> UNAVAILABLE
      |yes
budget_remaining? --no--> evidence? --yes--> EXTRACTIVE
      |yes                      |no-------> GAP
judge sufficient? --no--> GAP
      |yes
deep_available?  --yes--> FULL
      |no
cheap_available? --yes--> CHEAP_SYNTH
      |no
evidence? --yes--> EXTRACTIVE
          |no---> GAP

fatal provider failure, or zero successful model calls at judge:
  no rung; run `failed`, `ask_hub` returns is_error model_unavailable
```

| rung | meaning |
|---|---|
| `FULL` | deep-tier synthesis over sufficient evidence |
| `CHEAP_SYNTH` | the deep `synthesize` call failed non-fatally at call time; cheap tier synthesized instead |
| `EXTRACTIVE` | no synthesis: retrieved spans with citations, no prose. Also the rung after a budget trip when any evidence was gathered |
| `GAP` | "the hub cannot answer this" plus the named gaps from `judge`. Also the rung after a budget trip with no evidence. A successful outcome, not an error |
| `UNAVAILABLE` | hub unreadable, and only that |

* **The rung is a field on the response (`degradation_rung`) and `run.degradation_rung`,** never inferred from the answer's shape. A degraded answer that looks like a full answer is the failure mode this exists to prevent.
* **Readiness inputs** (`Readiness` in `ladder.py`): `hub_readable`, `budget_remaining` (`ledger.tripped is None`), `deep_available` and `cheap_available` (start true, drop only when that tier's `synthesize` call fails non-fatally), and `evidence` (at least one span was issued to a worker this run). A budget trip is a fact about spend, not about whether the hub could answer, so it ends `EXTRACTIVE` when spans exist (`D113`).
* **Judge outcomes.** `judge` reports `sufficient`, `insufficient`, or `failed`. Only a parsed `insufficient` verdict naming at least one gap reaches `propose` and the approval interrupt. `failed`, and `insufficient` with no gaps, route straight to `GAP` with no proposals. `judge` runs once; there is no re-plan loop.
* **Worker loop terminators.** A worker ends on `deny:loop` (its repeat memo, threshold `CHRISTINA_CONSULT_LOOP_N`) or on `CHRISTINA_CONSULT_WORKER_MAX_TURNS`. The two are counted separately so a reader can tell which one binds.
* **Hints on `GAP`** (`src/mcp/consult.py`): a `low`-mode `GAP` carries a hint to retry with `medium`; a `GAP` whose every `search_hub` failed on dense coverage says so, because it says nothing about the hub.

---

## III. Checkpoint vs. SQLite transaction

Two independent mechanisms with one ordering rule; neither subsumes the other.

* **The checkpointer is the resume unit.** `checkpoints.db` stores graph state, including the extracted payloads of completed sections, so a resume never re-pays for LLM work. It knows nothing about the hub.
* **The hub transaction is the commit unit.** It runs once, in `persist`, and writes the whole paper, so a partial paper is never readable.
* **Ordering rule:** the hub is written once per paper, at the end, in one transaction. There is no per-section hub write, so the checkpoint and the hub cannot disagree about half a paper.

The one real hazard is a crash between `COMMIT` and the checkpointer recording that `persist` finished. On resume `persist` runs again, made harmless by idempotency, not two-phase commit:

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

`paper.sha256 UNIQUE` makes persist at-least-once and effectively-once. `BEGIN IMMEDIATE` takes the write lock up front rather than discovering it mid-write.

**Crash windows:**  

| window | outcome |
|---|---|
| mid-transaction | SQLite rolls back: no `paper` row, no spine. Run `failed`; the checkpoint still holds extracted payloads, so `--resume` re-runs every node from `fetch` except extracted sections (§V). `consolidate` is re-paid once for a complete paper (a `partial` one skips it) |
| after `COMMIT`, before the checkpoint records `persist` | resume re-runs `persist`; insert conflicts; `changes()==0`; already committed. Zero model tokens ([E87](EVIDENCE.md#E87)) |
| changed source at the same source id | `--resume` re-runs `fetch` through `split` and the re-fetch passes the egress check again. `run_ingest` reads the checkpointed `sha256` as `expected_sha256`; `fetch` refuses on a different hash before `parse` (`D149`). Without `--resume`, a changed source is a second `paper` row (`(source, source_id)` is deliberately not unique: arXiv v1 and v2 are two papers) |
| two concurrent ingests of one paper | `dedupe` catches a committed one; if both are past `dedupe`, `BEGIN IMMEDIATE` serializes them and the second finds `changes()==0`. One run's tokens are wasted; a cross-process run lock is out of scope for one operator |
| re-ingest of a `partial` paper | `christina ingest <target> --replace` deletes the paper's rows and re-inserts in the same transaction. An operator CLI flag, not a tool; no model can reach a delete |
| between spine commit and side-table commit | `rejects`, `suspect_span` and `ingest_section` are written in a second transaction. A crash there loses only report rows (reject counts read low); no committed claim, span or finding is wrong. Regenerated by `--replace` |
| `consolidate` stops early | a budget trip keeps the findings built so far (`D12`), except on a `consolidate`-entry ingest, which fails the run so the paper keeps its findings. A transport failure or an unparseable digest listing fails the run on every path; an empty listing is never read as "no findings" ([E116](EVIDENCE.md#E116)) |

Accepted consequences: the checkpoint can only be behind the hub, never ahead; a resume that finds a `paper` row for its sha256 exits successfully without re-running anything; `ingest_section` is rebuilt from the checkpoint on resume and never consulted for correctness.

---

## IV. WAL and concurrent access

`christina ingest`, `christina serve` and `christina approve` open `hub.db` in WAL mode (`src/hub/db.py`). SQLite's write lock is per database file, not per table: writers serialize on every commit, so every connection sets `PRAGMA busy_timeout` from `CHRISTINA_BUSY_TIMEOUT_MS` (required, no default) and every write transaction stays short. `persist` is the longest, and is one paper.

* **Readers never block.** A consult read during an ingest commit sees the pre-commit snapshot.
* **`serve` holds no read transaction across an `await`** (autocommit reads only); a long-lived reader starves the WAL checkpoint and grows the `-wal` file without bound.
* **`checkpoints.db` has up to three writers:** `ingest`'s section checkpoints, `serve` checkpointing every consult from its first node, and `approve` opening the same file to resume a suspended consult. The same rules apply.
* **`foreign_keys` and `busy_timeout` are per-connection;** `connect()` sets both on every open.

---

## V. Resume semantics

`christina ingest <target> --resume <run_id>` restores graph state from `checkpoints.db`. Sections with `status='extracted'` are not re-run. Sections with `status='held'` are retried (the failure may have been transient); a section that holds twice stays held and the paper commits `partial`. Prior egress approvals are not carried forward. A resume is a new `run` row with `resumed_from` set, so its token columns are its own and "resume pays nothing twice" is a column read, not a subtraction.

**Measured:** a resume after the fix paid for only the 5 incomplete sections: 10 steps vs 16 cold, 0 tokens for 3 finished sections ([E86](EVIDENCE.md#E86)). Before the fix, completed fan-out workers sat in pending writes and the resume re-paid the whole paper ([E85](EVIDENCE.md#E85)). A crash after commit resumes as a no-op ([E87](EVIDENCE.md#E87)). A run checkpointed after `persist` resumes into `embed` alone: no extract call is repeated, and the fill is idempotent by `content_sha256` (`D217`).

**A `--resume` refuses before any network call when the target does not match.** The CLI compares `args.resume`'s stored `run.target` to the invoked `<target>` and exits 2 before `start_run` on a mismatch (`D149`).

**SIGTERM closes the row honestly.** The handler raises `SystemExit(128 + signum)` (143 for `SIGTERM`); the existing `finally` closes the row `failed` with `ended_at` set, and a log line names the signal (`D148`). SIGINT keeps Python's default. A SIGTERM mid-superstep may lose that superstep's checkpoint writes, as `kill -9` would; `--resume` re-pays only that superstep's sections.

**A consult's suspended-run resume, `christina approve <run_id>`, is a separate path:** a suspended consult is a checkpointed `interrupt()`, not a section-level checkpoint.

* **Never resume twice.** The command checks the hub row before touching the checkpoint. An unknown `run_id` is `no_such_run`; one that is not a `kind='consult'` row with `status='suspended'` is `nothing_pending`. A status compare-and-set (`suspended -> approving`) guards two concurrent `approve` calls; the loser reads `nothing_pending` rather than replaying the winner's selection, which the checkpointer alone would do ([E128](EVIDENCE.md#E128)).
* **EOF or Ctrl-C at the y/n prompt restores `suspended`.** The operator aborted before approving anything; a later `christina approve <run_id>` can try again.
* **An unrestorable checkpoint is refused, not repaired.** If `aget_state()` cannot restore state under the resuming code (a different `code_rev` with a different node set or state shape), the command logs, refuses with `nothing_pending`, and restores the row to `suspended` so a matching build can retry.
* **A crash during or after the resume leaves the row `approving`,** the one lifecycle state with no automatic recovery. A manual reset is required, safe only because the interrupt is still pending in `checkpoints.db`:

  ```sql
  UPDATE run SET status = 'suspended' WHERE id = '<run_id>' AND status = 'approving';
  ```

* **Prompt wait time is not charged to the resume's budget.** The resume builds a fresh `TrajectoryBudget` after the operator has answered every y/n.
* **A detached child ingest that fails still shows up.** Its own `run` row (`kind='ingest'`, `parent_run_id` = the resume run) records its status, and its log file (named by its run id, beside `checkpoints.db`) carries what it printed. A child that dies before `start_run` leaves no row; `approve` prints the log path for every child so a silent early death is traceable.

---

## VI. Health and readiness

`christina serve` exposes both, split because an orchestrator's "restart this?" and the ladder's "can it serve `FULL`?" are different questions (`D15`).

| probe | covers | touches the hub |
|---|---|---|
| health | process alive, event loop responsive | never |
| readiness (`src/readiness.py`) | per dependency: `settings` (missing `CHRISTINA_*` names, key presence), `hub` (exists, openable, `user_version` vs `EXPECTED_USER_VERSION`, FTS5 index, role tag vs `CHRISTINA_HUB_ROLE`, open holds), `cheap` and `deep` tiers (configured, never called), `modes_available`, `aliases` | read-only open, never creates, migrates or writes |

Readiness reports each dependency separately, not a rolled-up boolean, so "hub missing" is distinguishable from "no provider configured". `hub_readable` and the tier flags are the ladder's inputs; `budget_remaining` is run-scoped and absent by design.

**Transport:** one function, exposed as the MCP tool `hub_status()` and as `christina status`. No HTTP side channel; an MCP server over stdio has no port.

---

## VII. Dense fill and hub migration

* **`christina embed` is idempotent.** Ingest embeds each new paper itself (`D217`); this command is the backfill and model-change tool and the retry after an `EMBED FAILED` ingest. It fills stale-or-missing `embedding` rows only. A row whose `content_sha256` no longer matches the spine (an updated claim after `--replace`) is refreshed; re-running against a fully covered hub writes nothing. It takes the same required `--max-steps`/`--max-wall-s`/`--max-tokens` (and optional `--max-usd`) as `ingest` and `consolidate`. Measured: 605/605 spine rows for $0.00031734 ([E224](EVIDENCE.md#E224)), 2,483/2,483 rows for $0.00145 on the main hub ([E262](EVIDENCE.md#E262)).
* **`christina migrate <backup-path>` is the only migrator** (`D178`). It takes a `.backup` first, always, applies pending numbered scripts (current `EXPECTED_USER_VERSION` is 11) one transaction per script, and tags an untagged file. A tag that differs from `CHRISTINA_HUB_ROLE` is refused before anything is written. A migration of one dev hub left every table's row count unchanged and integrity `ok` ([E253](EVIDENCE.md#E253)).
* **A stale hub is never migrated implicitly.** `open_hub` refuses a file not at the expected version, so a migration cannot run unplanned and unbacked-up at the first `serve` or `ask`.
* **Fill target and working hub are never the same file mid-fill.** Embedding rows copy into the working hub by `ATTACH` and `INSERT INTO embedding SELECT *`, never by a second independent fill (`D158`; `04-data-model.md`).

**Verify:** kill `christina ingest` mid-run with `SIGTERM` after at least one section has completed; `--resume` on the same run must record zero tokens for the completed sections and persist a paper whose completed sections match what ran before the kill.
