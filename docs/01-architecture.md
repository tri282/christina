# Architecture

## I. Two processes, four components

Christina is two OS processes. Reading "four components" as "four processes" is the mistake this doc
exists to correct.

```txt
  operator                                       Claude Code session
     |                                                  |
     | arxiv id | local PDF                             | MCP stdio
     v                                                  v
+---------------------+                      +-----------------------------+
|  INGEST GRAPH       |                      |  MCP SERVER                 |
|  (CLI process)      |                      |  coarse  ask_hub()  --------|--+
|  fetch/parse/split  |                      |  granular search/get -------|--|--+
|  FAN-OUT sections   |                      |  thin: schema + delegate    |  |  |
|  reduce/link/valid. |                      +-----------------------------+  |  |
|  persist (1 txn)    |                                                       |  |
+---------------------+                      +-----------------------------+  |  |
     |         |                             |  CONSULT GRAPH              |<-+  |
     |         |                             |  plan / fan-out / judge /   |     |
     |         |                             |  synthesize | propose       |     |
     |         |                             +-----------------------------+     |
     |         |                                     |                           |
     |         +----------------+     +--------------+                           |
     v                          v     v                                          |
+----------------------------------------------------------------+              |
|  MEDIATION LAYER   decide(tool, args, state) -> Allow|Deny|Ask  |              |
+----------------------------------------------------------------+              |
     |                          |                                                |
     v                          v                                                |
+-------------------+   +----------------------------+                           |
| PROVIDER SEAM     |   |  HUB  (hub.db)             |<--------------------------+
+-------------------+   +----------------------------+
```

* **`christina ingest <target>`** — a CLI process. Runs the ingest graph once, exits.
* **`christina serve`** — a long-lived process. Hosts the MCP server; the consult graph runs
  **in-process** behind `ask_hub()`. There is no third "consult" process: one operator means no
  independent scaling need, and a separate process would buy nothing while costing a second SQLite
  connection, a second trace root, and an IPC hop.

Every arrow into the hub or into a provider passes the mediation layer — see
`03-security-model.md` for what that buys and how it is enforced structurally rather than by convention.

## II. Component boundaries

Each component owns a narrow slice and explicitly does not own the rest. This is the load-bearing
property for keeping the mediation chokepoint real: if a component reached outside its slice, "every
arrow passes mediation" would stop being testable by grep.

* **Ingest graph (`src/ingest/`).** Owns fetch, parse-to-spans, section split, per-section fan-out,
  reduce, entity-link candidate generation, span validation, and the single persist transaction. Does
  not own prompt text (`src/prompts/`), tool authorization (mediation), model choice (the provider seam
  resolves a tier), or the hub schema (`src/hub/`). It is a workflow, not an agent — graph edges are
  fixed at build time, no model chooses the next node.
* **Consult graph (`src/consult/`).** Owns sub-question planning, per-sub-question fan-out, sufficiency
  judging, synthesis, and the gap-proposal branch. Does not own retrieval internals (calls hub tools like
  any client), tool-call authorization, or persistence — it is read-only against the spine; its only
  writes are its own trace rows, through a writer that holds no spine capability.
* **Hub (`src/hub/`).** Owns the schema, migrations, read/write APIs, FTS5 maintenance, and span
  resolution. Owns no model call, no network call, no policy. Its tests need nothing running.
* **MCP server (`src/mcp/`).** Owns tool schema declaration, argument validation at the trust boundary,
  transport, and the readiness/health surface. Owns no business logic — a tool body is argument
  validation plus one call through the executor into `src/hub/` (granular tools) or into `src/consult/`
  (`ask_hub`, `approve_fetch`). A branch in a tool body that is not error mapping is in the wrong file.
* **Mediation layer (`src/mediation/`).** Owns `decide()`, the per-node capability registry, the
  trajectory budget, repeat-action detection, and trace emission for every tool call. Owns no tool logic,
  no prompt construction, no provider selection. `decide()` is pure.
* **Provider seam (`src/providers/`).** Owns adapters, tier-to-model resolution, capability declaration,
  token/cost accounting, rate limiting, `429`/`retry_after` handling, and the fault injector. Owns no
  prompt construction and no budget *policy* — it reports cost, mediation enforces the ceiling.

## III. Source acquisition and format priority

Ordered preference, first available wins, chosen mechanically — never by a model:

| # | format | why | anchoring |
|---|---|---|---|
| 1 | HTML | arXiv publishes HTML generated from LaTeX for much of the corpus; structure already delimited | `locator_kind='section'` |
| 2 | LaTeX source | section structure, math and captions delimited rather than inferred | `locator_kind='section'` |
| 3 | PDF | universal fallback; the only option for PDF-only submissions and old scans | `locator_kind='page'` |
| 4 | local file | any of the above, handed over by the operator | per format |

arXiv's HTML pipeline is a **beta** programme with incomplete coverage — conversion failures, PDF-only
submissions, and arXiv's own acknowledged rendering errors — so PDF is required and stays as the
fallback; what changes from a PDF-first design is that PDF is no longer the path the schema's integrity
rests on (`doc_text` is, see `04-data-model.md`). Whether HTML measurably beats PDF on real extraction
quality is untested and left for a P1 measurement, not asserted here.

## IV. Ingest flow

```txt
fetch (per §III priority)
  -> sha256 dedupe (already in hub? stop)
  -> parse to one doc_text string + spans into it
  -> section split
  -> FAN-OUT: worker per section, bounded semaphore
       cheap model: extract claims/methods/entities WITH span refs
       cheap model: prose teaching summary of section
  -> REDUCE: merge, dedupe claims within paper (deterministic: slot by section index)
  -> entity-link against existing hub entities (alias fold, mechanical, not a model call)
  -> SCAN: mechanical injection scan, flags suspect spans to state
  -> VALIDATE: every proposed spine row resolves to a real span in doc_text, else drop + record
  -> persist: one transaction, writes paper + spine + rejects + suspect_span together
```

A failed section ships as a marked hole (`ingest_section.status='held'`); it never fails the whole
paper. `entity_link` and `scan`/`validate` are mechanical, not model calls — see
`03-security-model.md` §VI for why a model is never given the ability to merge entities or drop a row.

## V. Consult flow

```txt
question
  -> PLAN (cheap): 1..N sub-questions + expected evidence kind, N capped by config
  -> FAN-OUT (dynamic): worker per sub-question, READ-ONLY tool set
  -> JUDGE (cheap): sufficient? defaults to insufficient on any failure
  -> branch:
       sufficient -> SYNTHESIZE (deep): answer + citations, degradation ladder on the way down
       gap        -> PROPOSE (deep, no egress): proposals[] -> APPROVE (interrupt(), needs-approval)
  -> return answer, citations, trace
```

* Every assertion in a synthesized answer is tagged `hub-grounded` (with `paper_id`, `page`, `span_id`)
  or `model-knowledge`. An untagged assertion is a bug, caught mechanically by the citation-validity
  check.
* The agent never fetches on its own. A gap produces proposals; a human approves; only then does an
  ingest subprocess run. `03-security-model.md` §IV covers the mechanics and why there is no
  `arxiv.search` tool.
* Citations carry `suspect: bool`. A span the mechanical scan flagged is retrieved and labeled, not
  silently excluded — both MCP surfaces (`ask_hub` and the granular tools) show the same label.

## VI. What crosses the MCP boundary

* `ask_hub(question)` -> `{answer, assertions[], citations[], proposals[], trace{...}}`. When the run
  hits `GAP` with proposals, it suspends at `approve` and `proposals[]` is the batch.
* `approve_fetch(run_id, targets[])` -> `{approved[], rejected[], spawned_ingest_run_ids[]}`.
* `search_hub(query, kind?, limit?)`, `get_paper(id)`, `get_claim(id)`, `get_span(id)` -> plain rows,
  each carrying `suspect: bool` where applicable.
* `hub_status()` -> the readiness dictionary (`05-failure-and-recovery.md` §IV).

**Verify:** `grep -R "src.providers" src/ --include=*.py -l | grep -v ^src/mediation` should return
nothing once `src/` exists — that grep is the literal test of "every arrow into a provider passes
mediation."
