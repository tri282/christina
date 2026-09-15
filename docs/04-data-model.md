# Data Model

Two SQLite files: `hub.db` (spine, prose, FTS5, and every operational table below) and `checkpoints.db`
(the LangGraph checkpointer's own schema, owned by the library, kept separate so a library migration on
a version bump never touches the hand-maintained product artifact).

## I. The spine — fixed

```sql
paper(id, source, source_id, source_format, title, year, sha256, ingested_at, status)
   -- source_format: html | latex | pdf   (the format actually ingested, see 01-architecture.md §III)
doc_text(paper_id, text, extractor, extractor_version, chars)
   -- the canonical extracted text. Written once at persist. Never re-derived.
span(id, paper_id, locator_kind, locator, char_start, char_end, text)
   -- locator_kind: page | section | element ; char_* index doc_text.text
claim(id, paper_id, text, kind, span_id)            -- kind: result|assertion|limitation
method(id, paper_id, name, description, span_id)
entity(id, canonical_name, kind)                    -- kind: model|dataset|metric|technique
mention(entity_id, paper_id, span_id, surface)
prose(paper_id, section, markdown)
-- FTS5 over claim.text, method.description, prose.markdown
```

Constraints on top of the column list:

* `span_id` is `NOT NULL REFERENCES span(id)` on `claim`, `method`, and `mention`. No span, no row —
  enforced by the schema, so a bug in the validate node cannot produce an unanchored row.
* **`doc_text` is the span substrate, stored, not re-derived.** Spans index into `doc_text.text`; the
  keystone invariant is `doc_text.text[char_start:char_end] == span.text`, checkable at any time against
  a row Christina wrote, never against a re-parse of the source file. A paper's text is on the order of
  100KB; storing it costs nothing next to what it buys — nothing is ever re-extracted, so extraction
  library choice is a quality question the reject rate and gold-set claim recall already measure, not a
  blocking determinism requirement.
* **`span.locator` is presentational, `char_start`/`char_end` are authoritative.** HTML has no pages, so
  a single `page` column cannot serve every source format. `locator_kind` says how to *render* a citation
  ("p. 4" for a PDF, "§3.2 Method" for HTML); the character offsets do the resolving. A citation is
  verified against `doc_text`, displayed using the locator.
* `paper.source_format` records which of HTML / LaTeX / PDF was actually ingested. It is
  answer-affecting (§III): the same paper ingested from HTML and from PDF yields different spans, and a
  metric that pools the two is comparing two extractions.
* `paper.sha256` is `UNIQUE` — the idempotency key for the whole ingest.
* `paper.status` is a closed set: `complete | partial`. `partial` means the paper committed with at
  least one marked hole. There is no `fetching`/`ingesting`/`failed` — the only writer of `paper` is
  `persist`, in one transaction, so a row is never observable in a pre-commit state; a failed run is a
  fact about the *run* (`run.status`), not about a paper row that was rolled back.
* `entity(canonical_name, kind)` is `UNIQUE`. It is the only cross-paper key; two ingests proposing the
  same new canonical converge on one row at `persist` (`INSERT ... ON CONFLICT DO NOTHING`, then select
  the id) rather than race.
* Foreign keys on (`PRAGMA foreign_keys=ON`, which SQLite does not default to). `ON DELETE CASCADE` from
  `paper` to its spine rows, so `christina ingest --replace` is one delete inside `persist`.

## II. Operational tables

Four groups, each justified by a requirement stated elsewhere in the docs set, not by anticipated need.

```sql
-- 1. extraction quality signal
rejects(id, paper_id, run_id, node, kind, payload_json, reason, created_at)
   -- kind: unresolvable_span | schema_invalid | empty_extraction | duplicate_claim

-- 2. mechanical injection scan output
suspect_span(span_id, run_id, rule, matched_text, severity, created_at)
   -- one row per (span, rule) hit; a span may have several

-- 3. run + trace records
run(id, kind, target, started_at, ended_at, status, steps,
    cheap_prompt_tokens, cheap_completion_tokens,
    deep_prompt_tokens, deep_completion_tokens,
    usd_actual, usd_notional, usd_notional_unpriced, rate_card,
    config_version, prompt_set_version, code_rev, retriever,
    degradation_rung, partial, resumed_from, eval_arm, output_json)
   -- kind: ingest | consult | eval
run_step(run_id, seq, node, tool, args_hash, decision, decide_version, checks_applied,
         tier, model, prompt_id, prompt_version, prompt_tokens, completion_tokens,
         usage_estimated, usd_actual, usd_notional, degraded_capability,
         latency_ms, error, created_at)
   -- decision: allow | allow:memo | deny:<reason> | needs_approval | approved | rejected
   -- a model call is a step too (tool='model.complete')

-- 4. section-level ingest bookkeeping (deferred to P1)
ingest_section(run_id, paper_id, idx, name, status, checkpoint_ref, created_at)
   -- status: pending | extracted | failed | held  ("held" = a marked hole)
```

* `rejects` is *the* extraction-quality metric; `run_id` is required so the metric has a denominator
  across re-ingests.
* `suspect_span`'s `rule` and `severity` are required because a pooled "suspect" count cannot tell a
  defense adjustment which rule fired.
* `run`/`run_step` is the trace the MCP server promises to return, and the source of every trajectory
  number. Tokens are split by tier, never pooled, because cheap vs. deep is the trade the routing
  decision makes. `usd_notional_unpriced` is a boolean companion to `usd_notional` so the poisoning rule
  survives a round trip through SQLite, where `NULL` alone is ambiguous with "not yet written."
  `config_version`, `prompt_set_version`, `code_rev` and `retriever` on the run,
  `prompt_id`/`prompt_version` on the step — see §III. `decide_version` and `checks_applied` are on
  every step because a P0 `allow` was taken under fewer live `decide()` steps than a P3 `allow` and
  the two must not pool (`D24`); `usage_estimated` marks a step whose usage settled at its
  reservation rather than at a returned count, which is what a cancelled in-flight call records
  (`D13`). `run.output_json` holds the final synthesized answer in its tagged assertion/citation
  shape for **both** arms of the baseline A/B, because Claude Code's own final text never passes through
  the server and citation validity would otherwise be uncomputable for that arm.
* `ingest_section` is the resume unit's *queryable* face — the LangGraph checkpointer already stores
  graph state, but this table lets an operator ask "which sections held?" without deserializing a
  checkpoint blob. It is derived state, rebuilt from the checkpoint on resume, never the source of
  truth, and it arrives at P1 (P0 is sequential and has no resume).

**Deliberately not added:** a `citation` table (the answer's tagged assertions live in `run.output_json`
instead — one column, one join, no new table); an `author` table (no requirement references authors); an
`embedding` table (P6, and P6 may not happen).

## III. Versioned artifacts

Anything that changes an answer is versioned, and the version is stamped on every number it produced. A
metric whose producing artifacts are unidentified is not comparable to the same metric taken a week
later.

| artifact | version id | stamped on | changes when |
|---|---|---|---|
| prompt set (`src/prompts/`) | `prompt_set_version` + per-prompt `prompt_id`/`prompt_version` | `run`, `run_step` | any prompt text, schema instruction, or delimiter changes |
| answer-affecting config | `config_version` | `run` | any knob that changes output: tier bindings, `max_output_tokens`, fan-out limit, budget ceilings, retrieval `k`, dedupe threshold |
| rate card | `rate_card` | `run`, `run_step` | vendor pricing is re-read |
| code | `code_rev` (git rev, `-dirty` suffix honest) | `run` | every commit |
| source format | `paper.source_format` | `paper` (and implicitly every metric over its spans) | a paper is (re-)ingested from a different format |
| retriever | `retriever` | `run` | the bound `Retriever` implementation changes |

* **Prompts are files, not string literals.** One file per prompt, an id and a version in its header,
  loaded through one registry. A prompt is never assembled from paper content, so hashing a static asset
  is meaningful.
* **The answer-affecting split is narrow by test, not by facade.** Every field of `Settings` (a plain
  `pydantic.BaseModel`) must appear in exactly one of two frozensets, `ANSWER_AFFECTING` or
  `OPERATIONAL`; a test fails on an unclassified field. This closes the failure mode a heavier
  versioned-config facade would otherwise exist to prevent — a knob added later and never classified —
  without building the facade.
* **A `-dirty` code rev is recorded, not refused.** A number produced from uncommitted code is still a
  number; silently recording it as clean is what makes an evidence log untrustworthy.

**Verify:** re-running a frozen question against an unchanged repo must reproduce all six version ids
byte-for-byte. If a version id moves without an intentional change, the hashing input is wrong.
