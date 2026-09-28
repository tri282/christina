# g4 gold candidates, palimpzest: review sheet (DRAFT)

Drafter: agent (opus), blind to findings (`D144`). Pre-review by an independent agent follows; the
operator is author of record (`D25`). Base gold: `eval/gold/g3/palimpzest.json`. Verdicts:
`eval/gold/g4/palimpzest-verdicts.draft.json` (52 candidates, all covered).

## Counts

| verdict | n |
|---|---|
| idea | 28 |
| null | 4 |
| new_idea | 0 |
| reject | 20 |
| **total** | **52** |

By idea: i09 13, i04 5, i03 4, i10 3, i05 1, i06 1, i08 1. Confidence: high 26, medium 23, low 3.

## Rules applied

* **R1 prior adjudication binds.** 13 candidates are verbatim repeats of claims the operator already
  ruled on. Reject/exclude stays reject (707=g01, 719=g13, 743=g32, 746=g34, 770=missed-14,
  775=g43). A collapse into X takes X's idea: 715=g08 to i05, 724=g21 to i04, 742=g31 to i03,
  782=g47 to i09, 762=g40 to null (g41 is null). 744 is the g27 fragment with a slightly longer
  extent, still a fragment. 730 matches g34/g35 in content.
* **R2 restatement goes to the idea** (abstract, method, results), per `D65`.
* **R3 i09 is the optimization menu**, as the D65 review grouped it. Definitions and mechanisms of
  each item go there, including items its title omits: model selection (752, 753), input token
  reduction (760, 761), filter reordering (747, 748). Claim 765 names the implemented set.
* **R4 setup.** Evaluation protocol that a reported result is measured against is null (policies
  A/B/C, 779 to 781; Table 2 and g48(2) measure them). Missed-17/19 precedent.
* **R5 reject classes** from the worksheet header and operator rulings: motivation framing (709,
  710, 711), figure captions (716, 717, 718), signposting (776), fragments (744, 778), generic
  equivalence (751).
* **R6 pipeline narration** keyed to figure/algorithm steps that states no idea content is rejected
  (729, 731, 739), under the g34/g35 rulings.

## New ideas proposed

None. Every result-bearing candidate restates i03, i06, i08, i09 or i10.

**Title note for the operator:** i09's title lists convert reordering, code synthesis, row/column
prompting and parallel operators. With R3 it now also holds model selection, input token reduction
and filter reordering. Consider retitling it "Optimization menu: model selection, code synthesis,
prompt marshaling, input token reduction, operator reordering, parallel operators".

## Low-confidence items

* **713** (i04): "Python library ... thin abstraction over an underlying relational algebra". The
  relational half restates g18 (i04), but the library half matches g19, which the operator left
  null.
* **718** (reject): the Figure 2 caption, which fully restates i03. Goes to i03 if captions are
  admitted. 716 (i04) and 717 (i03) follow the same call, both medium.
* **753** (i09): hedged model-selection rationale ("might be fine to use a cheap ... model"). Could
  also be rejected as a hedge.

## Medium items worth a look

* 705 (i04 via the g21 precedent; alternative: reject as an unmeasured value claim like g05).
* 731, 739 (reject as narration; alternative: i03).
* 764 (i10: the first experimental claim, following g46's collapse into g48).
* 765 (i09; alternative: null as a prototype fact).
* 759 (i09; alternative: i03).
* 779 to 781 (null; alternative: reject as configuration).
