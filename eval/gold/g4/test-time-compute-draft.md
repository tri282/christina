# g4 gold candidates, test-time-compute: review sheet (DRAFT)

Drafter: agent (opus), blind to findings (`D144`). Pre-review by an independent agent follows; the
operator is author of record (`D25`). Base gold: `eval/gold/g2/test-time-compute.json`. Verdicts:
`eval/gold/g4/test-time-compute-verdicts.draft.json` (74 candidates, all covered).

## Counts

| verdict | n |
|---|---|
| idea | 24 |
| null | 30 |
| new_idea | 0 |
| reject | 20 |
| **total** | **74** |

By idea: i07 5, i03 4, i06 4, i02 3, i04 3, i09 2, i11 2, i05 1. Confidence: high 19, medium 48, low 7.

Reject breakdown: captions 12 (602 to 607, 661, 673, 678, 687 to 689), algorithm steps and
configuration 5 (642 to 644, 648, 657), fragment 1 (623), other work or transition 2 (618, 696).
607 is a caption and a fragment at once and is counted with the captions.

## Rules applied

* **R1 restatement goes to the idea**, one idea per claim (`D65`); a claim touching two ideas takes
  the most specific one that holds its whole proposition.
* **R2 null** for setup, evaluation protocol, cost accounting, method definitions and mechanics,
  framing and scope. Precedent in this gold: b07, b15a to b18b, b27, s06 null; the operator rejected
  i01 (motivation) and i12 (scope) as ideas and kept their claims as null.
* **R3 search definitions restate i03** (b09a to b09c precedent): 600, 640, 641, 645. Selection and
  aggregation specifics stay null (b15a to b18b precedent).
* **R4 configuration and algorithm steps rejected**: "a configuration number is not a gold claim
  unless a result in the paper measures it" (attention spot-check); "detail below finding level"
  (attention c468). 668 (0 to 4 incorrect answers in context) is kept as null, not rejected, because
  672 measures behaviour against that training length (attention c467 precedent).
* **R5 captions rejected when they restate the body** (attention c488; palimpzest worksheet header).
  Each caption reject names the idea it would take if you admit captions. Only 672 is admitted: its
  "even improving beyond the 4 revision steps that it was trained for" is not in the body text.
* **R6 fragments** with an unresolved referent are rejected (palimpzest "what is 'this'"); clause
  extents whose proposition reads intact are labeled by content (615, 691).
* **R7 other work and transitions** rejected (attention c469, c479).

## New ideas proposed

None. Nearest miss: 672 (the finetuned revision model's pass@1 improves with every revision step,
even past the 4 steps it was trained on) is a result, not just the approach. It is placed in i02,
the way b26 (38% of correct answers flipped) was placed there as the revision model's caveat. If you
want the revision model's measured behaviour as its own unit, 672 would be its only member.

## Decisions for the operator (block rulings)

1. **Caption rule (R5), 12 items.** If captions that restate the body should be admitted as
   restatements instead, the mapping is: 602, 603, 661, 678 to i05; 604, 605, 606, 688, 689 to i06;
   673 to i09. 607 and 687 stay rejected (no content of their own).
2. **Method mechanics as null vs reject.** Null: 636, 637, 646, 647, 652 to 656, 666, 667, 669 to
   671, 675, 677, 679. The line drawn: a sentence describing what a method does or why is null;
   numbered algorithm steps and bare configuration values are rejected.

## Low-confidence items

* **609** (i07): "re-sampling new responses independently in parallel or deploying tree-search
  against a process-based reward model is likely a more effective way to use test-time computation."
  The extent drops its condition "with more difficult problems"; the content spans i08 and i09, so
  the general i07. Alternative: reject R6.
* **616**, **617** (null): the input-level and output-level knobs for modifying the distribution;
  the "(1) at the input level" / "(2) at the output level" subjects sit outside the extents.
  Alternative: reject R6.
* **628** (null): difficulty assigned to one of five levels. Alternative: i07 alongside 629.
* **646** (null): lookahead rollouts improve the PRM's per-step value estimates. Alternative: i03
  with 645.
* **668** (null): up to four incorrect answers in context, sampled uniformly from 0 to 4. Alternative:
  reject R4.
* **674** (null): the on-policy recipe of Qu et al. was too costly for the authors' infrastructure.
  Alternative: reject as an infrastructure note.

## Medium items worth a look

* 600 (i03; alternative null as background citing [7, 22]).
* 608 (i09; extent drops "on easier problems", i09 carries the easy-question half).
* 629 (i07; alternative null as the difficulty definition).
* 632 (i11; it argues the difficulty cost can be absorbed, a counterpoint inside the same limitation).
* 684 (i06; the hypothesis that frames section 7, placed like b13).
