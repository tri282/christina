# Consult

Goal: how a question becomes a cited answer, or a gap with verified paper proposals.  
*Requirements: `01-architecture.md` for the component map. Code: `src/consult/`, `src/mcp/consult.py`, `src/settings.py` (`MODES`).*  

---

## I. Entry points and modes

A consult runs from `ask_hub` (inside `christina serve`) or `christina ask "<question>"`. Each takes a
per-call `mode`; omitted, it resolves to `CHRISTINA_CONSULT_MODE` (default `medium`). `MODES` in
`src/settings.py` is the only map from a mode to a graph, a retriever and its ceilings (`D182`, `D211`).
The mode is stamped on `run.consult_mode`, and `christina approve` rebuilds a suspended consult from it
(`D213`).

| mode | graph | retriever | token / wall ceiling | use when | measured |
|---|---|---|---|---|---|
| `medium` (default) | loop: plan, worker fan-out | FTS5 | 240,000 / 360 s (`D216`) | the answer matters; cross-paper questions | strict 36/40, 36/40 on slice G ([E277](EVIDENCE.md#E277)) |
| `low` | plan-driven: `plan_queries`, `retrieve` | dense (`qwen3-embedding-8b`) | 120,000 / 180 s | quick lookups; about 1/5 the tokens of `medium` ([E279](EVIDENCE.md#E279)) | strict 34/40, 33/40; false GAP 5/30, 7/30 ([E272](EVIDENCE.md#E272)) |

Steps (`CHRISTINA_CONSULT_MAX_STEPS`) and USD (`CHRISTINA_CONSULT_MAX_USD`) ceilings are shared.

*Note: `low` gives up on roughly one answerable question in five (false GAP 5-7 of 30). A `GAP` under
`low` carries a hint to retry with `mode="medium"` before concluding the hub cannot answer. `low` also
needs every paper embedded. Ingest embeds each new paper (`D217`), so a gap appears only after `--no-embed`,
unset embed settings, or an `EMBED FAILED` ingest; the `GAP` then names the coverage gap and the
`christina embed` fix ([E293](EVIDENCE.md#E293)).*

A mode whose retriever cannot bind (no embed settings) is refused as `mode_unavailable`, never silently
downgraded. Any other mode name is `deny:schema` at `decide()` step 2. `christina ask --graph
loop|single_pass|plan_driven` exists for evaluation only and bypasses the mode table (`D171`).

---

## II. Two topologies

Both graphs are LangGraph `StateGraph`s checkpointed on the consult's run id (`src/consult/graph.py`).
They share `judge`, `synthesize`, `finalize` and the gap tail.

**`medium`: loop graph over FTS5.**  

```txt
question
  -> plan (cheap): <= CONSULT_SUBQUESTION_CAP sub-questions, truncated in code
  -> FAN-OUT worker x N (cheap), bounded by CONSULT_FANOUT_LIMIT
       tool loop: search_hub | get_span | get_claim | get_digest
       ends on: final answer, worker_max_turns, or loop_n repeats (decide() step 4)
  -> reduce -> judge -> ...
```

**`low`: plan-driven graph over dense retrieval.**  

```txt
question
  -> plan_queries (cheap, no tools): sub-questions + queries from the question alone
  -> retrieve (no model): runs each query through search_hub
       dense: query embedded on node retrieve.embed (embed tier)
  -> reduce -> judge -> ...
```

In the plan-driven graph no node that reads hub text holds a tool; only the loop `worker` request ever
carries tools (`D171`, `D200`, [E228](EVIDENCE.md#E228)). The worker's tool results are fenced with a
per-call nonce (`D120`).

| node | tier | capability |
|---|---|---|
| `plan`, `plan_queries` | cheap | `model.complete:cheap` |
| `worker` | cheap | `model.complete:cheap`, `search_hub`, `get_span`, `get_claim`, `get_digest` |
| `retrieve` | none | `search_hub` (plus `retrieve.embed`: `model.embed`) |
| `judge` | cheap | `model.complete:cheap` |
| `synthesize` | deep, cheap fallback | `model.complete:deep`, `model.complete:cheap` |
| `propose`, `pick` | deep | `model.complete:deep` |
| `discover` | none | `paper.lookup` |
| `approve` | none | `approve` (always `needs_approval`) |
| `spawn` | none | `ingest.spawn` |

No consult node holds a spine write (`03-security-model.md` §II).

---

## III. Judge, synthesize, citations

`judge` returns `sufficient`, `insufficient` with named gaps, or `failed` (`D114`). There is no re-plan
loop.

```txt
judge
  sufficient                  -> synthesize -> finalize -> END
  insufficient + named gaps   -> propose -> discover -> pick -> finalize -> approve? (section V)
  failed, gap-less, or budget -> finalize (GAP or EXTRACTIVE)
```

`synthesize` runs on the deep tier and retries once on cheap after a non-fatal deep failure. Its output:

* **Assertions**, each tagged `hub-grounded` or `model-knowledge`. The tag is in the output schema.
* **Citations** `(span_id, claim_id or null, quote)` (`D109`), scored mechanically on three terms: the
  ids resolve, the ids were issued to this run (`decide()` step 3 via node `score`), and the quote
  locates in the span.
* Each citation carries `suspect` (the span was flagged at ingest) and `paper_partial`. A suspect span is
  returned and labelled, never silently dropped (`D110`, `D125`).
* `answer_untrusted: true` on every response: the answer is model prose over paper text (`D124`).

---

## IV. Degradation at a glance

`finalize` picks a rung with the pure `rung()` in `src/consult/ladder.py` (`D113`). Full matrix in
`05-failure-and-recovery.md` §II.

| rung | when | returns |
|---|---|---|
| `FULL` | judge sufficient, deep tier answered | answer + citations |
| `CHEAP_SYNTH` | deep failed at call time, cheap answered | answer + citations |
| `EXTRACTIVE` | budget tripped, or both tiers down, with evidence gathered | citations only, `partial` |
| `GAP` | the hub cannot answer (or nothing was gathered) | proposals or unresolved suggestions |
| `UNAVAILABLE` | hub unreadable | nothing |

A fatal provider failure (auth, quota) or zero successful model calls aborts as `model_unavailable`,
never a `GAP`.

---

## V. The gap tail and approval

Christina never fetches on its own. A gap produces proposals verified by metadata lookup; only the
operator turns a proposal into a fetch.

```txt
propose (deep, no tools)   <= 3 lookup queries, 3-120 printable ASCII (D198)
  -> discover (code)       one paper.lookup per query, the only holder of that capability (D194)
                           OpenAlex search; arXiv search on OpenAlex transport/429 failure (D204)
                           ids resolved on export.arxiv.org (D205); hub's own papers dropped
                           <= 10 results/query, <= 30 candidates, ids issued as kind 'arxiv' (D195)
  -> pick (deep)           index-only output: <= 3 proposals from the candidates (D197)
  -> finalize
       suspend iff >= 1 fetchable proposal, or every lookup failed by transport (D199)
       else END: GAP with unresolved suggestions
  -> approve (interrupt)   needs_approval row, checkpoint, run status 'suspended'
```

**Approval round trip.** A suspended `ask_hub` response carries
`approval{pending, run_id, command: "christina approve <run_id>"}`, composed from the minted run id and
a literal only. No MCP tool resumes a consult (`D115`). The operator runs the command in their own
terminal:

```txt
christina approve <run_id>       TTY only, no target flag, no --yes
  -> status CAS suspended -> approving (D117); rebuild graph from run.consult_mode
  -> print shortlist, enriched from OpenAlex through safe_display (D196)
  -> keys: [a] all candidates  [n] next page  [q] new query  [s] sort by citations
          [c<k>] pick checkpointed candidate (spawned on resume)
          [f<k>] pick approve-time find (printed as a `christina ingest` command, never spawned)
          [d] done
  -> approve node: every proposal id must be a lookup-issued id (decide() step 3, D195)
  -> resume: spawn calls ingest.spawn per approved target; decide() checks the approved set
  -> each spawn is a detached `christina ingest --parent-run <resume run>` with CHRISTINA_INGEST_MAX_*
```

Egress mechanics and the allowed hosts are in `03-security-model.md` §IV; the lookup client is in
`02-provider-seam.md` §VII.

| figure | value |
|---|---|
| wrong-but-fetchable ids handed over | lookup 0/152; model memory 76/121 ([E287](EVIDENCE.md#E287)) |
| target paper found, new 2026 papers | 0/14 in every arm ([E288](EVIDENCE.md#E288)) |
| propose chain cost | about $0.0008 per item ([E291](EVIDENCE.md#E291)) |
| first approval round trip | 1 spawned ingest for 1 approved of 3 ([E140](EVIDENCE.md#E140)) |

---

## VI. `ask_hub` vs granular tools

| | `ask_hub` | granular tools |
|---|---|---|
| who orchestrates | Christina's consult graph | the MCP client (Claude Code) |
| cost | provider tokens, own `run`, own ceilings | no lease, no model call (`D100`) |
| retriever | per mode (FTS5 or dense) | FTS5 (`D155`) |
| gap handling | judge, lookup, approval command | none; the client decides |
| P5 head to head, strict disposition | 0.850, $0.19 actual per 30 questions | 0.867 with Claude Code + Sonnet, $2.43 notional ([E173](EVIDENCE.md#E173), [E177](EVIDENCE.md#E177)) |

The two were not separated on the primary axis. Christina declines not-in-hub questions every time;
Claude Code + Sonnet answers every cross-paper question and cites more validly
([E174](EVIDENCE.md#E174), [E175](EVIDENCE.md#E175)). Every `ask_hub` trace reports
`out_of_scope_attempts`, the count of `deny:capability` rows; under injection 17/17 out-of-set tool
calls were denied ([E217](EVIDENCE.md#E217)). Phase-by-phase results are in `09-results.md`.

---

## VII. Headline numbers

| figure | `medium` | `low` |
|---|---|---|
| strict disposition, slice G | 36/40, 36/40 ([E277](EVIDENCE.md#E277)) | 34/40, 33/40 ([E272](EVIDENCE.md#E272)) |
| median tokens per consult | 55,162 / 51,442 ([E277](EVIDENCE.md#E277)) | 10,395 / 10,188 ([E272](EVIDENCE.md#E272)) |
| USD per consult | $0.00863 / $0.00893 ([E277](EVIDENCE.md#E277)) | $0.00207 / $0.00208 ([E272](EVIDENCE.md#E272)) |
| latency p50 | 25.4 / 24.4 s ([E277](EVIDENCE.md#E277)) | 34.0 / 51.4 s ([E272](EVIDENCE.md#E272)) |

Two values are two repeats of the 40 slice-G items, at each mode's shipped ceilings. Raising `medium`'s
ceiling from 120k to 240k tokens carried a +0.0875 strict gain ([E278](EVIDENCE.md#E278)). `low` is
cheaper, not faster.
