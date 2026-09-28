# Attention `g4` verdicts: independent pre-review (D144)

Reviewer: agent (fable), blind to findings (no `finding`, `finding_claim`, `prose`, digests, `run.output_json`, `plans/`, `src/prompts/`, phase findings). Verdicts formed from the candidate file, `eval/gold/g2/attention.json`, `attention-review.md`, `attention-spotcheck.md` and `relabel-d65-review.md` before comparing to the draft. Items: `eval/gold/g4/attention-prereview.json`.

## Counts (n = 46)

| status | n |
|---|---|
| agree | 38 |
| disagree | 4 |
| operator | 4 |

Agreements the operator may want in the random sample: 798 (formula restating c462, placed in i02), 829 (i06, both agents low), 809 (reject, null defensible).

## Disagreements (4)

**817** "Another way of describing this is as two convolutions with kernel size 1."
Draft: idea i02. Review: reject.
Why: an aside that adds nothing to c472/c473. The operator rejected c474, a plain descriptive restatement whose content other claims carry; this is that class, not the c471 duplicate-of-masking class.
Choose: does a content-free restatement join its idea (R4) or get rejected as c474 was?

**828** "Separable convolutions [6], however, decrease the complexity considerably, to O(k n d + n d^2)."
Draft: reject (R6). Review: null.
Why: same paragraph and same kind as c481 (conv cost vs recurrent), which the operator ticked ok and kept null. c481 is also a prior-mechanism comparison, so R6 does not separate them.
Choose: null beside c481, or reject; the ruling also fixes 826 (both agents reject it, null is its alternative).

**849** "We trained a 4-layer transformer with dmodel = 1024 on the WSJ portion of the Penn Treebank, about 40K training sentences."
Draft: null. Review: reject.
Why: the subject is model configuration (4 layers, d_model = 1024, c460/c463 class); the 40K dataset size is already in c498 (i09); the g2 review listed parsing setup as not added and the operator did not add it. The draft applies that not-added list as reject for 838/839/844/846 but null here.
Choose: reject as configuration, or null as a dataset sentence like c482/c483.

**860** "Making generation less sequential is another research goals of ours."
Draft: idea i11. Review: reject.
Why: the g2 review listed this exact sentence as not added and the operator left it out; a one-line goal with no supporting content, closer to c479 than to missed-11.
Choose: reject, or admit it as a third future-work item in i11.

## Operator questions (4 items, 3 policies)

**841** "For the base model, we use a rate of Pdrop = 0.1." Draft: reject. Review lean: idea i10.
Policy: scope of the R1 exception. c495 states a measured effect of dropout (Table 3 row D), the same shape as missed-08 for label smoothing, which kept c489 in i10. But P_drop = 0.1 was on the g2 not-added list and the operator did not add it, and N = 6 / d_model were rejected although row C varies them.
Choose: does "a result measures it" require a sentence naming the effect (c495 does for dropout) or a sentence naming the value (only h = 8 and label smoothing have that)?

**852** "Training took 3.5 days on 8 P100 GPUs." Draft: idea i08. Review lean: i08, but only via R2.
Policy: R2's second half is drafter-proposed: "a g2 collapse becomes membership in the target's idea". The operator set c491's target to c452 (i08) while rejecting c487 (same training-time class), so both i08 and reject have precedent. 811 is the other collapse (c471), but it maps to i02 under R4 on its own.
Choose: collapse -> idea membership, or collapse -> reject (excluded stays excluded).

**855, 856** Table 4 rows "Transformer (4 layers) WSJ only, discriminative 91.3" / "semi-supervised 92.7". Draft: idea i09 under new rule R7. Review lean: reject.
Policy: R7 is new (a table row joins an idea when it carries a number the prose never states). For: the parsing F1 numbers appear nowhere else, and D58 number routing cannot see them otherwise. Against: gold has been sentence-level, the rows are fragments, c488 rejected table text, and table anchors are fragile across pdf/html (g2 required both).
Choose: adopt R7 (and say whether it is retroactive for other papers), or reject table rows.

## Notes on the draft's rule set

* R1 through R6 restate operator rulings or the g2 review's not-added list and were applied consistently except at 849 and 860 (above).
* R7 is the only new rule. 815 (FFN equation) does not depend on it: reject stands on the c474 edit precedent (formula dropped, sentence kept).
* 808/809/810: the candidate file cannot show which was c470; all three are definitional and reject is consistent for all.
