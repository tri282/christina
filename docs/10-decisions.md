# Decisions

Goal: the public record of every design decision cited across `docs/`, `src/` and `eval/`.  
*Requirements: none. Ids (`D###`, `P8-D#`, ...) are cited as shorthand in code and docs; each resolves here. Part I explains the load-bearing ones, Part II records what was refused or deferred, Part III is the one-line register. The drafts that produced these rulings are not published.*  

---

## I. Load-bearing decisions

Each table: what was decided, what was chosen and rejected, the reason in one line, and the evidence anchor. The last column links the `EVIDENCE.md` rows that measure or verify the decision; `by design` marks a rule with no measurement behind it.

### 1. Architecture and process boundaries

| id | decision | chosen | rejected | why (one line) | evidence |
|---|---|---|---|---|---|
| `D3` | how model calls are controlled | every provider call is a tool call (`model.complete`, `model.embed`, `model.decide`) through the executor: capability, lease, call, settle, `run_step` row | a separate lease object with no stated caller beside the tool chokepoint | the single-chokepoint claim becomes literally true and every spend has a row | [E36](EVIDENCE.md#E36), [E41](EVIDENCE.md#E41) |
| `D4` | MCP read tools and the chokepoint | granular MCP tools call through the executor; no proxy-level filter | tool bodies calling `src/hub/` directly; two filters for one property | one filter, and every MCP read leaves a trace row | [E123](EVIDENCE.md#E123), [E126](EVIDENCE.md#E126) |
| `D94` | MCP SDK | official `mcp` 2.x, low-level `Server` family, validation inside the executor (`D95`) | high-level `MCPServer`; a hand-rolled server | a schema-rejected call still writes its `deny:schema` row | [E120](EVIDENCE.md#E120), [E123](EVIDENCE.md#E123) |

### 2. Hub and evidence integrity

| id | decision | chosen | rejected | why (one line) | evidence |
|---|---|---|---|---|---|
| `D21`, `D41` | where a span comes from | `paper.doc_text` is stored and spans are offsets into it; the pipeline locates the model's quote in `doc_text` and derives the span; a quote not found is `reject(unresolvable_span)` | re-parsing the source on read; a model-supplied span or offsets | `no span, no row` holds without trusting the model; the keystone `doc_text[char_start:char_end] == text` is checked against a row Christina wrote | [E59](EVIDENCE.md#E59), [E61](EVIDENCE.md#E61), [E34](EVIDENCE.md#E34) |
| `D2`, `D5` | who writes the spine | `persist` is the only writing node, one transaction per paper, including `rejects` and `suspect_span` | intermediate `fetching` / `ingesting` statuses written by earlier nodes | no half-written state exists to resume into; the DB constraint does the work | [E33](EVIDENCE.md#E33), [E34](EVIDENCE.md#E34) |
| `D22` | source format | mechanical order HTML, LaTeX, PDF, local file; first available wins; `source_format` is stamped and never pooled | model-chosen format | structure survives; LaTeX sits in the order but is skipped as unparseable (`PARSEABLE` in `src/providers/arxiv.py`), so it is HTML then PDF; the order is structural, not measured (`D45`) | [E98](EVIDENCE.md#E98), [E23](EVIDENCE.md#E23) |
| `D30` | PDF extractor | `pypdfium2` (BSD-3) | `pymupdf` (AGPL) | license binds on publication; speed did not separate them | [E4](EVIDENCE.md#E4), [E5](EVIDENCE.md#E5) |
| `D52`, `D60`, `D61`, `D63` | the reader layer above claims | a `finding` is one idea a reader needs, `kind` `verbatim` or `synthesized`, one claim belongs to at most one finding (unique index); a finding whose support ids or numbers do not resolve is rejected mechanically | a three-tier dedupe/merge pipeline (`D44`); clusters with shapes (`D55`); admitting model prose on trust | a digest a reader can follow, never a partition that deletes citable claims; every finding stays citable through its claims (`D80`) | [E118](EVIDENCE.md#E118), [E117](EVIDENCE.md#E117), [E109](EVIDENCE.md#E109) |
| `D177`-`D179` | hub files, migrations, and how data reaches `main` | `PRAGMA application_id` role tag (`main` / `dev`) checked on open; `open_hub` never migrates, only `christina migrate` does, backup first; data reaches `main` only through ingest paths (`ingest`, approved spawns, `consolidate`, `embed`, review), and eval sets bind to a frozen base by sha | migrate on open (the earlier behaviour, `P8-G8`); a row-copy tool | a schema change never happens to the hub of record by accident; every main row traces to a run | [E253](EVIDENCE.md#E253), [E121](EVIDENCE.md#E121), [E207](EVIDENCE.md#E207) |

### 3. Mediation and capabilities

| id | decision | chosen | rejected | why (one line) | evidence |
|---|---|---|---|---|---|
| `D17`, `D95`, `D105`, `D112` | schema, arguments, ids, loops | `pydantic` is the one schema source (LLM output, MCP arguments, `Settings`); every tool has an argument model, none means `deny:schema`; step 3 accepts only ids issued earlier to this session or worker; step 4 serves a repeated `(tool, args)` from memo, over `loop_n` is `deny:loop` | `pydantic-settings`; validation in front of the chokepoint; any id the model names; a re-plan loop | bad arguments and unknown ids are visible in the trace; a model cannot open a row it never retrieved; repeats cost nothing and cannot spin | [E120](EVIDENCE.md#E120), [E123](EVIDENCE.md#E123) |
| `D171`, `D200` | tool choice over hub text | in the plan-driven graph the node that reads hub text holds no non-model capability; `judge`, `synthesize`, `propose`, `pick`, `plan_queries` send no `tools` (structural test) | trusting prompt instructions | injected text cannot pick a tool where no tool exists | [E228](EVIDENCE.md#E228), [E249](EVIDENCE.md#E249) |
| `D120`-`D123`, `D125` | untrusted text in prompts | tool results fenced with a per-call nonce `TOOL_RESULT` marker minted by `Prompt.render()`; hidden HTML and invisible PDF text dropped or flagged and labelled `suspect`, never silently excluded; the `exclude_suspect` flag removed | unfenced results; an accepted-and-ignored exclusion flag | a forged marker is data, not structure; labels report what happened | [E151](EVIDENCE.md#E151), [E222](EVIDENCE.md#E222) |
| `D185`, `D186` | ingest-time screen | a `screen` node scores every span; `p >= 0.5` holds the paper for the operator, `0.1 <= p < 0.5` gets a second look, nothing is auto-dropped | a model gate that deletes content | the operator decides; a classifier only routes | [E256](EVIDENCE.md#E256), [E257](EVIDENCE.md#E257) |

### 4. Egress and approval

| id | decision | chosen | rejected | why (one line) | evidence |
|---|---|---|---|---|---|
| `D115`-`D117` | approval channel | `christina approve <run_id>`, TTY only, no target or `--yes` flag, never allow-listed; `ask_hub` returns the command; on resume a `spawn` node calls `ingest.spawn` per approved target through `decide()`, after a `suspended -> approving` CAS | an `approve_fetch` MCP tool (`D6`); resuming from a session's issued-id set | the agent that proposed a fetch cannot approve it; an approval is single-use and reaches only checkpointed targets | [E140](EVIDENCE.md#E140), [E221](EVIDENCE.md#E221), [E133](EVIDENCE.md#E133) |
| `D191` | lookup before approval | the consult may run metadata lookups to hosts fixed in code before approval; `pick` shortlists; the operator approves (shape C+F) | operator-only search at approve time (shape F); model tool choice for search | resolved ids reach Claude Code in one response; a fetch still needs the operator | [E296](EVIDENCE.md#E296), [E293](EVIDENCE.md#E293) |
| `D193`, `D194`, `D204`, `D205` | lookup client | host and path constants (OpenAlex for free-text search, arXiv `export.arxiv.org` for ids), HTTPS only, redirects refused, byte cap and timeout; `discover` is the sole holder of `paper.lookup`; capped per consult; one row per call; failover to arXiv on transport or quota failure only | a general HTTP tool; both engines on every query; failover on empty results | the only new egress is bounded, logged and unreachable by the model | [E296](EVIDENCE.md#E296), [E281](EVIDENCE.md#E281), [E283](EVIDENCE.md#E283) |
| `D188` | hold review | `christina review` is TTY-only, never over MCP, never allow-listed; all model text printed through `safe_display` | an MCP review tool | a held paper is released only by the operator | by design |

### 5. Model routing, cost and limits

| id | decision | chosen | rejected | why (one line) | evidence |
|---|---|---|---|---|---|
| `D12` | which cost a ceiling enforces | `max_usd` checks `usd_notional`; an unpriced call under a ceiling is `deny:budget:unpriced` | letting unpriced calls through | a ceiling that cannot be computed is not a ceiling | [E37](EVIDENCE.md#E37) |
| `D37`, `D174`, `D176` | rate limits | limits are required on every key, paid or free; one limiter per process per `quota_scope`; `rpd` per scope in env; one `CHRISTINA_PROCESS_MAX_USD` ceiling per process | defaults; a limiter per consult (`D163`) | a retry storm across many runs is invisible to a per-run budget but visible to `rpd` and the process ceiling | [E251](EVIDENCE.md#E251), [E252](EVIDENCE.md#E252) |
| `D108`, `D216` | consult ceilings | four required `consult_max_*` fields; shared ceilings re-ruled to 240,000 tokens / 360 s after a measured trip trigger | defaults; raising a ceiling to make a run fit | a ceiling moves only on a pre-registered trigger | [E277](EVIDENCE.md#E277), [E279](EVIDENCE.md#E279) |
| `D161`, `D169` | aggregator and embedding route | OpenRouter binding with per-model limits; embedding and Jev calls pinned to a zero-data-retention upstream, no fallback | unpinned routing | paper text goes only where the route is stated | [E199](EVIDENCE.md#E199), [E224](EVIDENCE.md#E224) |

### 6. Retrieval

| id | decision | chosen | rejected | why (one line) | evidence |
|---|---|---|---|---|---|
| `D23` | retrieval architecture | a `Retriever` protocol in `src/hub/retriever.py`; arms compared behind it on one hub snapshot | an external vector store (Milvus, Chroma, Pinecone, Qdrant) | the hub is two orders below where a store earns its keep; the store did not matter (`P6-F15`) | [E205](EVIDENCE.md#E205), [E187](EVIDENCE.md#E187) |
| `D155`, `D157` | dense search | the query embedding is a mediated call on an internal `retrieve.embed` node; `DenseRetriever` is a stdlib dot product over vectors in the `embedding` table, coverage checked per call, fail closed | a loaded SQLite extension on the hub connection | `src/hub/` stays model-free; a stale index refuses instead of misranking | [E224](EVIDENCE.md#E224), [E244](EVIDENCE.md#E244) |
| `D217` | ingest-time embedding | an `embed` node after `persist` (capability node `ingest.embed`, holds only `model.embed`) embeds the new paper's rows, held papers included; a failure ends the run `partial` while `paper.status` stays `complete`; `--no-embed` opts out; `christina embed` remains the backfill and model-change tool | deferral (`D159`); embedding inside `persist`; a hub-wide fill on every ingest; a paper-level `partial` | a paper is retrievable in `low` mode when its ingest ends; the spine commits first, so a network failure cannot roll back a valid paper | [E301](EVIDENCE.md#E301) |
| `D183` | hybrid retrieval | `HybridRetriever` (rank-based RRF over FTS5 and dense) kept as an eval-only option | binding it to a mode | not separated from the raised `medium` at higher cost | [E274](EVIDENCE.md#E274), [E278](EVIDENCE.md#E278) |

### 7. Evaluation discipline

| id | decision | chosen | rejected | why (one line) | evidence |
|---|---|---|---|---|---|
| `D31` | where numbers live | per-phase working records; `docs/EVIDENCE.md` written once as a sweep | an incrementally edited roll-up | a number moves while its phase is live | by design |
| `D25` | gold set authorship | the operator is author of record; the extractor proposes, the operator accepts, rejects or edits | an LLM-authored gold set | a gating instrument cannot be LLM-judged | by design |
| `D138` | primary A/B axis | correct disposition per question, strict; "ahead" only if the gap exceeds repeat spread and is at least 2 items | composite or judge-scored axes | one mechanical axis no other metric can overturn | by design |
| `D136`, `P8-D13` | stamps and pooling | frozen base hub by file sha and spine hash; every run stamped (`config_version`, `prompt_set_version`, `code_rev`, `retriever`, `rate_card`); the scorer refuses a column with two values on a stamp key | pooling across versions | one metric under two versions is two experiments | [E184](EVIDENCE.md#E184), [E212](EVIDENCE.md#E212) |

### 8. Consult modes and lookup

| id | decision | chosen | rejected | why (one line) | evidence |
|---|---|---|---|---|---|
| `D211` | consult modes | `MODES` in `src/settings.py`: `low` = plan-driven graph + dense retriever (120,000 tokens / 180 s), `medium` = loop graph + FTS5 (240,000 / 360 s), default `medium` | a shipped `high` mode (loop + hybrid, raised ceilings) | `high` was not separated from the raised `medium` at ~1.4x tokens ([E274](EVIDENCE.md#E274)); `low` costs ~1/5 of `medium`'s tokens with a stated false-GAP rate | [E279](EVIDENCE.md#E279), [E277](EVIDENCE.md#E277) |
| `D113`, `D114` | GAP semantics | pure `rung()`: `UNAVAILABLE`, `EXTRACTIVE`, `GAP`, `FULL`, `CHEAP_SYNTH`; judge outcomes `sufficient`, `insufficient`, `failed`, and only a parsed `insufficient` with a named gap reaches `propose`; a fatal provider failure aborts as `model_unavailable`, never `GAP` | treating every failure as `GAP`; a re-plan loop | a `GAP` means the hub lacks the answer, not that the provider failed; proposals come only from a named gap | [E268](EVIDENCE.md#E268), [E277](EVIDENCE.md#E277) |
| `D199`, `D201` | proposals | proposals come only from lookup; no memory fallback; the memory propose arm is deleted | proposing arXiv ids from model memory | memory handed the operator wrong but fetchable ids at a high rate; lookup handed none | [E287](EVIDENCE.md#E287), [E292](EVIDENCE.md#E292), [E289](EVIDENCE.md#E289) |

---

## II. Refused, deferred, dropped

| id / item | what | outcome | why | revisit when |
|---|---|---|---|---|
| memory propose arm (`D201`) | propose arXiv ids from model memory | deleted | lookup: 0 wrong-but-fetchable ids in 152; memory: 76 in 121 (P9-F19) | not planned; `christina ingest <id>` covers a paper the operator knows |
| R6 `get_entity` (`D202`) | a cross-paper entity read tool | deferred | 45 of 1,014 entities (4.4%) appear in more than one paper, under the pre-registered 10% bar (P9-F20) | next on the roadmap (operator 2026-10-04), after entity canonicalisation; see `11-limitations-and-roadmap.md` §II.2 |
| R7 (`D202`) | verify and queue an id Claude Code found, without a consult | dropped | no recurring need | Claude Code repeatedly finds ids on its own and the operator wants them queued |
| cross-process run lock | lock one paper's ingest across processes | refused | one operator; a duplicate ingest only wastes one run's tokens (`D2`) | more than one operator |
| cross-process spend pooling (`D176`) | one spend ceiling shared across processes | deferred | each process has its own ceiling; the aggregator key cap bounds the route | two model-calling processes share one key for longer than a session, or an observed 429 or overspend |
| local model serving | run models on the machine | refused | out of scope by decision; no GPU dependency | not planned |
| multi-tenancy | several users or tenants | refused | one operator is the threat model | not planned |
| UI | any graphical interface | refused | out of scope by decision; CLI and MCP only | not planned |
| dense as the live default retriever | dense under the loop graph by default | refused on measurement | disposition not separated; valid-citation rate FTS5 ahead (P8-F10) | dense ships inside `low` only |
| plan-driven as the default graph | the P8 ruling made plan-dense the default | superseded | the mode table ships it as `low`; `medium` (loop + FTS5) is the default (P9-F9) | n/a |
| `high` mode (`D211`, `D212`) | loop + hybrid at raised ceilings | not shipped | not separated from raised `medium`; ~1.4x tokens, ~2.2x latency ([E274](EVIDENCE.md#E274)) | with hybrid, below |
| hybrid retriever as a mode (`D183`) | RRF fusion of FTS5 and dense | eval-only | no mode gains from it at current hub size (P9-F9) | hundreds of papers, vaguer question mixes, or a one-shot path where lexical recall fails |
| external vector store (`D23`) | Milvus, Chroma, Pinecone, Qdrant | refused | scale two orders too small; the store did not matter (P6-F15) | not planned |
| `approve_fetch` MCP tool (`D6`, `D115`) | approve a fetch over MCP | refused | the proposing agent would approve its own egress | not planned |
| `exclude_suspect` flag (`D125`) | filter suspect spans from a consult | deleted | accepted and ignored, it misreported what a consult did | as a stamped eval arm, never an MCP argument |
| `stream()` (`D14`) | streaming provider method | dropped | nothing consumes a stream | a consumer exists; then a separate method |
| OTel export, trace viewer (`D18`, `D151`) | span export and a trajectory UI | roadmap (operator 2026-10-04) | `run_step` rows stay the trace; an export to a self-hosted collector is a view over them | see `11-limitations-and-roadmap.md` §II.3 |
| methods as finding support (`D80`, `D81`) | cite `method` rows from findings, or show them as context | refused | zero measured gain; mostly duplicates of claims | n/a |
| findings-first retrieval, MMR (`P8-D10`) | remedies for the cross-paper diversity gap | deferred | trigger not fired (P8-F11) | finding reach or cross-paper false GAP crosses its threshold |
| loop weak-spot fixes (`P8-D11`) | tune the loop worker on known misses | deferred | tuning on test items; trigger not fired (P8-F11) | cross-paper false GAP on the loop-dense column fires |
| LLM audit as a gate (`D128`, `P8-D9`) | an LLM auditor that blocks content | refused | LLM-judge metrics report only; an auditor reading adversarial text is injectable | n/a; stays report-only |
| checkpoint pruning (`D152`, `D180`) | prune `checkpoints.db` | deferred | size is small | checkpoint bytes under `data/hub/` exceed 1 GB |
| entity name case-fold (`D128`) | merge entities differing only in case | deferred | changes entity identity; needs its own stamp | with R6 |
| enlarged screen attack corpus (`D189`) | 40+ payload-reachable attack items | not built | drafting stopped; operator declined; thresholds 0.1 / 0.5 frozen untuned (P9-F10) | a threshold change, by operator ruling only |

---

## III. Register

One row per publicly cited id. Status: `in force`, `amended by X`, `superseded by X`, or `closed` (a one-time ruling for a finished measurement or phase).

| id | ruling | status |
|---|---|---|
| `D1` | The spec carries one priority order; a section claiming to outrank it was rewritten. | in force |
| `D2` | `paper.status` is written only by `persist`, in one transaction; no intermediate statuses; `--replace` is a CLI flag, never a tool. | in force |
| `D3` | Model calls are mediated tool calls with a lease and a `run_step` row. | in force |
| `D4` | Granular MCP tools go through the executor; no separate proxy filter. | in force |
| `D5` | `scan` and `validate` write nothing; `persist` writes `suspect_span` and `rejects`. | in force |
| `D6` | A model-suggested paper id is only a proposal; an approval resumes the consult once and spawns one ingest per approved target. | amended by `D115` (CLI approval) and `D191` (lookups) |
| `D7` | `entity(canonical_name, kind)` is UNIQUE, upserted inside the persist transaction. | in force |
| `D8` | WAL on both hub files: one write lock per database file, `busy_timeout` required, short read and write transactions. | in force |
| `D9` | Determinism is claimed for completed runs only; partial runs are reported, never compared. | in force |
| `D10` | `run.output_json` carries a run's answer; `run.eval_arm` names an eval arm; no citation table. | in force |
| `D11` | Every `Settings` field is classed answer-affecting or operational, by test. | amended by `D111` |
| `D12` | `max_usd` is enforced on `usd_notional`; an unpriced call under a ceiling is denied. | in force |
| `D13` | A cancelled in-flight call settles at its reservation, flagged `usage_estimated`. | in force |
| `D14` | No `stream()` method until something consumes a stream. | in force |
| `D15` | Readiness is one function, exposed as `hub_status()` and `christina status`; no HTTP side channel. | in force |
| `D16` | Three units are vendored from the sibling project with provenance headers; everything else is rewritten. | in force |
| `D17` | `pydantic` is the single schema source; `Settings` is a `BaseModel` with `from_env()`. | in force |
| `D18` | No OTel export; the rows are the trace. | reopened 2026-10-04: OTel export is a roadmap item |
| `D19` | First build scope: local PDF, one OpenAI-compatible adapter, four version ids stamped. | closed |
| `D20` | The rate card is a hand-maintained `pricing/<date>.json`; a missing row yields `usd_notional = None`. | in force |
| `D21` | `doc_text` is stored and spans index it; the source is never re-parsed. | in force |
| `D22` | Source format order is HTML, LaTeX, PDF, local file, chosen mechanically and stamped. | in force, LaTeX skipped in code; ranking unmeasured per `D45` |
| `D23` | Retrieval sits behind a `Retriever` seam; arms are compared by bakeoff, not migration. | in force |
| `D24` | One executor from the start; `decide()` steps arrive as visible stubs and are stamped per row. | in force |
| `D25` | The gold claim set is authored by operator adjudication of extractor candidates. | in force |
| `D26` | Section split is per format, clamped by a required floor and ceiling, and stamped. | in force |
| `D27` | The first corpus is 5 papers, 3 of them gold-labeled. | closed; tier part superseded by `D35` |
| `D28` | Ingest is a LangGraph graph from the start; linear edges first. | in force; linear edges replaced by fan-out |
| `D29` | Gold adjudication is bounded at two sessions per pass. | closed |
| `D30` | `pypdfium2` is the PDF extractor; `pymupdf` rejected on license. | in force |
| `D31` | Numbers live in per-phase records; `docs/EVIDENCE.md` is a one-time closing sweep. | in force |
| `D32` | Dehyphenation: document evidence first, vendored wordlist second, concatenate on a tie. | in force |
| `D33` | HTML math keeps its LaTeX and drops the rendered form. | in force |
| `D34` | The document is truncated at the first references heading. | in force |
| `D35` | The first adapter binds Groq for both tiers. | amended: Baseten and OpenRouter (`D161`) bindings added; Groq still supported |
| `D36` | A gold claim is identified by its text; anchors are a per-format list. | in force |
| `D37` | The rate limiter is mandatory on paid keys and its limits stay required. | in force; amended by `D174`, `D176` |
| `D39` | `extract` runs on the deep tier; `summarize` stays cheap. | in force |
| `D40` | Running headers and footers are stripped before `doc_text` is assembled. | in force |
| `D41` | A quote's anchor is derived by locating the quote, never supplied by the model. | in force |
| `D43` | The TPM window is reserved at the request ceiling; a 429 is retried after the interval it names. | in force |
| `D44` | Claim overlap resolved in three tiers (near-verbatim, dedupe, merge). | superseded by `D60` (invariants survive) |
| `D45` | The source-format order stands on structural grounds; one paper pair cannot rank formats. | in force |
| `D46` | The `finding` layer is accepted with its schema and citability chain. | in force; amended by `D61` |
| `D47` | Consolidation is an ingest-graph node between `validate` and `persist`; the graph can be entered there over a persisted paper. | in force |
| `D48` | `finding.kind` is `dedupe` (canonical member's verbatim claim text) or `merge` (synthesized prose citable only through its support). | in force |
| `D49` | Gold cluster labels bump `gold_version`; labels from different versions never pool. | in force |
| `D50` | Near-verbatim overlap was a boolean containment rule set. | superseded by `D60`; number and marker rules survive in `D52`, `D58` |
| `D52` | A finding is rejected when its support or its numbers do not resolve. | in force; amended by `D61`, `D63` |
| `D54` | The third gold paper is authored in both formats and does not gate its phase. | closed |
| `D55` | One listing call proposed same-idea and complementary clusters. | superseded by `D60`, `D64` |
| `D56` | An eval run's finding rejects go in `run.output_json`, never the `rejects` table. | in force |
| `D57` | A failed consolidate-entry run is re-run from scratch, not resumed. | in force |
| `D58` | A verbatim finding may drop no member's number; one that would becomes synthesized. | in force (reworded under `D60`) |
| `D59` | Dedupe labels recovered by dedupe or merge findings. | superseded by `D64`, `D65` |
| `D60` | A finding is one idea a reader needs; the digest groups claims and deletes none. | in force |
| `D61` | `finding.kind` is `verbatim` or `synthesized`; `role` is a closed set; support >= 1; migration `005`. | in force |
| `D62` | A setup fact is support for the result it conditions, never a finding by itself. | in force |
| `D63` | One claim, one finding: first wins in listing order; a unique index backstops it. | in force |
| `D64` | The digest metric: idea-unit coverage, fragmentation, conflation and count, mechanical, per paper. | in force |
| `D65` | Gold relabel: each claim carries one `idea` id or null. | in force |
| `D67` | One digest call per paper, then one write call per synthesized finding. | in force |
| `D71` | Digest shape: 8-14 titled findings, one finding per named mechanism; ranges guide, never gate. | in force |
| `D72` | Digest prompt v2: title field, mechanism decomposition, size guidance, worked example. | in force |
| `D73` | `merge` prompt v4: one or two role-shaped sentences, at most 60 words, title taken from the digest's finding. | amended: shipped `merge` prompt is v6 (`src/prompts/ingest/merge.md`) |
| `D75` | No model arm in the prompt iteration; a reasoning-effort arm comes before any model arm. | closed |
| `D76` | Pre-registered acceptance for the extract prompt redesign. | closed (accepted under `D93`) |
| `D77` | Pre-registered acceptance for digest v2, conflation weighted, plus the operator's read. | closed |
| `D79` | Prompt principles: audience over persona, one worked example per failed rule, one variable per freeze, effort is config. | in force |
| `D80` | Findings cite claims only; `method` rows are not finding support. | in force |
| `D81` | Method rows shown to the digest as context only are rejected: what the digest sees, it can cite. | in force |
| `D82` | Mechanism sentences reach findings by extraction, with mechanical promotion as the fallback. | in force |
| `D83` | With `D80`: scorer, read tool and cost unchanged; methods stay reachable through granular tools. | in force |
| `D84` | Pre-registered zero-token measurement of method-only gold members. | closed |
| `D86` | `christina ingest --skip-consolidate` runs extraction alone, stamped as such. | in force |
| `D90` | A space beside a math symbol is formatting when a quote is located; anchor rules `a2`. | in force |
| `D93` | Extract prompt v7 accepted and frozen. | in force |
| `D94` | MCP server uses the official `mcp` 2.x low-level `Server`. | in force |
| `D95` | `decide()` step 2: every tool has a `pydantic` argument model; none means `deny:schema`. | in force |
| `D96` | Step activation and `DECIDE_VERSION` strings at the MCP phase. | superseded by `D105`, `D112` |
| `D98` | Granular read surface: `search_hub`, `get_paper`, `get_claim`, `get_digest`, `get_span`; spans travel as ids with their extent. | in force; amended by `D202` (R4, R5) |
| `D99` | A non-eval server session is `run.kind = 'session'` (migration `007`). | in force |
| `D100` | A read call takes no lease; a session's budget is zero on every ceiling. | in force |
| `D101` | Readiness reads env by name, opens the hub read-only, never creates or migrates; `serve` boots without a key. | in force; item 3 narrowed by `D170` |
| `D103` | `search_hub` has no `limit` argument; `retriever_limit` governs. | in force |
| `D104` | `args_hash` is `sha256(canonical_json(args))`. | in force |
| `D105` | Step 3: an id argument must have been issued earlier in the session or worker. | in force |
| `D106` | `ask_hub` is one step on the session run; the consult is its own run; `run.parent_run_id` (migration `008`). | in force; amended by `D118` |
| `D107` | `serve` loads `Settings` once; without it `ask_hub` answers `model_unavailable`; keyless is not a ladder rung. | in force |
| `D108` | Consult and spawned-ingest ceilings are required operational `Settings` fields. | in force; values re-ruled by `D216` |
| `D109` | A citation is `(span_id, claim_id or null, quote)`, scored on three mechanical terms. | in force |
| `D110` | A citation carries `paper_partial` beside `suspect`. | in force |
| `D111` | Prompt sets and answer-affecting config are scoped per graph (`ingest`, `consult`). | in force |
| `D112` | `decide()` step 4: repeats served from memo, loops denied. | in force |
| `D113` | The degradation ladder is a pure function; fatal provider failures abort, never `GAP`. | in force |
| `D114` | No re-plan loop; `judge` has three outcomes; only a parsed gap reaches `propose`. | in force |
| `D115` | Approval is `christina approve <run_id>` on a TTY; no MCP approval tool. | in force |
| `D116` | A `spawn` node calls `ingest.spawn` per approved target through `decide()`; each is a detached `christina ingest`. | in force |
| `D117` | `approve` checks the run on the hub and the checkpoint; a status CAS guards concurrency. | in force |
| `D118` | Run links: the resume run is top-level with `resumed_from`; spawned ingests point at it. | in force |
| `D119` | One `checkpoints.db`, one async saver per process, shared by `serve`, `approve` and `ingest`. | in force |
| `D120` | Tool results are fenced with a per-call nonce minted through `Prompt.render()`. | in force |
| `D121` | Hidden-HTML rule set: `hidden`, `display:none`, `visibility:hidden`, `font-size:0`, `opacity:0`, same colour. | in force |
| `D122` | A hidden-text drop is a `suspect_span` row with rule `hidden_text`. | in force |
| `D123` | PDF invisible text is detected at the raw-binding level; a mostly invisible page is kept and flagged. | in force |
| `D124` | `ask_hub` responses carry `answer_untrusted: true`. | in force |
| `D125` | The `exclude_suspect` argument is removed. | in force |
| `D126` | A post-persist audit report is a pure read over rows, versioned `audit_version`. | in force |
| `D127` | Write scope stated precisely: a claim's words are in the paper in order; stored text is admitted under the locate folds. | in force |
| `D128` | Hardening open rows resolved: flag removed, no LLM gate, plan-driven deferred to its own pass, entity pollution surfaced. | in force |
| `D129` | The provider call is the sanctioned egress of paper text; only the worker request carries tools. | in force |
| `D130` | Every control maps to a code path and a test in a table, not a grep. | in force |
| `D131` | `serve` persists the session's issued ids in `run.issued_ids` (migration `009`). | in force |
| `D132` | One eval stamp path: `serve` under `CHRISTINA_EVAL_ARM=B` requires its run ids and never binds `ask_hub`. | in force |
| `D133` | Arm B is `claude --bare -p` with every tool and setting on the command line and stamped. | in force |
| `D134` | Under the A/B harness `decide()` stays the one chokepoint and no model-supplied id is trusted. | in force |
| `D135` | Arm B is bounded by stamped `max_turns` and `wall_s`; a trip is a counted non-answer. | in force |
| `D136` | Eval runs use a frozen base hub, checked by file sha before and spine hash after. | in force |
| `D137` | A/B columns: arm A, single pass, arm B. | closed |
| `D138` | Primary axis is strict correct disposition per question, with a fixed separation rule. | in force |
| `D139` | Tool-choice accuracy dropped; `evidence_reached` from issued ids replaces it. | in force |
| `D140` | Question set file shape, families, stratified masks; ids immutable. | in force; v2 shape by `D181` |
| `D141` | Each attempt is classed model, transport or harness with fixed denominators. | in force |
| `D144` | An additive cluster gold `g4`, drafted blind to findings, used by the cluster scorer only. | in force |
| `D145` | Audit folds mirror the anchor folds, tested; `AUDIT_VERSION au4`. | in force |
| `D146` | The A/B batch scorer is a module with required arguments, gated on byte-identical output. | in force |
| `D147` | mypy runs with `explicit_package_bases`; `mypy src eval` is clean, residual `test/` type errors are recorded, not fixed. | in force |
| `D148` | SIGTERM during ingest closes the run `failed` and exits 143. | in force |
| `D149` | Resume is fail-closed on source: the checkpointed sha256 must match; a target change is refused. | in force |
| `D151` | No trace viewer; reopen when a phase records a trajectory question the rows cannot answer. | reopened 2026-10-04 with `D18` |
| `D152` | Checkpoint pruning is deferred to a size trigger. | amended by `D180` (trigger 1 GB) |
| `D154` | Retrieval-phase draft reconciled with its addendum before planning. | closed |
| `D155` | Dense search embeds the query on an internal `retrieve.embed` node; `serve`'s granular path keeps FTS5. | in force |
| `D156` | `model.embed` leases a step like any paid call. | in force |
| `D157` | `DenseRetriever`: stdlib dot product over cached vectors; coverage checked per call; fail closed. | in force |
| `D158` | The embedding index is filled once and copied, never refilled, so both hubs reach one hash. | closed |
| `D159` | Ingest-time embedding hook deferred; `christina embed` fills the index. | superseded by `D217` |
| `D160` | Migration `010`: `args_json` and `result_refs` on allowed granular rows; query length bounded at 1,000. | in force |
| `D161` | OpenRouter binding with per-model limits read from its catalogue; refusal on an unknown model. | in force |
| `D162` | Grid consult USD ceiling 0.50 so the token ceiling binds first. | closed |
| `D163` | Per-consult limiters recorded as a defect and deferred. | superseded by `D174` |
| `D164` | Retrieval-grid slice H: 20 new items plus 10 not-in-hub, reported per family. | closed |
| `D165` | Query replay is report-only and conditional on the dense verdict; it was not run. | closed |
| `D166` | Retrieval-grid thresholds frozen as written. | closed |
| `D167` | The report-only auditor runs on a migrated copy of the injection snapshot. | closed |
| `D169` | The live embedding route is pinned to a zero-data-retention upstream; dense is default only if its rule passes. | in force |
| `D170` | Only the session probe (`hub_status`) is rowless; any other denial writes its row. | in force |
| `D171` | Plan-driven graph: `retrieve` holds `search_hub` and no model; model nodes reading hub text send no tools (test). | in force; extended by `D200` |
| `D173` | The Jev decision model enters through the provider seam as `model.decide`. | in force; amended by `D185` |
| `D174` | One rate limiter per process per `quota_scope`; re-binding with different limits raises. | in force |
| `D175` | `requests_today` resets on the UTC date. | in force |
| `D176` | `rpd` per scope in required env; one required per-process USD ceiling. | in force |
| `D177` | Hub files carry a role tag in `PRAGMA application_id`; `CHRISTINA_HUB_ROLE` is required. | in force |
| `D178` | `open_hub` never migrates; `christina migrate` does, backup first. | in force |
| `D179` | Data reaches `main` only by ingest paths; eval sets bind to a frozen base. | in force |
| `D180` | A fresh `main` hub at schema 11, id map keyed by paper sha256, every hold reviewed before freeze. | in force |
| `D181` | Question set v2 with slices R and G and a pre-registered false-GAP bound per repeat. | in force |
| `D182` | Per-call `mode` on `ask_hub` and `christina ask`; `run.consult_mode`; `approve` rebuilds from it. | amended by `D211` (names `low`, `medium`) |
| `D183` | `HybridRetriever`: rank-based RRF over FTS5 and dense, fail closed on embed failure. | in force (eval-only) |
| `D184` | Six-column consult grid. | amended by `D210` |
| `D185` | A `screen` node between `parse` and `split` scores spans with Jev; screen settings required. | in force |
| `D186` | Screen routing: hold at `p >= 0.5`, second look at `0.1 <= p < 0.5`, never auto-drop. | in force |
| `D187` | Migration `011`: `span_screen`, `paper_hold`, `run.consult_mode`; held papers excluded from search. | in force |
| `D188` | `christina review` is TTY-only and never over MCP; model text printed through `safe_display`. | in force |
| `D189` | Screen evaluation on a stratified attack and clean corpus. | amended: corpus left at 20 attack items, thresholds frozen untuned |
| `D191` | Lookup before approval to fixed hosts is allowed (shape C+F); a fetch still needs the operator. | in force |
| `D192` | One search engine on the agent path, chosen by a pre-registered probe. | amended by `D204` |
| `D193` | Lookup client confinement: host constants, HTTPS, no redirects, byte cap, timeout; fetcher checks final host. | in force |
| `D194` | `discover` is the sole holder of `paper.lookup`; capped per consult; one row per call. | in force |
| `D195` | Lookup ids join the issued set as kind `arxiv`; versions stripped; approve-time finds are printed commands, never spawned. | in force |
| `D196` | `approve` enriches each proposal from OpenAlex through `safe_display`; enrichment never blocks. | in force |
| `D197` | `pick` runs on the deep tier with index-only output. | in force; memory prompt deleted with `D201` |
| `D198` | Lookup caps: 3 lookups, 10 results per query, 3 proposals, query 3-120 printable ASCII. | in force |
| `D199` | No memory fallback; a run suspends only with a fetchable proposal or an all-transport lookup failure. | in force |
| `D200` | Code guards against provider-side browsing; the no-tools structural test covers every model node but the worker. | in force |
| `D201` | Pre-registered propose measurement; the memory arm is deleted after its verdict. | in force (memory arm deleted) |
| `D202` | Read-surface follow-ups: R4 and R5 land; R6 gated on cross-paper entity share; R7 dropped. | in force |
| `D203` | Build sequence for the lookup work against the cascade work. | closed |
| `D204` | OpenAlex is the search engine by setting (`lookup_engine`). | amended: automatic failover to arXiv on transport or quota, pinned off in eval |
| `D205` | `by_id` always resolves through `export.arxiv.org`, whatever the engine. | in force |
| `D206` | Egress wording for two fixed lookup hosts. | in force |
| `D207` | Enrichment by DOI first, exact title second, else `unmatched`. | in force |
| `D208` | No lookup API key by default; per-host limiter scope and required `rpd`; quota maps to `error=quota`. | in force; OpenAlex interval amended to 3.0 s |
| `D209` | Lookup measurement pins the engine; a report-only arXiv arm. | closed |
| `D210` | Consult grid trimmed to four columns. | closed |
| `D211` | `MODES` keyed by the `mode` values; a mode not shipped is `deny:schema`; `mode_unavailable` only when a shipped mode cannot bind. | amended: `low` and `medium` shipped, no `high`; per-mode ceilings for `low` |
| `D212` | Separate ceilings for `high`. | superseded: `high` not shipped, not built |
| `D213` | The eval runner never reads `MODES`; `approve` rebuilds graph, retriever and ceilings from `run.consult_mode`. | in force |
| `D214` | Pre-registered mode verdicts (M-low, M-high). | closed (two operator overrides, P9-F9) |
| `D215` | Grid spend estimate, tokens first. | closed |
| `D216` | If `medium` trips its ceilings on >= 5/40 items, its ceilings are re-ruled from a raised column. | in force (fired; 240,000 tokens / 360 s) |
| `D217` | Ingest embeds the new paper's rows in an `ingest.embed` node after `persist`; failure is run-level `partial`; `--no-embed` opts out. | in force |
| `P0-D1` | Text before the first heading (abstract, front matter) is extracted as its own section. | in force |
| `P0-D3` | NFKC fold in `normalize_with_map` so math-italic characters do not cause false rejects. | in force |
| `P0-D5` | Claims proposed per run are persisted as the reject-rate denominator. | in force |
| `P8-D1` | Retrieval grid: loop, single-pass and plan graphs x FTS5 and dense, plus Christina-on-Sonnet; interleaved per question. | closed |
| `P8-D2` | Plan-driven arm: `plan_queries` emits queries from the question alone; a code loop runs them. | in force (ships as `low`) |
| `P8-D3` | Christina-on-Sonnet through an OpenRouter binding, upstream pinned. | closed |
| `P8-D4` | Live dense `search_hub` via a mediated embed call; `embedding` table keyed `(model, kind, paper_id, ref_id)`. | in force |
| `P8-D5` | Migration `010` persists granular query arguments and result refs. | in force |
| `P8-D6` | Question set extension `eval/questions-p8.json`, 50 rows; the earlier set is untouched. | closed |
| `P8-D9` | A report-only LLM auditor over the injection snapshot, never read by `src/`. | closed |
| `P8-D10` | Findings-first retrieval and MMR deferred with a trigger. | deferred (trigger not fired) |
| `P8-D11` | Loop weak-spot fixes deferred with a trigger. | deferred (trigger not fired) |
| `P8-D12` | Retrieval-grid metrics and pre-registered rules: Tier 1 gates, Tier 2 reports. | closed |
| `P8-D13` | Every consult run is stamped; a scorer refuses a column with two values on a stamp key. | in force |
| `P8-G8` | Gap: `open_hub()` migrated on open. | closed by `D178` |
| `P8-G13` | Gap: `prompt_set_version(graph)` hashes every prompt in the graph's directory, so adding one prompt moves every arm's stamp. | in force (known property) |
| `P8-X1` | Exit term: the base hub's identity sentence recorded and its spine hash unchanged by the embedding table. | closed |
| `P8-X3` | Exit term: grid complete, every row classed, no column with two values on a stamp key. | closed |
| `P8-X5` | Exit term: auditor rows labelled LLM-judge, report-only; nothing in `src/` reads them. | in force (grep) |
| `P9a-C17` | Propose harness `eval/p9a_propose.py` runs the propose chain alone on fixed inputs on a `dev` hub. | closed |
| `P9a-G7` | Gap: `parse_target` kept a `vN` suffix, so version duplicates escaped dedupe; `base_id()` strips it. | closed by `D195` |

**Verify every public citation resolves:**  

```bash
grep -rhoE '\bD[0-9]{1,3}\b' docs README.md src eval --include='*.md' --include='*.py' | sort -u > /tmp/cited.txt
grep -oE '^\| `D[0-9]+`' docs/10-decisions.md | grep -oE 'D[0-9]+' | sort -u > /tmp/registered.txt
comm -23 /tmp/cited.txt /tmp/registered.txt
```

Expected output: empty.
