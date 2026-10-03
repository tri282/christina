# P9a pre-registered decision rules (propose: memory vs lookup)

Frozen with `eval/questions-p9a.json` before the smoke (`D201`, `D209`, 9m step 3); its sha256 is
stamped on every batch parent. Source: `D201`, `D204`-`D209` and the operator rulings of 2026-09-30
to 2026-10-02 (`plans/christina/02-decide/d191-p9a-research-surface.md`). Thresholds `[reasoned]`.

## Arms

* `memory`: `propose_memory` (titles and ids from the model; ids resolved after the run by arXiv
  `by_id`, 0 OpenAlex credits).
* `lookup/openalex`: `propose` v3 queries -> `discover` (OpenAlex search, pinned, failover off) ->
  `pick`. **"lookup" in the rule below means this arm.**
* `lookup/arxiv`: as above on the arXiv API (form F-A), pinned, failover off. **Report-only**, r1
  only, no rule.

## Set

30 rows: `new` 14 (one problem-level question per operator paper, label = its own id),
`classic` 10 (P8 not-in-hub questions, operator-confirmed `acceptable_ids`; two rows,
nh-c-12 and nh-c-13, are software-documentation questions with `acceptable_ids = []` unless the
operator rules otherwise), `inhub` 6 (dev-hub papers; `acceptable_ids = []`, own id in
`duplicate_ids`). Title-token rule on `new`: at most one non-stopword title token in question + gaps.

## Metrics (per arm x slice x repeat, counts with denominators)

`hit` (a proposal's base id in `acceptable_ids`), `fetchable` (resolves and parseable), `resolves`
(arXiv `by_id` non-empty), `title_agree` (normalised-token Jaccard >= 0.8 between the proposal's
title and the resolved record's, arXiv `by_id` title, every arm), `wrong_fetchable` (the P3-F8
failure: in the `memory` arm, fetchable and (not `resolves` or not `title_agree`); in a lookup arm,
fetchable and not `resolves` only, operator ruling 2026-10-02 option B: the id comes from the
vendor's own record and a merged published title may differ from the preprint's, so lookup title
disagreements are listed with both titles, report-only), `dup` (a proposal already in the hub, by id
or alias), tokens
per node, USD, lookups, latency, failures by class. On-topic beyond `acceptable_ids` is an operator
read, report-only.

## Rule

`lookup/openalex` becomes the only propose path iff, **in each repeat**:

1. `wrong_fetchable(lookup) = 0` over all slices (structural: `pick` chooses only from verified
   candidates; a non-zero is a defect);
2. `(hit(lookup) - hit(memory)) / 14 >= 3 / 14` on `new` (hit counts per question);
3. `hit(lookup) >= hit(memory) - 1` on `classic` (counts).

`approve-report` (the approve-time `agree` / `beyond` series, D201 (iv)) reads the main hub
read-only and writes nothing.

Otherwise the rows are reported and the operator rules. Expected (`D201` (i)): `hit(memory)` on `new`
near 0 (the papers postdate the model's training); `classic` is the term that can fail.

## Schedule and voiding (operator rulings 2026-10-02)

One evening across the 00:00 UTC credit reset: smoke (1-2 items x 2 arms, <= 30 OpenAlex credits),
credit check >= 930, r1; after the reset, credit check >= 950, r2. `memory` and `lookup/arxiv` any
time. A `quota` row inside a repeat voids that repeat (rows kept, labelled `voided`, excluded); it
reruns whole after the next reset. Nothing partial is pooled. The two end-to-end `christina ask`
consults run after r2.

## Decision procedure

As P9: the verdict informs, the operator decides; a ruling that departs from it is recorded in
`P9-F19` as an override with its reason. This file is never edited after the first smoke call.
