# g4 gold candidates, test-time-compute: independent pre-review

Reviewer: agent (fable), blind to findings (`D144`). Verdicts formed from the candidate text plus
context, `eval/gold/g2/test-time-compute.json`, the g1 blind notes, `relabel-d65-review.md` and the
attention spot-check, then compared to the draft. Full list: `test-time-compute-prereview.json`.
Operator is author of record (`D25`).

## Counts

| status | n |
|---|---|
| agree | 58 |
| disagree | 5 |
| operator | 11 |
| **total** | **74** |

All 58 agreements match verdict and idea id. Of the drafter's 30 nulls, 25 agree; the five
non-agreements are 616, 617 (reject), 646 (i03), 666, 667 (i02). Two caption rejects are plain
agreements, not policy items: 607 ("a similar trend") and 687 (legend key) stay rejected under any
caption rule.

## Disagree

**616** "by augmenting the given prompt with an additional set of tokens that the LLM conditions on..."
Draft: null (R2 framing). Review: reject (R6). The extent is a prepositional phrase with no subject
or verb; 615 and 691 were admitted as intact clauses, this is not one. Content is b07's two-knob
framing, already null, so nothing is lost. Operator: null or reject for a subjectless phrase.

**617** "by sampling multiple candidates from the standard LM and performing surgery on these candidates"
Draft: null. Review: reject. Same as 616. Same choice.

**646** "It uses lookahead rollouts to improve the accuracy of the PRM's value estimation in each step"
Draft: null (mechanics), alternative i03. Review: i03. 645 ("modifies how beam search evaluates
steps") went to i03 but carries no content on its own; 646 is the one-line definition, the b09c class.
Operator: 645 and 646 both i03, or both null.

**666** "we sampled 64 responses in parallel at a higher temperature and post-hoc constructed multi-turn rollouts"
Draft: null (method detail). Review: i02. b08b, the intro's statement of the finetuning-data recipe,
is in i02 by the g1 merge m08 that the operator confirmed; 666 is that recipe as run (and corrects
b08b's "on-policy"). Counter-precedent: b16, b18a/b (verifier method choices) are null. Operator: does
the revision data recipe follow b08b into i02, or the b16/b18 null class.

**667** "we pair up each correct answer with a sequence of incorrect answers from this set as context"
Draft: null. Review: i02. Same question as 666. 668 to 671, 675 (context length, edit distance,
truncation) stay null as finer detail either way.

## Operator (caption policy, R5)

Eleven Figure 1/4/6/8/9 caption sentences. I would reject each under R5 as drafted, so these are
`operator` items, not disagreements. Mapping if captions that restate the body are admitted:

| claim | caption of | restates | idea if admitted |
|---|---|---|---|
| 602 | Fig 1 | revisions 4x (b04, b30) | i05 |
| 603 | Fig 1 | search 4x (b24a, b25c) | i05 |
| 604 | Fig 1 | test-time vs pretraining, Y << X | i06 |
| 605 | Fig 1 | easy questions, test-time wins | i06 |
| 606 | Fig 1 | hard questions, pretraining wins | i06 |
| 661 | Fig 4 | b24a | i05 |
| 673 | Fig 6 | s07, sequential beats parallel | i09 |
| 678 | Fig 8 | b30 | i05 |
| 688 | Fig 9 | easy or low R, test-time wins | i06 |
| 689 | Fig 9 | s10 | i06 |

**672** "Pass@1 gradually improves after each revision step, even improving beyond the 4 revision steps that it was trained for."
Draft: i02, admitted as the one caption the body does not state. Review: the admission ground does
not hold. The body sentence after 671 ("as we sample longer chains from the revision model, the
model's pass@1 at each step gradually improves", with 671 saying chains run past the four trained-on
steps) states the same result. Under R5 as written, 672 is a reject like the other eleven. If captions
are admitted, i02 is the right placement (b26 is the same model's caveat there); the drafter's
alternative of a one-member new unit is not needed. Note that the body sentence is neither a candidate
nor in gold, so the caption ruling decides whether the revision model's step-wise improvement is in
gold at all. Operator: apply R5 uniformly (reject 672) or admit captions (672 and the ten above join
their ideas).

## Noted, agreed (for the random sample)

* 609 (i07, low): the extent drops "with more difficult problems"; the sentence pair 608/609 is the
  intro's illustration of b02, and 609 spans i08 and i09, so the umbrella i07 is right.
* 628 null next to 629 i07: 629 carries the "difficulty as the base model sees it" content (pass@1
  bins), 628 only the count of levels.
* 632 (i11): a qualification inside the same limitation, placed like b26 in i02.
* 674 null: rationale for a method choice, the b16 class; not an idea, not a fragment.
* 679 null: the extent drops "there is a distribution shift"; what is left is a training-setup fact.
