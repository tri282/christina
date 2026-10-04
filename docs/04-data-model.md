# Data Model

Goal: what `hub.db` holds, which invariants the schema enforces, and which version ids stamp every run.  
*Source of truth: `src/hub/schema.sql`, `src/hub/migrations/`, `src/hub/db.py`.*  

Two SQLite files per hub: `hub.db` (spine, prose, FTS5, every operational table) and `checkpoints.db` (the LangGraph checkpointer's own schema, see §IV.3). Both run WAL with `busy_timeout` and `foreign_keys=ON`, set per connection in `src/hub/db.py:connect`.

---

## I. The spine

```txt
                          +-----------+
                          |   paper   |  sha256 UNIQUE, status complete|partial
                          +-----+-----+
          cascade on delete     |
      +------------+------------+-------------+-------------+
      |            |            |             |             |
 +----v----+  +----v----+  +----v----+   +----v----+   +----v----+
 | doc_text|  |  span   |  |  prose  |   | finding |   |embedding|
 +---------+  +----+----+  +----+----+   +----+----+   +---------+
                   ^            |             |
        span_id    |   FTS5     v             | finding_claim
        NOT NULL   |      spine_fts           v (UNIQUE claim_id)
      +------------+------------+        +----+----+
      |            |            |        |  claim  |
 +----+----+  +----+----+  +----+----+   +---------+
 |  claim  |  | method  |  | mention |
 +---------+  +---------+  +----+----+
                                |
                           +----v----+
                           | entity  |  (canonical_name, kind) UNIQUE, cross-paper
                           +---------+
```

**Spine tables:**  

| table | key columns | invariant |
|---|---|---|
| `paper` | `sha256` UNIQUE, `source_format` html/latex/pdf, `status` complete/partial | `sha256` is the ingest idempotency key. `status` is closed: `partial` means committed with a marked hole. The only writer is `persist`, in one transaction, so no pre-commit state is observable; a failed run is a fact about `run.status`. |
| `doc_text` | `paper_id` PK, `text`, `extractor`, `extractor_version`, `chars` | Written once at persist, never re-derived (`D21`). `chars = length(text)` is a CHECK. |
| `span` | `locator_kind` page/section/element, `locator`, `char_start`, `char_end`, `text` | `char_*` index `doc_text.text` and are authoritative; `locator` is presentational ("p. 4", "§3.2"). CHECKs pin `length(text) = char_end - char_start`; the span resolver asserts `doc_text.text[char_start:char_end] == span.text`. |
| `claim` | `kind` result/assertion/limitation, `span_id`, own `char_start`/`char_end` | `span_id NOT NULL REFERENCES span`. Extent is the claim's own, from `locate()`, so a citation resolves to the sentence. |
| `method` | `name`, `description`, `span_id`, `char_*` | Same span rule. A component index, citable on its own span, in no finding (`D83`). |
| `entity` | `(canonical_name, kind)` UNIQUE, kind model/dataset/metric/technique | The only cross-paper key. Concurrent ingests converge via `INSERT ... ON CONFLICT DO NOTHING` then select (`D7`). |
| `mention` | PK `(entity_id, paper_id, span_id)`, `surface`, nullable `char_*` | Span rule applies. Extent is NULL when the surface form could not be located; the row survives. |
| `prose` | PK `(paper_id, section)`, `markdown` | Section prose for FTS and reading. |
| `finding` | `kind` verbatim/synthesized, `role`, `title`, `rules_version`, `run_id`, `canonical_claim_id` | Derived digest layer, see below. CHECK: `canonical_claim_id` is set iff `kind = 'verbatim'`. |
| `finding_claim` | PK `(finding_id, claim_id)`, UNIQUE `claim_id` | A claim belongs to at most one finding, a DB constraint (`D63`). |
| `spine_fts` | FTS5 over claim text, method description, prose markdown | Maintained by `AFTER INSERT/UPDATE/DELETE` triggers, so `--replace` cascades cannot leave a stale row. Tokenizer `porter unicode61 remove_diacritics 2` is part of what `retriever` stamps. `finding.text` and `title` get no FTS row. |

**No span, no row.** `claim`, `method` and `mention` carry `span_id NOT NULL REFERENCES span(id)`. A bug in the validate node cannot produce an unanchored row because the insert fails. `span` rows are themselves length-checked against their offsets, and `doc_text` is stored rather than re-extracted, so a citation is verified against what Christina wrote, never against a re-parse. Foreign keys cascade from `paper`, so `christina ingest --replace` is one delete inside `persist`.

**`paper.source_format`** records which of HTML, LaTeX or PDF was ingested. It is answer-affecting (§III): the same paper from HTML and from PDF yields different spans, and a metric pooling the two compares two extractions.

### 1. The finding layer

* **Built from claims** (`D60`): the `consolidate` node makes one `digest` call over the paper's claim list, then one `merge` call per `synthesized` finding. Read in role order (problem, approach, result, limitation) it conveys most of the paper.
* **Findings cite claims only** (`D80`). A `verbatim` finding's text equals its canonical claim's text. A `synthesized` finding is model-written and cites through its support claims.
* **Mechanical checks before commit** (`D52`, `D58`, `D63`, `D71`): every support index resolves on this paper, a number in the text appears in the support, a claim joins at most one finding (first wins), a finding over 12 claims is rejected. Failures land in `rejects`, never in `finding`.
* **Report-only:** `role` and `title` are model text; polarity drift is reported, not rejected.
* **Derived** (`D61`): `--replace` or `christina consolidate <id> --kind ingest` rewrites a paper's findings whole.

---

## II. Operational tables

| table | written by | purpose |
|---|---|---|
| `rejects` | `persist`, `consolidate` | Extraction-quality metric. `run_id` is required so the rate has a denominator across re-ingests. |
| `suspect_span` | `persist` | Mechanical injection-scan hits, one row per `(span, rule)`, with `rule` and `severity`. |
| `span_screen` | `persist` | Screen-cascade trail, one row per `(span, stage)`. |
| `paper_hold` | `persist`, `christina review` | Hold on a paper pending operator decision. |
| `run` | every graph, `serve`, `embed`, `approve` | One row per run, with token, cost and version stamps. |
| `run_step` | `Executor` (every tool and model call) | The trace: one row per call, with the `decide()` outcome. |
| `ingest_section` | `persist` | Queryable face of the resume unit. |
| `embedding` | ingest (`ingest.embed`, the new paper's rows); `christina embed` (backfill, model change) | Dense vectors for claim, method, prose. |

### 1. Extraction quality: `rejects`, `suspect_span`

* `rejects.kind` is a closed set: `unresolvable_span`, `schema_invalid`, `empty_extraction`, `duplicate_claim`, plus the five consolidate kinds `unresolved_support`, `number_not_in_support`, `verbatim_mismatch`, `overlapping_support`, `oversize_support`. `paper_id` is NULL before any paper committed.
* `suspect_span` is keyed `(span_id, rule)`; a pooled count cannot tell a defense adjustment which rule fired.
* An ingest run's `output_json` carries `audit_version` (`au4`) and a per-fold count (`edge_punct`, `whitespace`, `unicode`, `other`, `total`, `other_ids`): the byte-inequality audit of every `claim.text` against its span text (`D126`, `D145`). Counts under different audit versions are never pooled.

### 2. Screen: `span_screen`, `paper_hold`

```sql
span_screen(span_id, run_id, stage, model, question_version, p, outcome, created_at)
   -- stage: jev | second ; outcome: scored | flag | pass | invalid | blocked ; PK (span_id, stage)
paper_hold(id, paper_id, paper_sha256, run_id, reason, created_at, decision, decided_at, decided_by, spans_shown)
   -- reason: score | second_look | blocked ; decision: NULL (open) | release | drop
```

* `span_screen.span_id` cascades. `paper_hold.paper_id` has no FK, so the trail survives `--replace` (`D187`).
* **Exclusion predicate.** A paper is excluded when it has a `paper_hold` row with `decision IS NULL OR decision = 'drop'`. It applies in the FTS search CTE before `LIMIT`, in the dense retriever per call, in both halves of hybrid, and in `list_papers`. `persist` refuses a paper with no screen result and writes scores and any hold in its own transaction, so no consult can have issued a held paper's id. `drop` retains every row (`D182`).

### 3. Trace: `run`, `run_step`

**`run` stamping and accounting columns:**  

| columns | meaning |
|---|---|
| `kind` | `ingest`, `consult`, `eval`, `session`, `embed` |
| `status` | `completed`, `failed`, `suspended`, `approving`, `rejected`, others per graph; see `docs/05-failure-and-recovery.md` |
| `cheap_*_tokens`, `deep_*_tokens` | Tokens split by tier, never pooled: cheap vs deep is the trade routing makes. Tokens are the primary comparison unit. |
| `usd_actual`, `usd_notional`, `usd_notional_unpriced` | `NULL` notional means unpriced; the boolean survives a SQLite round trip where `NULL` alone is ambiguous with "not yet written". Any unpriced stage poisons the notional total. |
| `proposed_claims/methods/mentions` | Rows the model offered: the reject rate's denominator. |
| `config_version`, `prompt_set_version`, `code_rev`, `rate_card`, `retriever`, `consult_mode`, `eval_arm` | Version stamps, see §III. |
| `degradation_rung`, `partial` | Budget degradation outcome. |
| `parent_run_id`, `resumed_from` | Run links, see below. |
| `issued_ids`, `output_json` | Issued-id set and final output, see below. |

**`run_step` columns:**  

| columns | meaning |
|---|---|
| `run_id`, `seq`, `node`, `tool`, `worker_idx` | Identity. `worker_idx` is the fan-out section index, NULL for a linear node. A model call is a step too (`tool = 'model.complete'`, `'model.embed'` on the dense arm and the ingest `embed` node). |
| `decision` | `allow`, `allow:memo`, `deny:<reason>`, `needs_approval`, `approved`, `rejected`. `allow:memo` is a repeated worker call served from its memo; `deny:loop` ends the worker with partial findings; `approved`/`rejected` are an `ingest.spawn` decided against the operator's approved set. |
| `decide_version`, `checks_applied` | Which `decide()` steps were live. `checks_applied` is the literal string of checks that ran, so a reader never infers what a stamp covered (`D24`). |
| `tier`, `model`, `prompt_id`, `prompt_version`, `prompt_tokens`, `completion_tokens` | Model-call attribution. `tier` includes `embed`. |
| `usage_estimated` | Usage settled at its reservation, as a cancelled in-flight call records (`D13`). |
| `usd_actual`, `usd_notional`, `degraded_capability`, `latency_ms`, `error`, `created_at` | Cost and outcome. |
| `args_json`, `result_refs`, `upstream` | `args_json` is written on `allow`/`allow:memo` rows of the granular read tools only, never on a deny row, with `sha256(args_json)[:16] == args_hash` (`D160`). `result_refs` holds `search_hub`'s ranked hit refs on allow rows. `upstream` is the routed vendor, or the host actually called on a lookup row. |

* **Rowless exception** (`D170`): only `("mcp.granular", "hub_status")` is rowless; a denial anywhere else writes its row.
* **`issued_ids`** (`D131`, `D139`): nullable JSON `{"paper":[...],"claim":[...],"span":[...],"finding":[...],"arxiv":[...]}`, sorted per kind (`arxiv` ids are strings, `D195`). Filled only from granular read results and lookup candidates, never from model-supplied ids. Written by `serve` at session close and by `ask_hub` at a consult's finish. `NULL` means not computed (a hard kill), never a silent empty score.
* **`parent_run_id`** (`D106`): session run to its consult run; an operator's resume run to the ingest it spawned. `NULL` for a top-level CLI run.
* **`eval_arm`** (`D132`): `'A'` (arm A consult), `'B'` (arm B session, `kind='eval'`), `'single_pass'`, `'p5-batch'` (one `kind='eval'` parent per batch invocation), or `NULL`. Arm A and arm B rows of one question join on `target = "question:" + sha256(question)[:16]`.
* **`output_json` extras:** `retry_of` / `superseded_by` link a transport-class retry to its original, by an additive key and never a delete (`D141`); `out_of_scope_attempts` counts `deny:capability` rows on the consult's executor; `answer_untrusted: true` marks `answer` and `assertions[].text` as model prose over hub text (`D124`).
* **Citation shape.** Each citation is `(span_id, claim_id | null, quote)` plus `resolves`, `issued`, `quote_locates`, `quote_floor`, `suspect`, `paper_partial`, a headline `valid` (`resolves and issued and quote_locates`) and `invalid_reason`. The quote is checked mechanically (`src.ingest.anchor.locate`); a citation is labelled, never dropped. The shape is stamped `citation_scorer_version = "cs1"` and `anchor_rules_version`.
* **Lookup rows** (`D194`, `D195`, `D204`, `D207`): a lookup is one `run_step` row, `tool` `paper.lookup` or `paper.enrich`, `args_json` the canonical query (enrichment: `{arxiv_id, path: "doi" | "title"}`), `result_refs` the base arXiv ids in rank order (`vN` stripped), `upstream` the host that answered (`openalex` or arXiv), `usd_actual = usd_notional = 0.0`. Operator-authored `data/hub/<role>/aliases.json` (`{"<sha256>": "<base arxiv id>"}`) maps local-PDF papers into dedupe; `readiness()` reports its row count.

**A consult's rows.** `ask_hub` is one `run_step` (node `mcp.consult`) on the calling session run. It opens its own `kind='consult'` run with `parent_run_id` = the session run and `target = "question:" + sha256(question)[:16]` (the question text lives only in `output_json`). A run ending without a pending approval is `completed` or `failed`. One ending at an unresolved gap with proposals is `suspended`, its interrupt checkpointed in `checkpoints.db`.

```txt
suspended --approve (CAS)--> approving --> completed   (>= 1 target approved)
                                      \--> rejected    (none approved)
```

* `approving` is set by `UPDATE run SET status='approving' WHERE id=? AND status='suspended'`, so two concurrent `christina approve <run_id>` calls are safe: the loser reads `nothing_pending`. A crash between the CAS and the final update leaves `approving`; manual reset in `docs/05-failure-and-recovery.md`.
* **Resume opens a second `kind='consult'` run:** top-level (`parent_run_id` NULL), `resumed_from` = the suspended run, same `target`, fresh budget ledger, no `output_json`. Its rows are one `approve` row (`needs_approval`) and one `spawn` row per checkpointed target (`approved`/`rejected`). Each approved target starts a detached `christina ingest` whose `run` row has `kind='ingest'`, `parent_run_id` = the resume run's id, so spawned runs are verifiable as `SELECT id FROM run WHERE parent_run_id = <resume run id>`.
* Its `output_json` carries the approve-time record (`D196`, `D201`): `shortlist`, `candidates_seen`, `operator_picks`, `operator_finds`, `actions`.
* Two `kind='consult'` rows exist per approved consult and only one carries the answer. A per-consult metric joins on `output_json IS NOT NULL` (or `resumed_from IS NULL`).

### 4. `ingest_section`

```sql
ingest_section(run_id, paper_id, idx, name, status, checkpoint_ref, created_at)
   -- status: pending | extracted | failed | held   ("held" = a marked hole) ; PK (run_id, idx)
```

The resume unit's queryable face: "which sections held?" without deserializing a checkpoint blob. Derived state, rebuilt from the run's results by `persist` (`_write_side_tables`), never read back for correctness. `checkpoint_ref` is the checkpointer thread id, the original run's id. `paper_id` is NULL for a run that held everything and committed no paper. Resume semantics: `docs/05-failure-and-recovery.md` §V.

### 5. `embedding`

```sql
embedding(model, kind, paper_id, ref_id, content_sha256, doc_template, dims, vector, created_at)
   -- PK (model, kind, paper_id, ref_id) ; kind: claim | method | prose ; paper_id ON DELETE CASCADE
```

Filled by the ingest `embed` node for the paper just persisted (`D217`) and by `christina embed` (an `embed` run) for any gap. Cosine similarity runs over rows checked at connect time; no SQLite extension is loaded (`D157`). `ref_id` alone collides for prose across papers, hence `paper_id` in the key. A base and a working hub receive one fill and an operator `ATTACH` + `INSERT ... SELECT` copy, never two independent fills, since two fills produce different `vector` bytes and `created_at` (`D158`). `spine_hash()` (`eval/ab_set.py`) hashes every table except `run`, `run_step` and `%_fts%`, so `embedding`, `span_screen` and `paper_hold` all enter it: they change retrieval output.

**Not tables:** a `citation` table (a consult's tagged assertions live in `run.output_json`) and an `author` table (no requirement references authors).

---

## III. Versioned artifacts

Anything that changes an answer is versioned, and the version is stamped on every row it produced. A metric whose producing artifacts are unidentified is not comparable to the same metric taken later. Values taken under different versions are never pooled.

| artifact | version field | where stamped | what bumps it |
|---|---|---|---|
| prompt set (`src/prompts/<graph>/`) | `prompt_set_version(graph)`; per-prompt `prompt_id`, `prompt_version` | `run`; `run_step` | Any prompt text, schema instruction or delimiter in that graph's own set. |
| answer-affecting config | `config_version(graph)` | `run` | Any `ANSWER_AFFECTING_<GRAPH>` field: tier bindings, `max_output_tokens`, retrieval `k`, dedupe threshold, a consult's worker turn and loop-memo bounds. |
| rate card | `rate_card` | `run` | Vendor pricing is re-read. |
| code | `code_rev` (git rev, `-dirty` recorded honestly) | `run` | Every commit. |
| source format | `paper.source_format` | `paper`, so implicitly every metric over its spans | A paper is (re-)ingested from a different format. |
| retriever | `retriever`: `fts5`, or `vec:<model>:claim+method+prose` on a dense run | `run` | The bound `Retriever` or its tokenizer changes. |
| consult mode | `consult_mode`: `low` or `medium` (`src/settings.py:39`) | `run`, production consults only (`D213`) | The caller or `Settings.consult_mode` picks a `MODES` row; the row alone decides graph, retriever and ceilings (`D182`, `D211`). |
| eval arm | `eval_arm` | `run` | The eval driver; labels an A/B row, never changes an answer. |

* **Prompts are files.** One file per prompt, id and version in its header, loaded through one registry (`src/prompts/registry.py`). A prompt is never assembled from paper content, so hashing a static asset is meaningful. Sets are scoped per graph (`src/prompts/ingest/`, `src/prompts/consult/`); `prompt_set_version(graph)` hashes only that graph's files, and a file's path is not in the hash, so moving a file does not move a stamp.
* **Config is scoped per graph.** `ANSWER_AFFECTING_INGEST` and `ANSWER_AFFECTING_CONSULT` are two subsets of `Settings` fields (shared fields such as tier bindings appear in both). A run stamps its own graph's pair; a consult's worker bounds move only `config_version("consult")`.
* **The split is closed by test.** Every `Settings` field (a plain `pydantic.BaseModel`, `D17`) must be in exactly one of `OPERATIONAL` or an `ANSWER_AFFECTING_*` frozenset; a test fails on an unclassified field. Budget ceilings (a consult's `consult_max_*`, a spawned ingest's `ingest_max_*`) are `OPERATIONAL`: an untripped ceiling changes no output, and a trip is stamped through its own effect (`run.partial` and a `deny:budget:<ceiling>` row).
* **A `-dirty` code rev is recorded, not refused.** Recording uncommitted code as clean is what makes an evidence log untrustworthy.

**Verify:** re-running a frozen question against an unchanged repo reproduces `prompt_set_version`, `config_version`, `rate_card`, `code_rev`, `retriever` and `consult_mode` byte-for-byte. A version id that moves without an intentional change means the hashing input is wrong.

---

## IV. Migrations

### 1. Version history

`PRAGMA user_version` is the schema version; `EXPECTED_USER_VERSION = 11` (`src/hub/db.py`). A fresh file applies `schema.sql` (born at 11); an older file applies `src/hub/migrations/NNN_*.sql` in order.

| migration | what changed | `user_version` |
|---|---|---|
| `schema.sql` | Baseline: spine, FTS5, `rejects`, `suspect_span`, `run`, `run_step`. Fresh files get the current schema at 11. | 1 |
| `002_ingest_section.sql` | `ingest_section` table. | 2 |
| `003_run_step_worker_idx.sql` | `run_step.worker_idx`. | 3 |
| `004_finding.sql` | `finding`, `finding_claim`; `rejects.kind` gains two mechanical kinds (`rejects` rebuilt). | 4 |
| `005_digest.sql` | `finding.kind` becomes verbatim/synthesized, `role` added, `tier` dropped, UNIQUE `finding_claim.claim_id` (`D60`, `D61`, `D63`). | 5 |
| `006_title_oversize.sql` | `finding.title`; `rejects.kind` gains `oversize_support`. | 6 |
| `007_session_kind.sql` | `run.kind` gains `session`. Parent-table rebuild (`D99`). | 7 |
| `008_run_parent.sql` | `run.parent_run_id` (`D106`). | 8 |
| `009_run_issued_ids.sql` | `run.issued_ids` (`D131`). | 9 |
| `010_retrieval.sql` | `embedding` table; `run_step.args_json`, `result_refs`, `upstream`; `run.kind` gains `embed`. Second parent-table rebuild. | 10 |
| `011_screen.sql` | `span_screen`, `paper_hold`, `run.consult_mode` (`D182`, `D187`). No rebuild. | 11 |

* **Parent rebuilds** (007, 010; `PARENT_REBUILD_MIGRATIONS`) run with `foreign_keys` OFF, since `DROP TABLE` with it ON cascades every child. `migrate()` compares `run`/`run_step` row counts before and after and raises on any loss (`D99`). Every other script runs with it ON.
* **`open_hub` never migrates** (`D178`). It opens an equal version, creates and tags an empty file, and refuses `0 < v < EXPECTED` and `v > EXPECTED` (`HubVersionError`).
* **Procedure:** migration script + `schema.sql` + a v(N-1) fixture test; `christina migrate <backup-path>` on a dev hub; then on main, operator-approved. There are no down-migrations: rollback is copying the backup over the file and checking out the prior `code_rev`.

### 2. Hub roles

```txt
data/hub/{main,dev}/   hub.db  checkpoints.db  spawn-logs/  backups/     (D177)
```

* `PRAGMA application_id` tags each hub `main` (`0x43484D41`) or `dev` (`0x43484445`); `0` is an untagged legacy file.
* `CHRISTINA_HUB_ROLE` (`Settings.hub_role`, no default) names the role a process was started for. `check_hub(conn, role)` raises `HubRoleError` on a missing or differing tag, so a dev process cannot open main's file.
* `christina migrate` tags an untagged file with the env role and refuses a differing tag. A frozen eval base is tagged `dev` at freeze, before its sha is taken; the tag is in the file sha and outside `spine_hash`.

### 3. `checkpoints.db`

The LangGraph checkpointer's own file at `Settings.checkpoint_path`, owned by the library and kept apart from `hub.db` so a library upgrade never touches the hand-maintained schema. It is outside `user_version` and `application_id`.

* Writers: `christina ingest` (section-resume checkpoints), `christina serve` (one `AsyncSqliteSaver` per `ask_hub` call, `thread_id = run_id`), `christina approve` (once per resume, same `thread_id`). Three writers at most, under the same WAL and `busy_timeout` rules as `hub.db` (`docs/05-failure-and-recovery.md` §IV).
* A consult checkpoint carries `lookups` and `candidates` channels, code-written; resume seeds the issued set from `candidates`, never from `proposals` (`D195`).
* Nothing prunes it: a consumed thread's checkpoint is also the record of what the operator was shown at approval.
