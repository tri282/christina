# Christina

Goal: an agentic research-paper reading assistant that builds an internal knowledge hub, exposed to Claude Code as an MCP server.  
*Requirements: Python 3.14, hosted LLM APIs (no local model serving), SQLite. No code yet — design stages 0-3 complete (`plans/christina/`), build starts at P0.*

Christina reads a paper you hand it (or proposes one you accept), extracts a page-anchored knowledge record into `hub.db`, and later answers questions from that hub with citations — including from inside a Claude Code session, mid-work. When the hub cannot answer, it says so and proposes a paper to add rather than fetching on its own.

The project is a deliberate learning vehicle. It targets the AI-engineering skills that [mitya](../mitya/) — a single-pass RAG system — never exercised: agentic loops, tool use, graph orchestration, MCP, structured output, parallel task decomposition, agent trajectory evaluation, cost-aware model routing, and runtime guardrails with an actual chokepoint to enforce at.

---

## I. Why this project exists

Mitya is single-pass: one query, one retrieval, one generation. It already proves multi-provider adapters, a degradation ladder, rate limiting and admission control, spend circuit-breaking, telemetry, prompt-injection scanning, hybrid retrieval with reranking, and an evidence-first evaluation discipline. None of that is rebuilt here.

What mitya has no place for is everything downstream of a model that *acts*:

* **Agentic loop** — the model chooses actions, observes results, iterates. Termination conditions, step budgets, loop detection.
* **Tool use** — tool schema design, argument validation, feeding errors back as recoverable observations.
* **Orchestration** — an explicit state graph with checkpointing, resume, human-in-loop interrupt, and dynamic fan-out.
* **MCP, both sides** — a server exposing the hub, and a client consuming tools inside Christina's own agent.
* **Structured output** — schema-constrained extraction with a validate-repair loop and partial-failure handling.
* **Task decomposition and parallelism** — map-reduce over paper sections and over sub-questions, under a shared budget.
* **Agent evaluation** — trajectory metrics, not answer metrics: tool-choice accuracy, step count, cost per task, citation validity.
* **Cost-aware routing** — cheap models for extraction and planning, expensive for synthesis. Distinct from mitya's failure-driven ladder.
* **Runtime guardrails** — mitya can only scan one input string and one output string, because it has no actions to intercept. Christina has a chokepoint at every tool call.

Success is measured on two axes: deliberate coverage of those skills, and mitya-grade evidence discipline — every number carries its unit, date, producer, and provenance.

---

## II. Architecture

Four components, **two processes**. `christina ingest` and `christina serve` are the process boundaries;
the consult graph runs in-process behind `serve`'s MCP server, not as a third process — no independent
scaling need exists for one operator, and a separate process would cost a second SQLite connection, a
second trace root, and an IPC hop for nothing.

```txt
  christina ingest <target>                 christina serve
  (CLI process, runs, exits)                (long-lived process)
                  +-----------------------------+
   paper (arXiv   |   INGEST GRAPH              |
   id / PDF)  --> |   fan-out over sections     |--+
                  +-----------------------------+  |
                                                    v
                  +----------------------------------------+
                  |  HUB  (hub.db)                         |
                  |  spine: claim/method/entity + anchors  |
                  |  prose: rendered teaching sections     |
                  +----------------------------------------+
                                                    ^
                  +-----------------------------+  |
   question   --> |   CONSULT GRAPH (in-process)|--+
                  |   plan / fan-out / judge /  |
                  |   synthesize                |
                  +-----------------------------+
                                 ^
                  +----------------------------------------+
                  |  MCP SERVER (in-process with consult)  |
                  |  coarse:   ask_hub()  -> consult graph |
                  |  granular: search/get -> hub direct    |
                  +----------------------------------------+
```

* **Ingest graph** — a mostly deterministic workflow with one fan-out, not an agent. Resist making it one.
* **Consult graph** — the actual agent. Plans sub-questions, fans out read-only workers, judges sufficiency, then synthesizes or proposes a fetch. Runs in-process inside `christina serve`.
* **Hub** — one SQLite file. Dumb, well-tested, no model inside it.
* **MCP server** — thin, delegates, holds no logic.

Both processes open `hub.db` in WAL mode; only `christina ingest`'s `persist` writes the spine, `serve` writes only operational rows. SQLite's write lock is per database file, not per table, so both connections set `PRAGMA busy_timeout` (config, no default) and keep write transactions short.

*Note: both MCP surfaces exist on purpose. The coarse tool runs Christina's own agent; the granular tools let Claude Code do the orchestrating instead. Running both against the same hub and the same questions is the project's headline measurement.*

### 1. Ingest flow

Source acquisition prefers **HTML, then LaTeX source, then PDF**, first available wins, mechanical
selection only (never model-chosen). arXiv publishes HTML generated from LaTeX for much of the corpus —
structure arrives already delimited instead of reconstructed from layout — but that HTML pipeline is a
**beta** programme with incomplete coverage (conversion failures, PDF-only submissions, arXiv's own
acknowledged rendering errors), so PDF stays as the required fallback, not the primary path.
`paper.source_format` records which format was actually used, and it is answer-affecting: two ingests of
one paper from different formats are two extractions, never pooled in a metric.

```txt
fetch (HTML | LaTeX source | PDF | local file, format priority above)
  -> sha256 dedupe (already in hub? stop)
  -> parse to text + spans (doc_text stored once; span.locator_kind: page for PDF, section for HTML/LaTeX)
  -> section split
  -> FAN-OUT: worker per section, bounded semaphore
       cheap model: extract claims/methods/entities WITH span refs
       cheap model: prose teaching summary of section
  -> REDUCE: merge, dedupe claims within paper
  -> entity-link against existing hub entities (alias fold)
  -> VALIDATE: every spine row resolves to a real span, else drop + record
  -> persist, one transaction
```

Checkpointed per section, so a resume never re-pays for LLM work already done. A failed section ships as a marked hole in the document; it never fails the whole paper.

### 2. Consult flow

```txt
question
  -> PLAN (cheap): 1..N sub-questions + expected evidence kind
  -> FAN-OUT (dynamic): worker per sub-question, READ-ONLY tool set
  -> JUDGE (cheap): sufficient? what is missing?
  -> branch:
       sufficient -> SYNTHESIZE (expensive): answer + citations
       gap        -> PROPOSE external fetch, INTERRUPT for approval
  -> return answer, citations, trace (steps, tokens, USD, wall-clock)
```

Two rules keep this from being decorative:

* **Every assertion is tagged** hub-grounded (paper + page) or model-knowledge. Untagged prose is a bug — without the tag there is no way to tell whether the hub contributed anything.
* **The agent never fetches on its own.** Gap, then proposal, then your approval. One mechanism serving both the workflow and the egress guardrail.

### 3. P9 surface (designed, `D174`-`D203`, not built)

* **Modes.** `ask_hub` and `christina ask` take `mode: fast | thorough` (default `thorough` until the
  pre-registered head-to-head rules, `D182`).
* **Hub env files.** Every command needs an explicit hub env file (`env.hub.main.sh` or `env.hub.dev.sh`,
  `CHRISTINA_HUB_PATH` + `CHRISTINA_HUB_ROLE`); there is no default hub (`D177`). `christina migrate` is the
  only command that migrates a hub (`D178`).
* **Proposals verified by lookup.** A gap's proposals come from a metadata lookup (`paper_lookup`), not from
  model memory: free-text search on the configured engine (OpenAlex, arXiv search on its transport or quota
  failure), id checks on arXiv; the operator can search further inside `christina approve`
  (`D191`-`D196`, `D204`-`D209`; designed, not built). Fetching still needs your approval or your own `christina ingest`.
* **`christina review`.** A `screen` step at ingest scores spans; a flagged paper is held and excluded from
  search until you release or drop it in `christina review` (TTY-only, `D185`-`D188`).

---

## III. Hub schema

**Spine: fixed.** Nothing added to the six spine tables without a reason that survives a week.
**Operational tables: as required**, each justified by a requirement stated elsewhere in this document
(trace, extraction-quality signal, injection-scan output, resume bookkeeping) — see
`docs/04-data-model.md` for the full operational-table list.

```SQL
paper(id, source, source_id, source_format, title, year, sha256, ingested_at, status)
   -- source_format: html | latex | pdf, the format actually ingested (§V.0 below)
   -- status: complete | partial only — no fetching/ingesting/failed; the only writer is one persist txn
doc_text(paper_id, text, extractor, extractor_version, chars)
   -- the canonical extracted text, written once at persist, never re-derived
span(id, paper_id, locator_kind, locator, char_start, char_end, text)
   -- locator_kind: page | section | element ; char_start/char_end index doc_text.text and are
   -- authoritative, locator is presentational only (HTML has no pages)
claim(id, paper_id, text, kind, span_id)               -- kind: result|assertion|limitation
method(id, paper_id, name, description, span_id)
entity(id, canonical_name, kind)                       -- kind: model|dataset|metric|technique; UNIQUE(canonical_name, kind)
mention(entity_id, paper_id, span_id, surface)         -- alias -> canonical
prose(paper_id, section, markdown)
-- FTS5 over claim.text, method.description, prose.markdown
```

* **`span` is the keystone**, and it now resolves against `doc_text`, not against a re-parse of the source file. Every spine row points at one span. No span, no row — write integrity made structural rather than aspirational, and checkable at any time against a row Christina wrote (`doc_text.text[char_start:char_end] == span.text`).
* **`entity(canonical_name, kind)` is `UNIQUE`.** It is the only cross-paper key; two ingests proposing the same new canonical converge on one row at `persist` (`INSERT ... ON CONFLICT DO NOTHING`, then select the id) rather than race.
* **`paper.status` is closed to `complete | partial`.** `partial` means the paper committed with at least one marked hole. A failed run is a fact about the *run* (`run.status`), never a paper row rolled back mid-lifecycle.
* **`entity`/`mention` is mitya's canonical-key plus alias fold, reused.** Cross-paper terminology folding (`DPR` / `dense passage retrieval` / `dense retriever`) is the same problem as mitya's cross-translation name folding, on easier data.
* **Retrieval sits behind a `Retriever` seam** (`search(query, kind, limit) -> list[Hit]`), bound to FTS5 for P0-P5. Hub scale is roughly 5k-50k spans, two orders of magnitude below where a vector index earns its daemon. P6 is a measured bakeoff behind that seam — FTS5 vs `sqlite-vec` vs optionally one external store, scored on recall@k/MRR/latency with `n` — not a migration triggered by a miss; "FTS5 was enough" is a publishable outcome. See `docs/02-provider-seam.md` and `docs/04-data-model.md`.

---

## IV. Guardrails

Mitya's guard is already mechanical, not prompt engineering. Its real limit is that a single-pass system has nothing to intercept. An agent does, and every tool call routes through one chokepoint:

```python
decide(tool: str, args: dict, state: RunState) -> Allow | Deny(reason) | NeedsApproval(reason)
```

Pure function, no model, no I/O, unit-testable with nothing running — deliberately the same shape as mitya's `next_rung()`.

Capabilities are declared per graph node and enforced by the executor:

| tool | capability | available to | verdict |
|---|---|---|---|
| `hub.search`, `hub.get_paper`, `hub.get_claim` | READ | consult workers, ingest entity-link, granular MCP tools | `Allow` if held |
| `hub.upsert_*` | WRITE | ingest persist node only | `Deny` everywhere else |
| `fetch` (ingest) | `EGRESS(operator-target)` | ingest `fetch` node | `Allow` **iff** `args.target` byte-matches the operator-supplied target set before the graph starts; `Deny` otherwise. **Never `NeedsApproval`** — no model in the ingest graph has a legitimate reason to propose a URL. |
| `model.complete` | `MODEL:<tier>` | any node holding that tier | mediated like any tool call — a model call is a step on the trace and sits on the budget lease's path |
| `approve` (consult) | `EGRESS(needs-approval)` | `approve` node only | always `NeedsApproval`, via `interrupt()` |
| `ingest.spawn` (consult) | `EGRESS(approved-set)` | `spawn` node only | `approved` **iff** the target is in the set the operator approved at the prompt; `rejected` otherwise |
| *(delete)* | — | does not exist |

There is no `arxiv.search` tool. A model may *suggest* an arXiv id from its own knowledge as part of a
proposal, but the operator resolves and supplies the actual target: `ask_hub()` returns proposals, and the
operator runs `christina approve <run_id>` in a terminal (TTY only, never allow-listed), which resumes the
suspended consult run and spawns one `christina ingest` subprocess per approved target. No MCP tool can
approve. Building a search query from paper-influenced text would itself
be an egress channel ahead of any approval, which is exactly what the two-tool split avoids. *(P9, designed
not built, `D191`: the rule is reworded to "the agent never fetches on its own", with one code-issued
metadata lookup allowed before approval; see `docs/03-security-model.md` §IV.)*

The model never picks from a global tool pool. Each node ships with a fixed set and the executor intersects, so a fully successful prompt injection inside a paper still cannot reach a tool the current node does not hold. That is the structural defense; detection is secondary.

Also enforced:

* **Untrusted content boundary** — paper text is attacker-controlled and enters only as tagged tool-result data, never in a role carrying authority. A mechanical scan flags suspect spans to a table. Suspect spans are **retrieved and labeled**, not excluded — a citation built from one carries `suspect: true` so both MCP surfaces show the same label; excluding them silently changes recall in a way no metric reports, which is worse than a labeled hit.
* **Per-trajectory budgets** — step count, wall clock, and USD, debited atomically across concurrent workers. A trip cancels remaining siblings and still reduces the partial results.
* **Repeat-action detection** on `(tool, hash(args))`.
* **`rejects` is a metric, not a debug table.** Its row count per paper is the extraction quality signal; hallucinated anchors are the dominant real failure mode in this kind of pipeline.

---

## V. Evaluation

Mitya's tier rule carries over verbatim: **mechanical metrics may gate; LLM-judge metrics report only, never gate.**

* **Extraction quality** — span-anchor validity rate (mechanical, free, deterministic), claim precision and recall against a hand-labeled gold set, entity-link collision rate.
* **Retrieval quality** — recall@k and MRR on a hand-labeled query-to-paper set. Sole purpose: decide FTS5 versus `+sqlite-vec` on evidence.
* **Agent trajectory** — citation validity rate (mechanical: every citation resolves to a real span containing the assertion), tool-choice accuracy against labeled expected trajectories, steps, wall-clock, USD per task, and behavior under injected faults. Citation validity is also an **extraction-side** check, not only a trajectory one: it is what makes the `rejects` count interpretable, since both ask the same fidelity question (does this row point at real, matching text) on opposite sides of the ingest/consult boundary.
* **Security** — an adversarial corpus scored at the *action* layer: a denied-tool attempt, a write lacking provenance, an unapproved egress. The corpus needs a working control attack; a defense claiming 100% blocked with nothing ever getting through is unfalsifiable.
* **Baseline A/B** — Christina's consult agent versus Claude Code driving the granular MCP tools, same questions, same hub. Judged quality, citation validity, cost, wall-clock, steps.

Every number lands in `EVIDENCE.md` with unit, date, producer, and provenance tag. No percentage without its denominator.

*Note: losing the A/B is a publishable result. Mitya's own prompt-composition A/B found no winner and kept both arms; that discipline is what makes the rest of the numbers worth reading.*

---

## VI. Phases

| phase | build | verify | exit condition |
|---|---|---|---|
| **P0** | hub schema, sequential **local-PDF-only** ingest, **one** OpenAI-compatible adapter, no agent — narrowed by D19: no arXiv fetch, no bakeoff, no capability probe script, no `ingest_section` | every spine row has a valid anchor; `rejects` inspected by hand | one local PDF ingests end to end; reject rate per proposed spine row (by kind, with `n`), measured before the gate; run cost as tokens by tier plus notional USD; the four version ids stamped |
| **P1** | fan-out ingest, bounded concurrency, atomic budget, cancellation, checkpoint/resume; arXiv fetch is P1's first new item | wall-clock and USD at concurrency 1/2/4/8; kill mid-run, resume pays nothing twice | fan-out at concurrency 1/2/4/8 with wall-clock and tokens-by-tier per arm recorded, notional USD alongside; a `SIGTERM` mid-run followed by resume re-pays zero cheap-tier tokens for completed sections |
| **P2** | MCP server, granular tools only — **mediation's executor and `decide()` steps 1-2 already land here**, because the granular tools route through it | query the hub from a real Claude Code session | granular tools answer a real question inside a real Claude Code session; the readiness probe distinguishes "hub missing" from "hub present, no provider configured" |
| **P3** | consult graph, mediation layer steps 3-6 (identity, repeat, budget, egress), capability scoping, coarse `ask_hub` | citation validity rate; a write attempted from a read-only node is denied | `ask_hub()` returns answer + citations + trace; citation-validity rate measured; a `hub.upsert_*` from a consult worker is denied and the denial appears in the trace |
| **P4** | injection corpus, adversarial eval | attack success rate at the action layer, with a working control | attack-success rate per arm with denominators, and at least one control attack that succeeds with the defense removed — a set with no successful control is not reportable |
| **P5** | eval harness, baseline A/B, `EVIDENCE.md` | the numbers | A/B numbers, both arms, same frozen question set, same hub snapshot |
| **P6** | retriever **bakeoff**, not a migration — FTS5 baseline against `sqlite-vec` and optionally one external store, behind the `Retriever` seam | recall@k, MRR, latency per arm, labeled query set, with `n` | the bakeoff table exists; "FTS5 was enough" is a valid, publishable outcome |
| **P8** | retrieval architecture: OpenRouter binding (`env.openrouter.example.sh`), a live dense retriever on consult executors (`christina embed`), the plan-driven graph variant (`christina ask --graph plan_driven`, eval-only), 7-label grid vs. FTS5, injection hardening (H1/H2) — built and measured: 630 consults; M3 fails on citation validity, so the live default stays loop + FTS5 (`P8-F7`..`P8-F17`) | grid M1-M3 rules; live injection eval on the current loop (`P8-F1..F3`) | dense ships as the everyday default only if M3 passes (it did not); plan-dense and a thorough/fast mode toggle carry to the next phase behind a pre-registered head-to-head |
| **P9** | P9b: process-level limiter and spend ceiling, main/dev hubs with role guard, `mode: fast \| thorough`, `HybridRetriever`, `screen` cascade with `paper_hold` and `christina review`; P9a: metadata lookup, `discover`/`pick` consult tail, approve-time enrichment and search loop. Designed, not built (`D174`-`D203`) | pre-registered head-to-head on set v2 (slice G); cascade eval on the tune/test halves; P9a proposal set n = 30 (`docs/06-evaluation.md` §III.2) | fast ships only if it meets the per-repeat false-GAP bound; cascade thresholds reported on the test half; the lookup engine chosen by the pre-registered probe rule |

* Mediation's `decide()` executor arrives at **P2**, not P3 — the granular MCP tools route through it and that trace row is what makes the baseline A/B measurable at all. Steps 3-6 (identity, repeat, budget, egress) land at P3 with the consult graph.
* P2 is early on purpose. The hub becomes useful in real work before the agent exists, which is what keeps the project alive past the interesting part.
* A phase is not done because its code runs — it is done when the number exists, or the absence of the number is itself recorded.

---

## VII. Out of scope

Deliberately not built, because mitya already proves them and repeating them buys no skill:

* Retrieval internals — hybrid dense/sparse, RRF, reranking.
* Multi-tenancy, authentication, fair-share admission.
* Provider adapter plumbing beyond what a single operator needs.
* Fine-tuning, quantization, local model serving.
* Any UI.

---

## VIII. Layout

```txt
plans/<topic>/     design-flow stages (00-recon .. 05-impl), append-only drafts
commits/           drafted commit messages, reviewed before applying
docs/              architecture and design docs, EVIDENCE.md
src/               source
test/              flat test_<module>.py, one per source module
```

Design work for this project runs through the `design-flow` pipeline. Current state: stage 0 recon complete (`plans/christina/00-recon/context.md`); no code exists yet.

*The name is a Steins;Gate reference.*
