# Idea-cluster labels, palimpzest: review sheet (DRAFT)

**Status: draft for operator adjudication** (`D25`, `D49`). This sheet proposes labels over the 49
frozen `g1` gold claims. The proposed file is `eval/gold/g2/palimpzest.draft.json`. Claims are
byte-identical to `g1` apart from the added `merge_group` key. As in ttc, every claim carries the
key, set to `null` when the claim has no group. Nothing in `eval/gold/g1/` was touched.

**Conventions taken from `g1/test-time-compute.json`.**

* Dedupe = one idea restated in **3 or more** claims (`D44`'s "more than two"). All 3 ttc dedupe
  clusters have 3 to 5 members. A pair restating one idea therefore goes into a merge group, as
  ttc-m29 and ttc-m35 do.
* Merge = complementary facts that together make one finding. Most groups are adjacent sentences,
  as in ttc-m18, m21, m23 and m24. A group may also span sections, as ttc-m25 does (b25 with b30).
* A claim can sit in one dedupe cluster and one merge group at the same time. ttc does this with
  b23d, b25a, b25c and b30. No claim is in two merge groups.
* A dedupe cluster may hold members with different numbers. ttc's "4x" cluster does: 16 vs 64
  and 64 vs 256. See note N1.

**Evidence base.** The worksheet's collapse verdicts were cast on candidates that were then
excluded: g08, g21, g31, g36, g40, g43, g46 and g47. None of them is a gold claim. A verdict
counts as evidence only where its target, or the idea it collapsed into, is still in the gold set.

---

## High confidence

### 1. pz-m01 (merge): the AI throughput figure and what it implies

* `palimpzest-missed-01`: a high-quality open source LLM on a modern GPU processes about 100-125 tokens per second, yielding a throughput of less than 1 KB per second, assuming that each token averages 5 bytes
* `palimpzest-missed-02`: These numbers are many orders of magnitude worse than any other component of the modern data processing stack, such as storage, network bandwidth, SQL query processing time, and so on.

Rationale: missed-02 opens with "These numbers" and needs missed-01's figure as its referent. The
two sentences are a number followed by its consequence.
Worksheet: your note on missed-02 said "Collapsible, need some extra context".

- [x] accept  - [ ] reject  - [ ] edit:

### 2. pz-m06 (merge): how per-operator estimates compose into plan estimates

* `palimpzest-g25`: PALIMPZEST estimates the quality of each physical plan by composing its per-operator estimates
* `palimpzest-g26`: it sums the runtime and cost of each operator and takes the product of their qualities
* `palimpzest-g28`: For quality metrics such as accuracy, taking the product of qualities is consistent with our operator independence assumption.

Rationale: three adjacent sentences. The first states the rule, the second the formula
("Specifically, ..."), the third the formula's justification. The shape matches ttc-m18.
g28 is also in dedupe cluster 4.
Worksheet: none. Your g28 verdict ties it back to g23.

- [x] accept  - [ ] reject  - [ ] edit:

### 3. pz-m07 (merge): evaluation workload denominators

* `palimpzest-missed-17`: We evaluated PALIMPZEST using the Real Estate Search workload, which consists of 100 manually scraped real estate listings from Boston and Cambridge, MA.
* `palimpzest-missed-18`: Of the listings, 23 met all criteria.

Rationale: both sentences come from one paragraph. Together they give n=100 and 23 positives,
and missed-18 has no referent without missed-17.
Worksheet: none.

- [x] accept  - [ ] reject  - [ ] edit:

### 4. dedupe, existing and unchanged: "operator independence assumption"

* `palimpzest-g23`: In practice, we make the simplifying assumption that operators are independent.
* `palimpzest-g28`: For quality metrics such as accuracy, taking the product of qualities is consistent with our operator independence assumption.
* `palimpzest-missed-08`: Our assumption of operator independence is strong, however it makes estimating plan costs for an exponentially large space of plans tractable and still results in the optimizer selecting plans which perform well in practice

Rationale: this is your `g1` cluster, carried over verbatim. **Flag, not an edit:** g28 reads
more like a complement (independence licenses the product of qualities) than a restatement. If
you drop it, the cluster falls to 2 members and would stop being a dedupe under the >2 rule.
g23 and missed-08 would then be covered by pz-m04 (block 12), if you accept that group.
Worksheet: g28's verdict says "this limitation is known/somewhat assumed from g23".

- [x] accept  - [ ] reject  - [ ] edit:

## Medium confidence

### 5. pz-m02 (merge): the convert operator, from its role to its definition, implementation and semantics

* `palimpzest-g07`: The core intellectual difference between PALIMPZEST and previous database-style systems is the addition of the relational convert operator, which transforms an object of one user-defined schema to another.
* `palimpzest-missed-03`: The Convert operator transforms a typed data object with schema A into a new object with a different schema B, by computing the set of fields in schema B which do not explicitly exist in schema A.
* `palimpzest-missed-04`: One physical implementation of convert uses an LLM: the fields of schema A will be marshaled into a prompt as key-value pairs along with the user-provided field descriptions, and the LLM will be asked to produce the output field(s) for schema B.
* `palimpzest-missed-05`: The correct behavior of a convert operation is often implied only by the user’s specification of the input and output Schemas.

Rationale: missed-03, missed-04 and missed-05 are adjacent (definition, LLM lowering, where the
semantics come from), and I would rate that core high on its own. g07 comes from the intro and
repeats missed-03's "schema to schema" while adding the "core difference" framing. g07 is
included because a g07 and missed-03 pair on its own would be a 2-member same-idea set, which
lands in a merge anyway.
Worksheet: g08 was collapsed into g07. g08 was "This operator, implemented using various methods,
often based on foundation models", which is essentially missed-04's content, so you already
treated convert's role and its implementation as one idea.
Suggested edit if g07 should stand alone: drop g07 and keep missed-03, missed-04 and missed-05.

- [x] accept  - [ ] reject  - [ ] edit:

### 6. pz-m05 (merge): quality measured against a GPT-4 champion, and what that does and does not guarantee

* `palimpzest-missed-10`: We also infer a distribution of the quality of each operator by comparing its performance to that of the operator which uses the “champion model" (e.g. GPT-4 in our experiments, but generally the most expensive and/or highest quality model).
* `palimpzest-g24`: While there is no guarantee that the champion model’s output is correct, computing quality in this manner guarantees that (at worst) we can identify operators and plans which provide similar output quality to the champion model at a fraction of the cost.
* `palimpzest-g30`: We currently test against the plan which uses GPT-4 for every operation

Rationale: missed-10 and g24 are adjacent and complementary, a mechanism followed by its
guarantee. g30 sits about 1.3k characters later, in the Plan Executor paragraph, and restates
"champion = GPT-4".
Worksheet: none.

- [x] accept  - [ ] reject  - [ ] edit:

### 7. pz-m08 (merge): the PLAN 1 result and the two optimizations that produced it

* `palimpzest-g38`: PALIMPZEST was able to produce physical plans (e.g. PLAN 1) that obtained 3.3x lower runtime, 2.9x lower cost, and up to 1.1x better F1-score than the GPT-4 baseline.
* `palimpzest-g42`: The plan re-ordered the execution of the convert and filter operations such that the text-based operators were executed before the image-based operators.
* `palimpzest-g39`: The plan used input token reduction to trim the real-estate listing text by 50%.

Rationale: the paper says "The physical plan for PLAN 1 achieved improved performance ... through
the combination of two optimizations. First, [g42] ... Second, [g39]". That is one result with
its two causes, the same shape as ttc-m21 (results plus explanation). g38 is also in dedupe
cluster 11.
Worksheet: none.
Suggested edit if you want g38 out: keep g42 and g39 as a pair, and I would rate the pair high.

- [x] accept  - [ ] reject  - [ ] edit:

### 8. pz-m09 (merge): the baseline fails to format, the user can't know in advance, so plans are chosen at runtime

* `palimpzest-missed-21`: It is worth mentioning that the GPT-4 baseline plan occasionally failed to format its output(s) correctly, which contributed to its lower F1-score.
* `palimpzest-missed-22`: users rarely know ahead of time whether a model will succeed for a given prompt and input
* `palimpzest-missed-23`: A key benefit of using PALIMPZEST is that it can detect bad plans for the user at runtime, and select better ones instead.

Rationale: all three sit in one paragraph and form one argument: an observation, the premise it
illustrates, and the capability that answers it. missed-22 alone is a bare premise.
Worksheet: none.
Suggested edit if missed-21 should stay with the results: keep missed-22 and missed-23 as a pair.
missed-21 is also a caveat on g38's F1 figure.

- [x] accept  - [ ] reject  - [ ] edit:

### 9. pz-m10 (merge): the policy-experiment finding and its numbers

* `palimpzest-g48`: Overall, we found that PALIMPZEST identifies plans in the space of physical candidates which (1) offer significant performance improvements over the GPT-4 baseline, (2) generally satisfy policy constraints, and (3) have speedups and cost savings which outweigh the optimization overhead.
* `palimpzest-g45`: The plans chosen by PALIMPZEST achieved (on average) 67.5% lower runtime, 65.7% lower cost, and 6% better F1-score than the baseline GPT-4 plan.

Rationale: two consecutive sentences. g48 has parts (2) and (3), which g45 lacks, and g45 has the
numbers that g48 lacks. The shape matches ttc-m24 (results plus "this result demonstrates").
Both claims are also in dedupe cluster 11.
Worksheet: g46 was collapsed into g48 ("accept/collapse"). g46 has been excluded.

- [ ] accept  - [] reject  - [x] edit: dedupe with pz-m08, different numbers (times vs. percentage) but same meaning, also g48 the 3 points merge-able with pz-m08

### 10. dedupe: "sentinel plans sample execution statistics to estimate plan costs"

* `palimpzest-g29`: The Plan Executor executes a small set of sentinel plans to gather sample data on plan execution statistics
* `palimpzest-missed-09`: PALIMPZEST executes a set of sentinel plans on a small set of validation examples, where each plan uses a different model for its LLM-enabled operations.
* `palimpzest-missed-20`: During sample-based statistics collection, we used 5% of the workload’s total input size to run our sentinel plans, which gathered data to help estimate the cost of all plans.

Rationale: the paper describes the sentinel step three times: in the optimizer section, in the
Plan Executor paragraph, and in the evaluation setup. Each copy adds a detail (one model per
plan, 5%). The core idea is the same in all three.
Worksheet: the agent draft's Uncertain section flagged g29 and missed-09 as "adjacent enough" to
keep one, and you kept both.
**Note N1:** missed-20 carries "5%", which the others lack. Under `D58` the system would route
this cluster to merge rather than keep-one. See N1 at the end.

- [x] accept  - [ ] reject  - [ ] edit:

### 11. dedupe: "PALIMPZEST plans beat the GPT-4 baseline on runtime, cost and F1"

* `palimpzest-g38`: PALIMPZEST was able to produce physical plans (e.g. PLAN 1) that obtained 3.3x lower runtime, 2.9x lower cost, and up to 1.1x better F1-score than the GPT-4 baseline.
* `palimpzest-g45`: The plans chosen by PALIMPZEST achieved (on average) 67.5% lower runtime, 65.7% lower cost, and 6% better F1-score than the baseline GPT-4 plan.
* `palimpzest-g48`: Overall, we found that PALIMPZEST identifies plans in the space of physical candidates which (1) offer significant performance improvements over the GPT-4 baseline, (2) generally satisfy policy constraints, and (3) have speedups and cost savings which outweigh the optimization overhead.

Rationale: this is the paper's headline, restated three times, the way ttc's "4x" cluster is.
g38 is one plan in the trade-off experiment, g45 is the average in the policy experiment, and
g48 is the qualitative summary.
Worksheet: g46 was collapsed into g48. g46 is the same idea again ("better end-to-end runtime,
cost, and quality than a naive plan"), so you already treated this idea as restated.
**Note N1:** the numbers differ across members (3.3x/2.9x/1.1x against 67.5%/65.7%/6%). This
matches ttc's 4x cluster, but under `D58` the system cannot keep-one this cluster.

- [ ] accept  - [ ] reject  - [x] edit: sames as pz-m08 and pz-m10

## Low confidence

### 12. pz-m04 (merge): exponential plan space, and independence as the answer

* `palimpzest-missed-07`: In the worst case, this would require enumerating an exponentially large number of physical plans and estimating the performance of each one.
* `palimpzest-g23`: In practice, we make the simplifying assumption that operators are independent.
* `palimpzest-missed-08`: Our assumption of operator independence is strong, however it makes estimating plan costs for an exponentially large space of plans tractable and still results in the optimizer selecting plans which perform well in practice

Rationale: the paper's own construction is "In the worst case, [missed-07]. However, in practice,
[g23] ... [missed-08]". That is a problem followed by its answer. The agent draft said of
missed-07 that it is "cite-paired with g23". Confidence is low because g23 and missed-08 already
sit in dedupe cluster 4, so this group mostly adds missed-07.
Worksheet: none.

- [ ] accept  - [ ] reject  - [x] edit: I thought we merge this independence thing above already?

### 13. pz-m03 (merge): two estimation challenges for SAPP optimizers

* `palimpzest-g15`: Additionally, assessing output quality without labeled data often relies on error-prone heuristics or costly comparisons with a superior model.
* `palimpzest-g17`: The system must also forecast how various physical optimizations, like using multiple models or reducing image resolution, will affect these metrics.

Rationale: the two sentences are adjacent items in one list of challenges (the list's first item,
g14, was excluded). The shape matches ttc-m33 (two items from one list). Confidence is low
because they are two separate challenges, not one finding.
Worksheet: none.

- [x] accept  - [ ] reject  - [ ] edit:

---

## Considered and not clustered

* **g41 and missed-16.** Both come from one paragraph: record-at-a-time iterator execution
  against parallel implementations. They are contrasting facts, not one finding. Your g40
  collapse (into g41) and g47 collapse point into this paragraph, but both collapsed claims were
  excluded.
* **g04, g53 and missed-06.** g04 selects on cost, time and quality by user preference. g53 is
  the conclusion's restatement ("uses sample data to balance runtime, cost, and quality"), and
  your verdict on it was "accept/collapse". missed-06 is the policy language. This could be a
  dedupe of g04 and g53, but a pair falls under the >2 threshold. As a merge, the claims are
  about 30k characters apart and g53 also carries the sentinel idea. Left out as ambiguous.
* **g06 alone.** It has two collapse verdicts (g21 and g36 into g06), but both collapsed claims
  were excluded, and no other gold claim carries "declarative enables optimizations".
* **g22 and missed-11.** "Only filter pushdown" against Convert Reordering. The paper
  contradicts itself here (agent draft, Uncertain section). That is a conflict, not a
  complement.
* **g42 and missed-11.** g42 is an instance of the Convert Reordering mechanism. Pairing them was
  plausible, but g42 fits better in pz-m08 with the result it explains.
* **g37 and g48(3).** The 13.1s overhead is the denominator for "savings outweigh overhead". The
  claims sit in different experiments and g48 is already grouped.
* **g44.** Vision-model calls dominate the cost. It qualifies g38, but its own collapse target
  (g43) was excluded, and it is a standalone prototype limitation.
* **g15 with missed-10 and g24.** g15 names the problem (quality without labels) that the
  champion-model mechanism answers. The claims are far apart, so g15 was left in pz-m03.
* **g18, g19 and g20.** These are adjacent Overview facts about the programming model, each
  independently citable.
* **g11 and g12.** The SAPP definition and the joint-optimization premise are separate claims.
* **missed-12, missed-13 and missed-15.** These are distinct optimizations and a model list, with
  no restatement elsewhere.
* **missed-19 and g30.** Baseline justification against the champion plan. Both involve GPT-4,
  but in different roles (evaluation baseline against the quality oracle).

## Notes

* **N1 (`D58` interaction).** Dedupe clusters 10 and 11 hold members with numbers the other
  members lack. The label follows ttc's precedent, whose 4x cluster holds 16/64 and 64/256.
  Under `cr2` the system routes such clusters to merge, so a correct system output may never
  produce a dedupe finding for them. Scoring them against dedupe findings only (`D55`) would then
  count a correct routing as a miss. Deciding how the scorer treats a dedupe label that `D58`
  forces to merge is your call, and the same question already applies to ttc.
* **N2 (coverage).** 30 of 49 claims carry a label. That is more than the brief's "most claims
  belong to no cluster" allowed, but ttc sits at 39 of 66 in merge groups alone. Rejecting both
  low-confidence blocks drops coverage to 27 of 49. Taking each suggested edit as well (drop g07
  from pz-m02, g38 from pz-m08, missed-21 from pz-m09) drops it to 25 of 49.

## Count summary

| label | n | members |
|---|---|---|
| dedupe clusters | 3 (1 existing and 2 new) | 9 claims |
| merge groups | 10 (`pz-m01` to `pz-m10`) | 27 claims |
| claims labeled (union) | **30 of 49** | 19 unlabeled |
| by confidence | 4 high, 7 medium, 2 low | blocks 1-4, 5-11, 12-13 |

---

## Adjudication outcome (operator, 2026-09-22) -> frozen as `eval/gold/g2/palimpzest.json`

* Accepted as drafted: blocks 1, 2, 3, 4 (existing dedupe, g28 kept), 5, 6, 7, 8, 10, 13.
* Block 9 (`pz-m10`) and block 11: the headline result is **one idea restated**, and g48's three
  points belong with PLAN 1. Applied as: dedupe {g38, g45, g48} kept; `pz-m08` extended to
  {g38, g42, g39, g48}; `pz-m10` dropped (g45 no merge group).
* Block 12 (`pz-m04`): rejected, the independence idea is already carried by block 4 and `pz-m06`.
  missed-07 stays unlabeled.
* Conventions confirmed: same-idea pairs go into merge groups; a claim may sit in one dedupe and one
  merge group.
* N1 ruled as `D59`.
* Result: 3 dedupe clusters, 8 merge groups (`pz-m01`-`m03`, `m05`-`m09`), **29 of 49** claims
  labeled. Claims byte-identical to `g1`. sha256 `b8b9763e957bc5712d046eca19b0dc27840934a82e5c3817e9dd7d9254c057d0`,
  frozen 2026-09-23T01:47:22Z.
