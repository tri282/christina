# Limitations and Roadmap

Goal: what Christina does not do well today, measured, and what comes next, with the evidence each item
needs before it ships.  
*Requirements: numbers point at [`EVIDENCE.md`](EVIDENCE.md); decisions at [`10-decisions.md`](10-decisions.md).
Priorities as ruled by the operator on 2026-10-04.*  

---

## I. Known limitations

| limitation | measured | anchor | what it means in use |
|---|---|---|---|
| Citation validity trails a frontier agent | 73.9-84.0% valid citations vs 95.4% for Claude Code + Sonnet 5 on the same tools; cross-paper questions answered 6-7/10 vs 10/10 | [E175](EVIDENCE.md#E175) | Disposition is not separated ([E173](EVIDENCE.md#E173)), but more of Christina's citations fail the span check. Check citations on cross-paper answers |
| `low` answers "not in hub" too often | false `GAP` on 5/30 and 7/30 answerable questions; latency p50 34.0 / 51.4 s vs `medium`'s ~25 s | [E272](EVIDENCE.md#E272), [E277](EVIDENCE.md#E277) | `low` is cheaper, not faster. A `low` GAP carries a hint to retry with `medium`; treat it as "retry", not "absent" |
| Lookup is safe but finds little | 0/14 target papers found on questions about new 2026 papers; 4-5 vs memory's 7 of 10 on classic papers | [E288](EVIDENCE.md#E288) | Proposals never hand over a wrong id ([E287](EVIDENCE.md#E287)), but a gap often ends with no useful proposal. Name the paper with `christina ingest <id>` when you know it |
| Extraction recall against operator gold | 27/66 and 30/49 gold claims matched on the shipped prompts (n = 1 per paper) | [E148](EVIDENCE.md#E148) | Every stored claim is anchored, but not every claim in a paper is stored. Absence from the hub is weak evidence of absence from the paper |
| Ingest embed latency | the embed step added ~45 s to a ~2 min ingest (provider latency; $0.0000458) | [E301](EVIDENCE.md#E301) | Cost is negligible; wall time is not. `--no-embed` skips it and `christina embed` backfills later |
| Metadata quota | OpenAlex keyless search: 1,000 credits per day per IP, 10 per search | [E284](EVIDENCE.md#E284) | Heavy proposal days fail over to arXiv search, which hit fewer targets in the probe: 2/5 searches vs OpenAlex's 4/5 ([E281](EVIDENCE.md#E281)) |
| Reach of the evidence | comparisons at n = 30-40 per repeat, on one hub of about 20 papers, questions drafted by Claude and accepted by the operator | [E173](EVIDENCE.md#E173), [E285](EVIDENCE.md#E285) | "Not separated" means no difference at that `n`, not equality. A larger or harder set could separate arms that look tied here |

What was planned and never measured (attack-success rate, judged answer quality, approve-time series,
HTML vs PDF quality, and others) is listed in [`09-results.md`](09-results.md) §V.

---

## II. Roadmap

| priority | item | why | before it ships |
|---|---|---|---|
| **next** | R-1 escalating consult mode | cheaper default at near-`medium` accuracy | one pre-registered run |
| **next** | R6 `get_entity` | cross-paper entity reads for research workflows | entity canonicalisation; bar re-ruled |
| **roadmap** | OTel export | trajectory inspection beyond SQL over `run_step` | self-hosted collector |
| soon / someday | R-2 a `high` tier | headroom on hard questions | a harder question set, budget |
| soon / someday | R-3 dense / hybrid revisited | recall at larger hub sizes | hub growth, budget |

### 1. R-1: escalating consult mode (next)

Run `low` first; only when it returns `GAP`, rerun the question as `medium`. The `low` GAP hint already
names this retry, so the change makes the operator's manual step automatic.

* **Evidence for it.** `low` is not separated from `medium` on disposition ([E272](EVIDENCE.md#E272)),
  costs about a fifth of the tokens ([E279](EVIDENCE.md#E279)), and its one failure mode, false `GAP`,
  announces itself.
* **Expected cost.** About $0.004 per consult if ~20% of questions escalate (`[reasoned]`, from
  $0.002 for `low` and $0.009 for `medium`); not measured.
* **Measure before shipping.** A G-style set, pre-registered: not behind `medium` on strict disposition,
  false `GAP` no worse than `medium`'s, mean tokens and wall time per consult, escalation rate. Wall time
  matters: an escalated consult pays both latencies.
* **Touches.** `MODES` in `src/settings.py`, `ask_hub`'s mode argument, the consult budget (an escalated
  consult must fit one ceiling or carry two), `docs/08-consult.md`.

### 2. R6: `get_entity` (next)

A read tool over `entity` and `mention`: "every paper that mentions X, with the spans".

* **Gate it failed.** It was deferred because only 45 of 1,014 entities (4.4%) appear in more than one
  paper, under a pre-registered 10% bar ([E294](EVIDENCE.md#E294)). Many cross-paper names are generic
  models and concepts.
* **What "next" requires.** Entity canonicalisation first: the deferred name case-fold (`D128`) changes
  entity identity and needs its own stamp. Then re-measure the cross-paper share and re-rule the bar,
  or ship with the 4.4% stated.
* **Touches.** `src/mcp/` (a new granular tool through `decide()`), `src/hub/read.py`, entity linking in
  `src/ingest/`, `docs/01-architecture.md` MCP table.

### 3. OTel export (roadmap)

Export each run as a trace and each `run_step` row as a span, to a self-hosted collector and viewer
(for example a local Grafana stack). `run_step` stays the source of truth; the export is a view.

* **Reverses** `D18` / `D151` (no OTel, no trace viewer), by operator ruling 2026-10-04.
* **Constraints.** Local or self-hosted only, no SaaS endpoint: span attributes would carry
  `args_json` and model ids, and paper text must not leave through telemetry. Export off by default
  and never on the decision path, so a collector outage cannot fail a run.
* **Value.** Latency waterfalls per node and per worker (the 45 s embed step, the 28 s single call in
  [E301](EVIDENCE.md#E301), `low`'s wall time) without hand-written SQL.

### 4. R-2: a `high` tier (soon / someday)

* **Why not now.** The current set is near saturation (`medium` 36/40), so a `high` arm can win by at
  most 4 against a pre-registered margin of 4. The raised-ceiling hybrid was +2/40, not separated, at
  ~1.4x tokens and ~2.2x latency ([E274](EVIDENCE.md#E274)); Christina on Sonnet was not separated at
  ~22x the cost ([E241](EVIDENCE.md#E241)).
* **Prerequisite.** A harder question set: more multi-hop cross-paper items and near-miss traps. This
  costs operator labelling time and grid money.
* **Candidates.** Findings-first retrieval, a verify step before synthesis, more sub-questions, a
  stronger synthesis model, a reranker over a wider fused pool.

### 5. R-3: dense and hybrid retrieval revisited (soon / someday)

* **Evidence so far.** Dense rescues one-shot retrieval (it is what makes `low` work) but adds nothing
  measurable inside the iterating loop, where FTS5 has the better citation validity
  ([E244](EVIDENCE.md#E244)); hybrid is eval-only (`D183`).
* **Triggers.** A hub of hundreds of papers, vaguer question mixes, or a new one-shot path.

---

## III. Deferred, with triggers

Items with a written reopen condition. Full list, including what was refused outright, in
[`10-decisions.md`](10-decisions.md) Part II.

| item | revisit when |
|---|---|
| findings-first retrieval, MMR (`P8-D10`) | finding reach or cross-paper false `GAP` crosses its threshold |
| loop weak-spot fixes (`P8-D11`) | cross-paper false `GAP` on the loop-dense column fires |
| cross-process spend pooling (`D176`) | two model-calling processes share one key for longer than a session |
| enlarged screen attack corpus (`D189`) | a screen threshold change, by operator ruling |
| checkpoint pruning (`D152`) | checkpoint bytes under `data/hub/` exceed 1 GB |
| `stream()` (`D14`) | something consumes a stream |

## IV. Out of scope

Unchanged: local model serving, multi-tenancy, any UI, an external vector store. One operator is the
threat model ([`03-security-model.md`](03-security-model.md) §I).
