# Attention `g4` verdicts: review sheet (DRAFT, D144)

Drafted by an agent blind to findings (no `finding`, `finding_claim`, `prose`, digests, `run.output_json`, `plans/`, `src/prompts/`). Operator is author of record (D25). Verdicts: `eval/gold/g4/attention-verdicts.draft.json`. Base gold: `eval/gold/g2/attention.json`.

## Counts (n = 46)

| verdict | n |
|---|---|
| idea | 11 |
| null | 2 |
| new_idea | 0 |
| reject | 33 |

Confidence: high 22, medium 17, low 7.

## Rules applied

* **R1** (spot-check): "a configuration number is not a gold claim unless a result in the paper measures it." Exception applied narrowly, as the operator did: h = 8 and label smoothing kept, N = 6 and d_model rejected although Table 3 row C varies them.
* **R2** (g2 precedent): same content as a g2-excluded claim keeps its verdict; a g2 collapse becomes membership in the target's idea (D65).
* **R3** (c468/c469/c470): implementation or definitional detail below finding level is rejected.
* **R4** (D65): restatement or elaboration joins its idea; setup/background with no idea unit is `null`.
* **R5** (c479, g2 missed list): bare future-work with no referent, or a hedge whose finding another claim carries, is rejected.
* **R6** (g2 missed list): prior-work mechanisms attributed to citations are rejected.
* **R7** (new, needs operator): a table row joins the idea it supports only when it carries a number the prose never states; captions stay rejected (c488).

About 20 of the 33 rejects repeat g2-excluded claims or the g2 review's "missed, considered and not added" hyperparameter list (795, 799, 800, 812, 819, 825, 830, 833-839, 844-847, 850).

## Placements (idea, null)

* **i02**: 794 (architecture overview), 798 (LayerNorm formula restating c462), 803 (purpose of decoder masking), 811 (g2 c471 collapse into c466), 817 (FFN as kernel-1 convolutions)
* **i04**: 806 (multi-head definition, "we found it beneficial")
* **i06**: 829 (layer complexity equals best-case separable conv), low
* **i08**: 852 ("Training took 3.5 days on 8 P100 GPUs", g2 c491, collapse target c452), low
* **i09**: 855, 856 (Table 4 rows, 91.3 / 92.7 F1), low
* **i11**: 860 (less sequential generation as a future goal), low
* **null**: 848 (FLOPs estimation method for Table 2), 849 (parsing setup, WSJ 40K)

## New ideas proposed

None. Every result-bearing candidate fits an existing idea.

## Low-confidence items (7)

- [ ] **826** reject: "Doing so requires a stack of O(n/k) convolutional layers..." continues rejected c480. Alternative: `null` next to c481.
- [ ] **829** i06: complexity of self-attention + FFN vs separable convolution. Alternative: `null`.
- [ ] **841** reject: `P_drop = 0.1`. c495 measures dropout (Table 3 row D), same as c489 / missed-08 for label smoothing. The operator rejected N = 6 under the same c495, so no exception was made here. Alternative: i10.
- [ ] **852** i08: follows the operator's g2 target (c452). The sentence sits in the EN-DE paragraph of section 6.1, so it may belong in i07. Alternative: reject, like c487 (training time).
- [ ] **855, 856** i09: Table 4 rows are the only place the parsing F1 numbers appear. Alternative: reject as table text (c488). Rule R7 needs a ruling.
- [ ] **860** i11: the g2 review listed it as not added and gave no reason. Alternative: reject (R5).

## Consistency notes for the operator

* 832 (BPE vocab ~37000) is rejected under R1, but g2 kept c483 as `null`, and c483 includes a 32000 word-piece vocab. c483 was kept for its dataset content.
* 808/809/810 are all rejected as the c470 class. The candidate file cannot show which of them was c470. 809 could be `null` as a definition.
