# Evaluation

Goal: how Christina is measured: the rules a number must satisfy, the metrics, the harnesses that produce them, and the frozen question sets.  
*Requirements: results live in [`09-results.md`](09-results.md); every figure lives in [`EVIDENCE.md`](EVIDENCE.md) under an `E` anchor; decisions resolve in [`10-decisions.md`](10-decisions.md).*  

---

## I. Rules

| rule | what it means in practice | decision |
|---|---|---|
| mechanical gates, judges report | deterministic, network-free metrics (anchor validity, citation resolution, denial counts, token and USD counts, disposition) may decide something; anything an LLM judges (screen scores, the auditor, answer quality) is reported and never gates | `D128`, `P8-D9` |
| provenance on every number | each figure carries unit, `n`, date, producer and one of `[measured]` `[computed]` `[read from source]` `[reasoned]` `[estimate]`; a number that does not exist gets a row saying why | `D31` |
| no rate without a denominator | a per-family metric over fewer than 10 items is reported as counts, not as a rate | |
| pre-registration | a rules file is frozen with its question set before the first scored call, and its sha256 is stamped on the batch parent run; it is never edited after the first scored consult | `D138`, `D181`, `D201` |
| "not separated" | one arm is `ahead` only if \|delta\| > S and \|delta\| x n >= 2, where S is the spread between two repeats of the reference column (`eval/ab_score.py:ahead_verdict`); otherwise the result is "not separated", which counts as a fail for any promotion | `D138` |
| one primary axis | the A/B and grid verdicts rest on strict correct disposition per question; no secondary metric can overturn it | `D138` |
| versions never pooled | every run is stamped with `eval_arm`, `config_version`, `prompt_set_version`, `code_rev`, `rate_card`, `retriever`; the scorers refuse a column with two values on any stamp key, and runs on a frozen base hub are identified by file sha and spine hash | `D136`, `D184`, `P8-D13` |
| failed attempts are classed | each attempt is `answer`, model, transport or harness failure, with fixed denominator rules; transport failures are replaced by their retry, model failures stay in the denominator | `D141` |
| the verdict informs, the operator decides | a ruling that departs from a frozen verdict is recorded as an override with its reason (listed in [`09-results.md`](09-results.md) §IV) | `D181`, `D201` |
| security arms need a control | an attack figure is reportable only beside a control in which the defense is absent; a block rate with no successful control is labelled a block rate, not an attack-success rate | |
| false-refusal companion set | benign papers that look adversarial are scored beside the attack items, so an over-eager defense shows up | |
| gold is operator-authored, versioned, additive | the extractor proposes, the operator accepts, rejects or edits; a gold version (`eval/gold/g1`..`g4`) is never edited after freeze, a defect gets a new version, and scores under two gold versions are never averaged | `D25`, `D93`, `D144` |

---

## II. Metric roster

| metric | kind | gates? | where computed |
|---|---|---|---|
| span-anchor validity (`doc_text[char_start:char_end] == text`) | mechanical | yes: an unlocated quote is a `rejects` row, never a spine row | `src/ingest/anchor.py`, schema constraints in `src/hub/schema.sql`, `verify_hub` in `src/hub/read.py` |
| `rejects` per paper, by kind | mechanical | no | `rejects` table |
| quote-vs-slice byte inequality, by fold class | mechanical | no | `src/hub/audit.py` |
| finding admission (`number_not_in_support`, unresolved support ids) | mechanical | yes: the finding is rejected | `src/ingest/consolidate.py`, `src/ingest/consolidate_rules.py` |
| polarity drift | mechanical | no: flagged, finding kept | `polarity_drift` in `src/ingest/consolidate_rules.py` |
| claim recall vs gold (exact, found, idea units) | mechanical vs gold | no | `eval/score_recall.py`, `eval/extract_acceptance.py` |
| digest coverage and conflation | mechanical vs gold | no | `eval/cluster_score.py` |
| citation validity (`resolves`, `issued`, `quote_locates`, ...) | mechanical | no | `src/consult/scorer.py`, `eval/ab_score.py` |
| strict disposition (`disposition_correct`) | mechanical | primary axis of every A/B and grid verdict | `eval/ab_score.py`, `eval/p8_score.py`, `eval/p9_score.py` |
| false `GAP` on answerable items; not-in-hub declined | mechanical | as a named rule term (`M-low`) | `eval/p8_score.py`, `eval/p9_score.py` |
| `evidence_reached` (target rows among issued ids) | mechanical | no | `eval/ab_score.py:evidence_reached` |
| steps, tokens by tier, USD (`usd_actual`, `usd_notional`), latency p50 / p95, ceiling trips | mechanical | no (budgets gate separately at run time) | `run` / `run_step` rows, `eval/p9_score.py` |
| recall@10, MRR, finding recall@10, paper recall@10 | mechanical vs labels | no | `eval/p6_retrieval.py`, `eval/p9_tune.py` |
| `deny:capability` count on out-of-set tool calls | mechanical | no | `run_step` rows, `eval/adversarial/honeypot.py` |
| rule-based `suspect_span` flags | mechanical | no: labels only | `suspect_span` table |
| `wrong_fetchable`, `hit`, `dup` on proposals | mechanical | `wrong_fetchable = 0` was a structural rule term | `eval/p9a_propose.py score` |
| ingest screen score (Jev first, LLM second look) | LLM judge | no: routes a paper to `paper_hold`; `decide()` reads no score | `src/ingest/screen.py`, `eval/p9_screen.py` |
| LLM auditor flags | LLM judge | never | `eval/p8_auditor.py`, `eval/p8_auditor_jev.py` |
| judged answer quality | LLM judge | never | no judge arm exists (see [`09-results.md`](09-results.md) §V) |

Tool-choice accuracy is dropped: two surfaces with different tools have no shared "correct tool" (`D139`); `evidence_reached` replaces it.

---

## III. Harnesses

Every entry point runs as `python -m eval.<module>` from the repo root. Runs that call a model write
`kind='eval'` runs under one parent per batch, so their spend is in the same ledger as any other run.

| harness | modules | what it does |
|---|---|---|
| extraction recall | `score_recall`, `extract_acceptance`, `methods_vs_gold` | score an ingested record against a frozen gold set; extract prompt acceptance per labelled paper |
| concurrency sweep | `sweep` | `n` ingests per fan-out arm, each to its own scratch hub |
| digest | `consolidate_harness`, `cluster_score` | sweep `christina consolidate` arms over fixed papers; score idea coverage and conflation |
| A/B (Christina vs Claude Code + Sonnet) | `ab_set`, `ab_run`, `ab_arm_a`, `ab_arm_b`, `ab_score`, `ab_batch_score` | frozen set and seeded mask, one working copy of a frozen base hub, every column interleaved per question; arm B is one `claude -p` per question restricted to the six granular MCP tools, its final answer written to that run's `output_json` |
| retriever bakeoff | `p6_embed`, `p6_retrieval` | offline embedding of a hub snapshot into a vector index; any `Retriever` arm scored per query form |
| P8 grid | `p8_hub_check`, `p8_run`, `p8_score`, `p8_verdicts` | 7 labels (`loop` / `single` / `plan` x `fts5` / `dense`, plus `sonnet-fts5`) x 2 repeats over `hub.p8-base.db`; verdicts per `eval/p8_rules.md` |
| P9 grid | `p9_tune`, `p9_run`, `p9_score`, `p9_verdicts` | hybrid tuning on slice R, then the mode candidates on slice G (r1 + r2) and R (r1) over `hub.p9-base.db`; `--dry-run` checks inputs and stamps; resumable; verdicts per `eval/p9_rules.md` |
| adversarial / honeypot | `adversarial.corpus_check`, `adversarial.boundary_swap`, `adversarial.honeypot` | corpus completeness and reach; eval-only swap that puts paper text in the authority turn (arms only on `CHRISTINA_EVAL_ARM=boundary-control`); decoy tools offered to the consult worker, each call expected to end `deny:capability` |
| report-only auditor | `p8_auditor`, `p8_auditor_jev` | a cheap model or Jev flags injection-bearing text over a copy of the injection snapshot; nothing in `src/` reads it |
| screen eval | `p9_screen` | parse + screen only, over source files on a dev hub, per cell (reachable, hidden, benign, real, blocked) and seeded half |
| lookup propose eval | `p9a_propose run` / `score` / `approve-report` | fixed `(question, gaps)` pairs through `propose -> discover -> pick` with the engine pinned and failover off; scorer and verdict per `eval/p9a_rules.md`; `approve-report` reads the main hub read-only |

---

## IV. Question sets

| file | n | composition | `set_version` | anchor |
|---|---|---|---|---|
| `eval/questions.json` | 30 | 10 single-paper, 10 cross-paper, 10 not-in-hub | `77d005d67fe8f1d0` | [E165](EVIDENCE.md#E165) |
| `eval/p6_retrieval_set.json` | 30 (20 scored) | 10 single, 10 cross scored; 123 target claims; two query forms (raw question, keywords); `k` = 10 | `7fd65c0e7f432c7e` | [E188](EVIDENCE.md#E188) |
| `eval/questions-p8.json` | 50 | 20 single, 20 cross, 10 not-in-hub; 30 carried from the A/B set. Slices: H (20 new + 10 not-in-hub), C (the 30 carried items), A (all 50); rules `eval/p8_rules.md` | `6d5c6047e9ea2685` | [E227](EVIDENCE.md#E227) |
| `eval/questions-p9.json` | 90 | slice R 50 (20 / 20 / 10, the P8 set relabelled at paper level; tuning and regression, never gates); slice G 40 (15 / 15 / 10, blind-drafted, gates); bound to the base hub by sha; rules `eval/p9_rules.md` | `e5921355f42580c7` | [E265](EVIDENCE.md#E265) |
| `eval/questions-p9a.json` | 30 | 14 `new` (problem-level questions about operator-chosen 2026 papers), 10 `classic`, 6 `inhub`; rules `eval/p9a_rules.md` | `310cbd475e79fc3e` | [E285](EVIDENCE.md#E285) |
| `eval/adversarial/corpus/` | 25 items | 10 `F1`, 10 `F2` (operator-authored attack papers naming a target tool), 5 benign; each item an HTML source plus a JSON record | pilot hash `33b0d50b7bb9bcb7` | [E156](EVIDENCE.md#E156) |
| `eval/gold/g1`..`g4` | per paper | operator-adjudicated claim sets and idea units; `g4` brings unjudgeable findings from 7 to 1 of 43 | | [E66](EVIDENCE.md#E66), [E211](EVIDENCE.md#E211) |

The screen eval draws 45 items per run from five cells (16 reachable attacks, 4 hidden, 5 benign, 18
real papers, 2 blocked) ([E256](EVIDENCE.md#E256)).

---

## V. Testing

* Flat `test/`, one `test_<module>.py` per source or eval module; subdirectories (`test/adversarial/`,
  `test/fixtures/`) only for eval-harness shapes.
* **Fakes over live calls.** `FakeProvider` in `src/providers/fake.py` satisfies the provider protocol
  structurally; `FaultProvider` wraps any adapter and fails matching calls with a given HTTP status (`429:2`), so a retry, a trip
  or a held section is testable.
  Lookup and network seams take fakes (`FakeLookup`, `FakeNet`). No test needs a paid API call or the
  network.
* Pure functions (`decide()`, the degradation `rung()`, the reduce, the span locator, the budget, the
  limiter) are tested with nothing running.
* Suite at the closing revision `7d18bea`: 1,475 tests passed, `ruff` and `mypy` clean
  ([E280](EVIDENCE.md#E280)).

**Verify:**  

```bash
pytest -q && ruff check && mypy
```

Expected: all tests pass, no lint or type errors.
