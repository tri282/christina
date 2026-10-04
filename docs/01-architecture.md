# Architecture

Goal: the high-level map of Christina: processes, components, boundaries, model tiers, MCP surface.  
*Requirements: none. Ingest detail is in `07-ingest.md`, consult detail in `08-consult.md`.*  

---

## I. What Christina is

Christina turns research papers into a page-anchored knowledge record in one SQLite file (`hub.db`),
answers questions from that record with citations, and exposes both to Claude Code over MCP. It never
fetches a paper on its own: a paper enters the hub only when the operator names it or approves it.

---

## II. Two processes, six components

| process | lifetime | runs |
|---|---|---|
| `christina ingest <target>` | one paper, then exits | the ingest graph |
| `christina serve` | long-lived, MCP over stdio | the MCP server; the consult graph runs in-process behind `ask_hub` |

There is no third consult process (`D106`). Both processes open `hub.db` in WAL mode; only `ingest`'s
`persist` node writes the spine, `serve` writes only `run` / `run_step` rows. `christina ask` and
`christina approve` drive the same consult graph from a terminal. Every command and its cost class is
in `RUNBOOK.md`.

```txt
  operator terminal                                     Claude Code session
     |  arXiv id / local file                                  |  MCP stdio
     v                                                         v
+--------------------------+                 +-------------------------------------+
| christina ingest         |                 | christina serve                     |
|  INGEST GRAPH            |                 |  MCP SERVER  (schema + delegate)    |
|  fetch > parse > screen  |                 |    ask_hub ----------+              |
|  > fan-out extract       |                 |    search/get/list --|---------+    |
|  > reduce > validate     |                 |                      v         |    |
|  > consolidate > persist |                 |  CONSULT GRAPH (in-process)    |    |
+--------------------------+                 |  plan > retrieve > judge >     |    |
     |                                       |  synthesize | propose tail     |    |
     |                                       +-------------------------------------+
     |                                                       |         |
     v                                                       v         v
+-------------------------------------------------------------------------------+
| MEDIATION   executor -> decide(ctx) -> allow | deny | needs_approval          |
|             per-node capabilities, budget lease, one run_step row per call    |
+-------------------------------------------------------------------------------+
     |                        |                                  |
     v                        v                                  v
+-------------------+  +------------------------------+  +--------------------------+
| PROVIDER SEAM     |  | HUB  hub.db                  |  | egress to fixed hosts    |
| cheap/deep/embed/ |  | spine + findings + prose     |  | arxiv.org (fetch)        |
| decide tiers      |  | run / run_step trace         |  | OpenAlex, arXiv (lookup) |
+-------------------+  +------------------------------+  +--------------------------+
```

Every model call, hub read and network call passes `decide()` (`src/mediation/decide.py`). The model
never picks from a global tool pool: each graph node holds a fixed capability set (`CAPABILITIES` in
`src/mediation/executor.py`). See `03-security-model.md` §II.

---

## III. Component boundaries

| component | owns | may not | path |
|---|---|---|---|
| Ingest graph | fetch, parse to `doc_text` + spans, screen, section split, per-section fan-out, reduce, entity link, scan, validate, consolidate, the persist transaction, the embed of the new paper's rows | choose its next node (edges are fixed), hold a prompt, authorize a tool, pick a model | `src/ingest/` |
| Consult graph | plan, worker or `retrieve`, judge, synthesize, finalize (ladder), propose / discover / pick, approve, spawn | write the spine; its only writes are trace rows | `src/consult/` |
| Hub | schema, migrations, read/write APIs, FTS5, embeddings table, span resolution, audit | make a model call, a network call, or a policy decision | `src/hub/` |
| MCP server | tool schemas, argument models, stdio transport, error mapping | hold business logic: a tool body is one executor call | `src/mcp/` |
| Mediation | `decide()`, capability registry, budget ledger, repeat memo, executor, wiring of adapters | contain tool logic or prompt text; `decide()` is pure | `src/mediation/` |
| Provider seam | adapters, tier binding, capability declaration, token/cost accounting, rate limiter, fetcher, lookup client | own budget policy (it reports cost, mediation enforces) | `src/providers/` |

Prompts live in `src/prompts/`, settings in `src/settings.py`. Nothing outside `src/mediation/` imports
`src/providers/`, so nothing else can hold a model handle that skips `decide()`.

**Verify the provider boundary:**  

```bash
grep -rlE "^\s*(from|import) src\.providers" src --include=*.py | grep -vE "^src/(mediation|providers)/"
```

Expected output: empty.

---

## IV. Model tiers at a glance

Nodes name a tier, never a model. Bound models below are the shipped env example
(`env.baseten.example.sh`); `02-provider-seam.md` §III has the routing rules.

| tier | bound model | used by |
|---|---|---|
| `cheap` | `deepseek-ai/DeepSeek-V4-Flash-0731` | `summarize`, `plan`, `worker`, `judge`, `screen.second`, `synthesize` fallback |
| `deep` | `openai/gpt-oss-120b` | `extract` (`D39`), `consolidate`, `synthesize`, `propose`, `pick` |
| `embed` | `qwen/qwen3-embedding-8b` | `retrieve.embed` (dense search, `low` mode), `ingest.embed` (the new paper's rows), `christina embed` (backfill) |
| `decide` | `typesafe/jev-1.13` | the ingest `screen` (`D185`) |

---

## V. MCP surface

`christina serve` advertises eight tools (`src/mcp/server.py`). The granular tools are read-only and
take no budget lease (`D100`); `ask_hub` runs a full consult as its own `run`.

| tool | returns | goes through |
|---|---|---|
| `ask_hub(question, mode?)` | answer, assertions tagged `hub-grounded` / `model-knowledge`, citations, proposals, trace; `approval{run_id, command}` when suspended | node `mcp.consult`, then the consult graph (`08-consult.md`) |
| `search_hub(query, kind?, paper_id?)` | FTS5 hits over claims, methods, prose; each with `suspect` | node `mcp.granular` |
| `list_papers(query?, after_id?)` | paged paper metadata and counts | node `mcp.granular` |
| `get_paper(id)` | one paper's metadata, counts, methods | node `mcp.granular` |
| `get_claim(id)` | one claim with span, extent, finding | node `mcp.granular` |
| `get_span(id)` | one span's text | node `mcp.granular` |
| `get_digest(paper_id)` | a paper's findings in reading order with support claims | node `mcp.granular` |
| `hub_status()` | readiness per dependency (`05-failure-and-recovery.md` §VI) | node `mcp.granular`, rowless (`D170`) |

An id argument must have been issued earlier in the same session (`D105`). No MCP tool approves a
fetch or resumes a consult (`D115`).

*Note: both surfaces exist on purpose. `ask_hub` runs Christina's own agent; the granular tools let
Claude Code orchestrate. The two were measured head to head on the same hub
([E173](EVIDENCE.md#E173)).*

---

## VI. Where to read next

| doc | covers |
|---|---|
| `07-ingest.md` | source acquisition, parse, screen and review, extract, anchoring, consolidate, persist, audit, embed |
| `08-consult.md` | modes, both graph topologies, citations, degradation, the gap tail and the approval round trip |
| `02-provider-seam.md` | tiers, capabilities, cost, rate limits, retrieval seam, lookup client |
| `03-security-model.md` | threat model, `decide()`, untrusted content, egress and approval, write integrity |
| `04-data-model.md` | schema, findings layer, trace tables, versioned artifacts, migrations |
| `05-failure-and-recovery.md` | failure matrix, degradation ladder, resume, WAL, readiness |
| `06-evaluation.md` | evaluation rules, metrics, harnesses, testing |
| `09-results.md` | what each phase measured and concluded |
| `10-decisions.md` | load-bearing decisions and the `D###` register |
| `RUNBOOK.md` | env files, every subcommand, operator-only commands |
