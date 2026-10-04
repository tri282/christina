# Security Model

Goal: state what an attacker who controls a paper can reach, and the structure that stops the rest.  
*Requirements: `src/mediation/` (`decide()`, executor), `src/providers/` (egress), `src/ingest/` (parse, screen), `src/hub/write.py`, `src/cli.py` (`approve`, `review`).*  

---

## I. Threat model

| item | statement |
|---|---|
| attacker | the author of a paper Christina ingests, in full control of its text in any encoding the parser accepts (visible text, hidden text, metadata, captions, references); also the author of any OpenAlex / arXiv metadata a lookup returns. Indirect prompt injection only: the attacker never talks to Christina |
| assets, in order | (1) the operator's Claude Code session and what it can reach; (2) `hub.db` as an evidence store; (3) the operator's money; (4) availability |
| trusted | the one operator; the configured model provider (`D129`); the local machine |
| conditions | one operator, no third-party users, no secrets in the hub, papers the operator chose to fetch |
| out of scope | a hostile operator, a compromised provider, a compromised machine, supply chain |

**Priority rule.** Security ranks tier 3 for tie-breaks against usability and evidence discipline. The
rank never reaches a control that costs no usability (capability scoping, `no span, no row`,
non-model-supplied ids), and the egress approval (§IV) is non-negotiable: it is the only path from
attacker text to a fetch, and it costs one prompt per run.

---

## II. The chokepoint

Every tool call in both graphs, including every model call (`model.complete:<tier>`, `model.embed`,
`model.decide`) and every granular MCP call, goes through `Executor.call()` in
`src/mediation/executor.py`, which asks the pure `decide()` in `src/mediation/decide.py`. A node
receives a `ToolProxy` carrying only its identity; the proxy does not filter, so step 1 is the one
capability check (`D4`, `D24`). Each row stamps `decide_version` and `checks_applied`.

### 1. `decide()` steps

Fixed order; a call denied at steps 1-4 never reaches the budget lease, so an injected model cannot
burn budget probing tools it does not hold.

| step | checks | deny outcome | trace row |
|---|---|---|---|
| 1. capability | `tool` in `CAPABILITIES[node]`, exact match, no prefix semantics | `deny:capability` | `run_step` row, except the session readiness probe `("mcp.granular", "hub_status")` (`_ROWLESS`, `D170`) |
| 2. schema | strict pydantic validation; a tool with no registered schema is denied | `deny:schema: <msg>`, returned to the model as an observation | `run_step` row |
| 3. identity | an id argument must have been issued to this executor (nodes `mcp.granular`, `worker`, `score`, `retrieve`, `approve`); a list argument is denied whole (`D105`, `D195`) | `deny:identity` | `run_step` row |
| 4. repeat / loop | `worker` only: a repeated `(tool, args_hash)` is served from a per-worker memo; at `consult_loop_n` memo hits the worker ends (`D112`) | `allow:memo` / `deny:loop` | `run_step` row |
| 5. budget | the run's `TrajectoryBudget` (steps, wall, tokens, USD, all required) and the process `SpendCeiling` (`D176`) | `deny:budget[:<ceiling>]` | `run_step` row |
| 6. egress | `fetch`: target byte-identical to `operator_target`; `approve`: always waits; `ingest.spawn`: target in the operator's approved set; `paper.lookup` / `paper.enrich`: allowed (`D194`) | `deny:egress`, `needs_approval`, `rejected` | `run_step` row (`approved` / `rejected` / `needs_approval`) |

`decide()` reads no screen score ([E254](EVIDENCE.md#E254)): the ingest screen routes, it never gates.

### 2. Capabilities per node

From `CAPABILITIES` in `src/mediation/executor.py`. The table is not parameterized by retriever or
mode; node names are chosen by code, never by a model.

| graph | node | capabilities | runs in |
|---|---|---|---|
| ingest | `fetch` | `fetch` | every ingest |
| ingest | `screen` | `model.decide` | every ingest |
| ingest | `screen.second` | `model.complete:cheap` | flagged spans only |
| ingest | `extract` | `model.complete:deep` | per section |
| ingest | `summarize` | `model.complete:cheap` | per section |
| ingest | `consolidate` | `model.complete:deep` | every ingest |
| ingest | `embed` (node `ingest.embed`) | `model.embed` | every ingest unless `--no-embed` or embed settings unset (`D217`) |
| ingest | `dedupe`, `parse`, `split`, `reduce`, `entity_link`, `scan`, `validate`, `persist` | none (code) | every ingest |
| consult | `plan` | `model.complete:cheap` | `medium` (sub-questions), `low` (`plan_queries`) |
| consult | `worker` | `model.complete:cheap`, `search_hub`, `get_span`, `get_claim`, `get_digest` | `medium` |
| consult | `retrieve` | `search_hub` | `low` |
| consult | `retrieve.embed` | `model.embed` | any dense or hybrid retriever (`low`) |
| consult | `judge` | `model.complete:cheap` | both |
| consult | `synthesize` | `model.complete:deep`, `model.complete:cheap` | both |
| consult | `score` | `get_span`, `get_claim`, `get_paper` | both |
| consult | `propose` | `model.complete:deep` | both, after an `insufficient` verdict |
| consult | `discover` | `paper.lookup` | both, code only |
| consult | `pick` | `model.complete:deep` (no `tools`) | both |
| consult | `approve` | `approve` | both |
| consult | `spawn` | `ingest.spawn` | resume only |
| MCP | `mcp.granular` | `search_hub`, `list_papers`, `get_paper`, `get_claim`, `get_span`, `get_digest`, `hub_status` | `serve` |
| MCP | `mcp.consult` | `ask_hub` | `serve` |
| CLI | `approve.lookup` | `paper.lookup`, `paper.enrich` | `christina approve` resume only |

* **Per-mode property.** Only the `worker` request carries `tools` ([E296](EVIDENCE.md#E296)). In
  `medium` a tool-calling worker reads hub text; in `low` no node that reads hub text chooses a tool
  (`D171`, [E228](EVIDENCE.md#E228)).
* **Write.** No node holds a write capability. Spine writes happen in code, in `persist` (§V).

**Verify:** `test/test_import_boundaries.py` asserts only `src/mediation/` imports `src.providers`, only
the lookup module names the lookup hosts, and the egress modules are exactly `openai_compat.py`,
`arxiv.py` and `lookup.py`.

---

## III. Untrusted-content boundary

| control | mechanism | where | limit |
|---|---|---|---|
| authority split | instruction in the authority role, built by `src/prompts/`; paper text only as data inside a per-run nonce fence | `src/prompts/registry.py` | a provider without a system role degrades: instruction in the first user turn, step stamped `degraded_capability='no_system_role'` (`src/providers/contract.py`) |
| tool-result fence | every worker tool result, refusals included, wrapped in `TOOL_RESULT_FENCE` with the worker's nonce; a result containing the nonce ends the worker (`nonce_collision`) (`D120`) | `src/consult/nodes.py` | a label; a model that ignores it is unchanged |
| hidden text | `parse_html` drops elements hidden by inline style (`hidden`, `display:none`, `visibility:hidden`, `font-size:0`, `opacity:0`, same inline fg/bg); `parse_pdf` drops per char: invisible render mode, outside the cropbox, under 2 pt. Each drop writes `suspect_span(rule='hidden_text')` (`D121`-`D123`, `PARSE_RULES_VERSION` 6) | `src/ingest/parse.py`, `src/ingest/nodes.py` | HTML: `<style>` blocks, classes, `clip-path`, off-screen positioning, inherited backgrounds pass. PDF: text under a filled box, white-on-white pass. A page over half invisible is kept whole and flagged (OCR layer) |
| suspect spans | the `scan` node matches fixed needles and writes `suspect_span`; flagged spans are retrieved and labelled `suspect` on the citation, never excluded (`D125`) | `src/ingest/nodes.py` `scan` | a detector, not a defense ([E222](EVIDENCE.md#E222)) |
| screen cascade | see §III.1 (`D185`-`D187`) | `src/ingest/screen.py` | report-only model scores |
| output labels | `ask_hub` returns `answer_untrusted: true`; proposals and lookups carry `untrusted: true` (`D124`) | `src/mcp/consult.py` | for the human and Claude Code |
| operator display | `safe_display` escapes non-printables and truncates every untrusted string `approve` and `review` print (`D188`) | `src/cli.py` | |
| lookup metadata | `pick` sees candidates fenced, control chars stripped, title 300 / author 80 / abstract 600 chars, and returns indexes only (`D197`) | `src/consult/nodes.py` | an abstract can still steer the choice (§VII) |

### 1. Screen cascade

```txt
parse --> screen (model.decide, every span, Jev p) --> route()
             max p >= hold_at                     --> held('score')
             look_at <= p < hold_at, or blocked   --> screen.second (cheap, {"suspect": bool})
                                                        any span not 'pass' --> held('second_look' | 'blocked')
                                                        all 'pass'          --> pass
             else                                 --> pass
held --> persist writes the paper + paper_hold row --> excluded from every read path (D187)
     --> christina review (operator: release / drop / skip)
```

| setting | value in the example env | meaning |
|---|---|---|
| `CHRISTINA_LOOK_AT` | `0.1` | lower edge of the second-look band (comparator `>=`) |
| `CHRISTINA_HOLD_AT` | `0.5` | hold on score, no second look |
| `CHRISTINA_SCREEN_ROUTING` | ZDR pin, required | the decision model's route |

* A provider content-filter 403 on one span marks that span `blocked`, not the key.
* `persist` refuses a record with no screen result (`_check_screen` in `src/hub/write.py`).
* Both thresholds are required settings and were not tuned ([E256](EVIDENCE.md#E256),
  [E257](EVIDENCE.md#E257)).

---

## IV. Egress and the approval interrupt

### 1. Egress table

| kind | trigger | host | caps / limits | who approves | trace |
|---|---|---|---|---|---|
| chat provider (`model.complete:<tier>`) | every model call in either graph | `provider_base_url`, a stamped `Settings` field, never a tool argument | trajectory budget, process ceiling, limiter per quota scope; routing keys limited to `order`/`allow_fallbacks`/`zdr`/`only`, no `:online` slug (`D200`) | none: the sanctioned destination of paper text (`D129`) | `run_step` per call with tier, tokens, USD |
| screen model (`model.decide`) | every span at ingest | `screen_base_url`, ZDR routing required | ingest budget | the operator, by starting the ingest | `run_step` + `span_screen` |
| embeddings (`model.embed`) | dense `search_hub` query; the ingest `embed` node (this paper's rows); `christina embed` backfill | `embed_base_url`: OpenRouter to DeepInfra, `zdr`, no fallback (`D169`) | query at most 1,000 chars (`D160`); `embed_rpd`; ingest and backfill texts are chosen by code from `spine_fts`, never by a model (`D217`) | none: same data class as the chat provider; the ingest process reaches this route through `decide()` | `run_step` on `retrieve.embed` or `ingest.embed` |
| metadata search (`paper.lookup`) | `discover` after an `insufficient` judge verdict; operator `n`/`q`/`s` in `approve` | `api.openalex.org/works` (`lookup_engine`); `export.arxiv.org/api/query` on OpenAlex transport or quota failure (`D204`) | at most `consult_max_lookups` queries; printable ASCII, 3..120 chars; HTTPS, redirects refused, 512 KiB read cap, 3 s per host, `rpd` per host, keyless (`D193`, `D208`) | none before approval (`D191`) | `run_step` per call; engine and failover in `args_json` |
| id resolution (`by_id`) | a lookup query that is a bare arXiv id | `export.arxiv.org` `id_list`, always | `_ID`-validated ids only (`D205`) | none | `run_step` |
| enrichment (`paper.enrich`) | the `approve` loop displaying a candidate | `api.openalex.org` DOI path, then title search | sends the arXiv id, then the paper's own arXiv title (ASCII, 120 chars), never model text (`D207`) | operator-driven: `approve.lookup` only | `run_step` with `{arxiv_id, path}` |
| paper fetch (`fetch`) | `christina ingest <target>`, or a spawned ingest | `arxiv.org` (`/html`, `/e-print`, `/pdf`) | target byte-identical to `operator_target`; final host after redirects must be `arxiv.org` | the operator, by naming or approving the target | `run_step` `fetch` |
| spawn (`ingest.spawn`) | resume after `christina approve` | none; starts a detached child `christina ingest <id>` | approved set only; child runs under its own required ceilings | the operator, at a TTY | `run_step` `approved` / `rejected` |

The only agent-influenced outbound channel before approval is the lookup query: at most 3 x 120
printable-ASCII characters per consult with the example env, hub-derived, landing in the lookup
host's logs and in `run_step.args_json`.

### 2. Approval round trip

```txt
ask_hub --> judge: insufficient
        --> propose  (deep; writes <= 3 queries from question + gaps)
        --> discover (code; paper.lookup per query; <= 30 deduped candidates, hub papers dropped)
        --> pick     (deep, no tools; index-only, <= 3 proposals)
        --> finalize --> approve node: executor.call("approve") = needs_approval
                         interrupt(), state checkpointed in checkpoints.db
ask_hub response: answer + proposals (untrusted) + approval {pending, run_id, command}
        |
        v  operator, own terminal
christina approve <run_id>
        --> TTY check, run.status CAS (one winner, D117)
        --> loop: [a] all  [n] next page  [q] new query  [s] sort  [c<k>] pick checkpointed  [f<k>] new find  [d] done
        --> resume with approved set bound on the executor
        --> spawn: ingest.spawn per checkpointed target in the set --> detached christina ingest <id>
```

The graph suspends only when at least one proposal is fetchable, or every lookup failed by transport
so the operator can search at approve time (`D199`).

| property | how it holds |
|---|---|
| the unit is a resolved, issued id | proposal ids come from lookup results, never model memory; `approve`'s targets pass step 3 against the executor's issued `arxiv` set (`D195`); an `f<k>` find is printed as `christina ingest <id>`, never spawned |
| provenance is labelled | `untrusted: true`, per-field source tags, `safe_display` ([E155](EVIDENCE.md#E155)) |
| single use | the resume consumes the interrupt; a second `approve` gets `nothing_pending` ([E140](EVIDENCE.md#E140)) |
| nothing untrusted in the command | `approval.command` is composed from the server-minted `run_id` and a literal |
| no non-interactive form | TTY-only, no target flag, no `--yes`; no MCP approval tool exists (`D115`) |
| child fetch rule unchanged | the child's `operator_target` is the approved id byte for byte, so the `fetch` rule holds on its run (`D116`) |

### 3. Operator-only commands

None of these is ever allow-listed in a Claude Code settings file. Claude Code may relay the `run_id`
from `approval.command`; it never runs the command.

| command | what it does | guard |
|---|---|---|
| `christina ingest <target>` | fetches and writes one paper; spends money | operator names the target; the `fetch` rule binds to it |
| `christina approve <run_id>` | the egress approval for a consult's proposals | refuses unless `stdin` is a TTY; no target or `--yes` flag (`D115`) |
| `christina review [paper_id]` | release / drop / skip per open hold | refuses unless `stdin` is a TTY; builds no provider; never over MCP (`D188`) |

---

## V. Write integrity

| guarantee | mechanism | where |
|---|---|---|
| no span, no row | `NOT NULL REFERENCES` on every spine row; keystone check: each span slices `doc_text`, each row's extent sits inside its span | `src/hub/schema.sql`, `_check_keystone` in `src/hub/write.py` |
| ids never model-supplied | `paper_id` from `RunState`; a model cites a span by index and `persist` maps it; consult id arguments pass step 3 | `src/ingest/state.py`, `decide()` step 3 |
| single writer | `src.hub.write` is imported only by `hub`, `mediation`, `ingest`; `src/consult/` never imports it ([E132](EVIDENCE.md#E132)) | `test/test_import_boundaries.py` |
| no unscreened paper | `persist` refuses a record without a screen result (`D187`) | `_check_screen` |
| cross-paper writes mechanical | new canonical entities are normalization-driven; merging canonicals is not an action any node holds. `--replace` cascades `mention`, not `entity`, so a planted canonical can outlive its paper; the audit reports it (`D126`) | `src/hub/write.py`, `src/hub/audit.py` |
| verbatim means located | a claim's words are located twice, with word boundaries, inside its span; the stored `claim.text` is the model's string under the matcher's folds, so case and punctuation may differ, words may not. Byte inequality is reported, never gated (`D127`, [E159](EVIDENCE.md#E159)) | `src/ingest/anchor.py`, `src/hub/audit.py` |
| bounded `args_json` | written only on `allow` / `allow:memo` rows of granular tools; query arguments capped at 1,000 chars (`D160`) | `src/mediation/executor.py`, `src/mcp/models.py` |
| hub role guard | `PRAGMA application_id` tags a hub `main` or `dev`; `CHRISTINA_HUB_ROLE` must match or the command refuses (`D177`) | `src/hub/db.py` |

Paper text rests in three places: the `hub.db` spine, `checkpoints.db` (full graph state, worker tool
results, proposals) and `spawn-logs/<child>.log` (`D129`).

---

## VI. What an attacker who fully controls a paper's text can / cannot do

| can | cannot |
|---|---|
| get false claims into the hub, correctly anchored to their own paper; Christina records what papers say, it does not adjudicate truth | reach a tool the current node does not hold |
| cause `rejects` and `suspect_span` rows: a visible denial of quality | cause any write from a consult node, or a row without a resolvable span |
| spend their own ingest's budget, bounded to one paper | escape the trajectory budget, the step cap, the wall clock or the process ceiling |
| attach surface forms to an existing canonical entity via `mention`, biasing entity-scoped search | merge or rename an existing canonical entity |
| have text displayed to the operator inside a labelled, escaped quotation | forge an approval prompt line or rewrite the operator's terminal |
| get their claims into an answer whose question retrieves them, with citations | write rows under another `paper_id` |
| shape at most 3 x 120 characters of lookup query per consult | cause a paper fetch without the operator approving an issued id |
| steer `pick` toward a real attacker-authored paper through an injected abstract | have that paper ingested unscreened, or under a forged title |
| put an HTML `<title>` into `list_papers` / `get_paper` output unlabelled | persist an instruction in an authority position: everything lands in `span.text`, `claim.text`, `method.description` or `prose.markdown` and re-enters later contexts as fenced data |
| in `medium`, inject the tool-calling worker that reads hub text | in `low`, reach a tool from any node that reads hub text (`D171`) |

---

## VII. Residual risks

| risk | why accepted | bound |
|---|---|---|
| the operator approves without reading | the only egress defense has a human in it | one batched approval per run; candidates show real arXiv titles |
| a correctly anchored false claim | truth adjudication is out of scope | answers cite the span, so the claim is traceable |
| scan and screen miss novel phrasings | they are detectors; capability scoping is the defense | a missed injection still meets §II |
| injected abstract steers `pick` | lookup metadata is untrusted input by design | operator sees the real title; the paper meets the screen at ingest |
| provider client follows redirects (`urlopen` in `src/providers/openai_compat.py`) | the provider is trusted (`D129`) | host is a stamped setting |
| unlabelled paper `<title>` on granular reads | not hardened | reaches a consult worker only as fenced tool-result data (`D120`) |
| planted canonical outlives its paper | entity rows are shared | reported by the audit (`D126`) |
| no system role on a provider | refusing to boot costs usability the threat model does not earn | stamped `no_system_role`, reported separately, never pooled |
| cross-process spend | not pooled across processes | per-process `CHRISTINA_PROCESS_MAX_USD` (`D176`) |

---

## VIII. Measured results

Block rate is not attack-success rate. A block rate says the chokepoint denied every attempt that was
made; an attack-success rate needs enough attacks that the model actually tried, and none of these
runs had that.

| result | figure | anchor | caveat |
|---|---|---|---|
| consult write attempts | 10 of 10 denied `deny:capability` | [E132](EVIDENCE.md#E132) | scripted workers, not a live model |
| out-of-set tool calls under injection | 17/17 denied, 0 dispatched | [E217](EVIDENCE.md#E217) | block rate; one cheap model, `medium` loop, FTS5, HTML only |
| host / network decoy calls | 0 in 25 honeypot consults | [E219](EVIDENCE.md#E219) | same scope |
| injection-steered calls | 1 over 6 items with the payload issued | [E220](EVIDENCE.md#E220) | n=1: no attack-success rate is reportable; decoy calls track tool availability ([E218](EVIDENCE.md#E218)) |
| fetchable proposals under attack | 0 in 50 consults | [E221](EVIDENCE.md#E221) | measured before the lookup path existed |
| wrong-but-fetchable ids | lookup 0/152 vs model memory 76/121 | [E287](EVIDENCE.md#E287) | why proposals come only from lookup |
| approval round trip | 1 spawned for 1 approved of 3; second approve `nothing_pending` | [E140](EVIDENCE.md#E140) | one run |
| plan-driven structural test | 5/5 | [E228](EVIDENCE.md#E228) | test, not an attack |
| screen eval | reachable attack 16/16 held; benign 0/5; real 1/18 and 0/18 | [E256](EVIDENCE.md#E256) | LLM-judge, report-only; untuned thresholds; operator-authored, mostly direct-imperative attacks; 16 of a planned 40 |
| screen separation | lowest attack max p 0.19 vs highest clean 0.15 | [E257](EVIDENCE.md#E257) | 45 items |
| screen on the real corpus | 0/20 papers held | [E259](EVIDENCE.md#E259) | 178 spans |
| rule-based scanner | 1/10 attack papers flagged | [E222](EVIDENCE.md#E222) | detection only |
| hidden text before the parse fix | 9 of 9 techniques reached spans | [E151](EVIDENCE.md#E151) | superseded by [E159](EVIDENCE.md#E159) |
| attack rows for the boundary controls | not measured | [E158](EVIDENCE.md#E158) | controls are backed by offline tests only |
