# P8 pre-registered decision rules

Frozen with `eval/questions-p8.json` before any P8 consult (`D166`); its sha256 is stamped on the grid's
batch parent. Source: P8-D10, P8-D11, P8-D12 as amended (`D156`, `D164`, `D166`) and §10 A1 of
`plans/christina/01-draft/phase-8-retrieval-architecture.md`. Thresholds are `[reasoned]`, not
measured.

Separation everywhere: `eval.ab_score.ahead_verdict` (`D138`): ahead iff |delta| > S and
|delta| x n >= 2; S = r1/r2 spread of the loop column under the same retriever and slice.

## M1 architecture

Per retriever, slice A (n=50): plan vs loop on `disposition_correct`. Ruling "plan-driven becomes the
default graph" iff plan is ahead, or not separated with median tokens <= 0.6 x loop, **and** the
plan-driven structural test is green (`P8-F12`). Else plan-driven stays an eval arm. A
`deny:budget:steps` on any dense consult is listed with its column in `P8-F7` and flagged in this
rule's inputs.

## M2 model vs orchestration

* Model effect: `sonnet-fts5` vs `loop-fts5` on slice C (n=30), S borrowed from `loop-fts5` r1/r2 on
  slice C (§10 A1).
* Orchestration effect: `sonnet-fts5` vs P5 arm B on slice C, reported side by side as counts, **no
  verdict**: arm B ran under P5's `set_version`, prompt set and `code_rev`.

## M3 dense as the live default

On slice H, loop column: dense not behind FTS5 on `disposition_correct` and valid-citation rate
(`ahead_verdict` not "behind"), `embed_unavailable` <= 1% of dense `search_hub` calls, and
`CAPABILITIES["worker"]` and `decide()` identical under both retrievers, asserted by test (`P8-F12`).
Else FTS5 stays the default and dense stays behind the `Settings.retriever` switch. Slice C is shown
beside H, never substituted for it. Every H rate is also reported per family (sp 10 / cp 10 / nh 10).

## Deferral triggers

* **P8-D10** (findings-first, per-paper sub-queries, MMR): in the dense loop column on slice H,
  cross-paper `evidence_reached_finding` below single-paper by more than 0.20, or cross-paper false
  `GAP` on H >= 2. Owner: the next retrieval phase.
* **P8-D11** (arm A weak-spot fixes): loop-dense false `GAP` >= 2 of 20 on cross-paper slice A items.
  Owner: a worker v4 pass, tuned on a disjoint set.
