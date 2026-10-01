# P9 pre-registered decision rules (consult modes)

Frozen with `eval/questions-p9.json` before any 9j tuning call or 9k consult (`D181`, `D166`); its
sha256 is stamped on the grid's batch parent. Written twice (index gap ruling 5 (b)): this first
write, then the `rrf_k` / `hybrid_pool` section filled at 9j step 9 before any G run; both shas are
recorded in `P9-F6`. Source: `D181`, `D182`-`D184` as amended by `D210`-`D216` and the operator
rulings of 2026-10-01 (`plans/christina/02-decide/d174-p9b-tiers-cascade.md`). Thresholds are
`[reasoned]`, not measured.

Separation everywhere: `eval.ab_score.ahead_verdict` (`D138`): ahead iff |delta| > S and
|delta| x n >= 2; S = r1/r2 spread of the reference column on the same slice.

## Grid

Four columns (`D210`), same set, base (`hub.p9-base.db`), `code_rev`, prompt set and rate card,
interleaved per question: `plan-dense`, `plan-hybrid` (low candidates), `loop-fts5` (medium),
`loop-hybrid-raised` (high candidate; 240,000 tokens / 360 s, `D212`). Slice G (n = 40: 15 single /
15 cross / 10 not-in-hub) r1 and r2; slice R (n = 50) r1. **G gates; R never gates** (regression and
tuning only). Stamp key `(eval_arm, config_version, prompt_set_version, code_rev, rate_card,
retriever)` (`D184`); nothing pools across two values of any key.

## Metrics (mechanical)

Per column, slice and repeat: strict `disposition_correct`; false `GAP` on answerable items; nh
declined; valid-citation rate with EXTRACTIVE citations counted apart and per-column denominators;
ceiling trips by name (tokens, wall, steps); median tokens (primary); USD per consult (derived);
**latency per consult, median and p95 wall seconds, and batch wall time** (operator ruling
2026-10-01). Per family on G (sp 15 / cp 15 / nh 10).

## M-low (`D181`, renamed)

A low candidate ships as `low` iff it is not behind `loop-fts5` on strict disposition by
`ahead_verdict` (S from loop-fts5 r1/r2 on G) **and** its false `GAP` on G's 30 answerable items is
**<= 4/30 in each repeat**. Both pass: `plan-dense` (cheaper). One passes: that one. Neither: no
`low` row. Expected at P8 priors (`P8-F7`): plan-dense fails (10/40, 11/40); plan-hybrid unmeasured.

## M-high (`D214`)

`loop-hybrid-raised` ships as `high` iff **all** of, on G:

1. strict disposition, high minus medium, mean of r1 and r2 **>= +0.10** (4/40);
2. high ahead of medium by **>= +0.05** (2/40) **in each repeat**;
3. valid-citation rate: medium not `ahead` of high by `ahead_verdict`;
4. nh declined **>= 9/10 in each repeat**;
5. median tokens **<= 3x** medium's in each repeat.

Reported, never gating: false `GAP`, trips by name (high tripping on >= 8/40 in a repeat is reported
"ceiling not sized to the arm"), latency, USD, plan-hybrid vs plan-dense disposition (the only
retriever-only contrast), R rows. M-high is a **configuration** comparison: no sentence attributes a
margin to the retriever or the ceiling alone. Expected at P8 priors: null.

## Outcomes

| M-low | M-high | modes shipped | default |
|---|---|---|---|
| pass | pass | low, medium, high | low |
| pass | fail | low, medium | low |
| fail | pass | medium, high | medium |
| fail | fail | medium | medium |

"Fail" includes "not separated at n". A mode not shipped is absent from `MODES` and the MCP literal
(`deny:schema`, `D211`); `high` is never the default.

## Decision procedure (operator ruling 2026-10-01)

The verdicts above inform; the operator decides. After 9k a full grid is produced: every column x
every metric above, per repeat, with one column giving pass / fail under these frozen rules. The
operator rules the mode table and the default from it. A ruling that departs from a frozen verdict is
recorded in `P9-F9` as an **override with its reason**. This file is never edited after the first G
consult.

## Trigger (`D216`)

`loop-fts5` ceiling trips (tokens + wall) on G **>= 5/40 in either repeat**: run a `loop-fts5-raised`
follow-up batch on the same set, base and `code_rev`, and re-rule the shared consult ceilings from
it. Never raised directly.

## Hybrid tuning (`D183`, `D210`, gap ruling 5 (c))

One `rrf_k` / `hybrid_pool` pair for both hybrid columns, chosen on slice R only: maximum claim
recall@10, ties to the smaller `rrf_k`, then the smaller pool. Values filled at 9j step 9:

* `rrf_k`: **10** (9j-a step 7, run `6ad3ef48...`, 2026-10-01)
* `hybrid_pool`: **10** (all six pairs tied at paper recall@10 0.8667, n = 40; picked by the tie-break)

## Power

n = 40 on G (30 answerable, 10 nh); 2 items = 0.05 is the smallest separable gap; the M-high margin
is 4 items. A true 2-3 item effect reads as null.

## Post-run label adjudication (operator ruling 2026-10-01)

G rows were accepted as blind-drafted (operator did not read every source). For open-ended
cross-paper rows (named: g-cp-03, g-cp-09; any other row on the same terms), a paper cited by any
column outside `expected_papers` is adjudicated **after** the run by the operator, **blind to which
column cited it**, from the paper's text alone. An accepted paper is added to that row's
expectations for **all four columns and both repeats**, rescored mechanically, and recorded in
`P9-F8` with the row, the paper and the reason. No other label changes after the first G consult.

## Revision 2, 2026-10-01 (before any tuning call)

Reason: slice R carries paper labels only (`expected_findings = []`), so "claim recall@10" above has
no targets. The hybrid tuning metric is **paper recall@10**: per R answerable row, the fraction of
its `expected_paper_sha256` present among the papers of the top 10 retrieved rows, averaged over
rows; ties to the smaller `rrf_k`, then the smaller pool. Nothing else changes. Operator ruling
2026-10-01.
