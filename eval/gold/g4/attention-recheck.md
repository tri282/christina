# Attention `g4`: re-check of 27 agreed rejects (D144, after the 809 ruling)

Reviewer: agent (fable), blind to findings (no `finding`, `finding_claim`, `prose`, digests,
`run.output_json`, `plans/`, `src/prompts/`, output dirs). Inputs: claim text from `claim`
(paper 17), `eval/gold/g2/attention.json`, `attention-review.md`, `attention-spotcheck.md`,
`eval/gold/g4/attention-prereview.md`.

Rule applied (operator, 809): a genuine definitional/setup statement of the paper's own
model or method is gold with `idea: null`. Reject stays for fragments, narration/asides,
citations of other work, and configuration values no result in the paper measures.

## Counts (n = 27)

| verdict | n |
|---|---|
| kept reject | 21 |
| to null | 6 |
| to idea | 0 |

## Changed (6)

| claim_id | new verdict | text | reason |
|---|---|---|---|
| 808 | null | The encoder contains self-attention layers. | Setup statement of own model, same paragraph and class as 809 (c470 class, now null). Thin lead-in sentence; reject is the defensible alternative if the operator wants a content floor. |
| 810 | null | Each position in the encoder can attend to all positions in the previous layer of the encoder. | Definitional statement of own method (unmasked encoder self-attention), same class as 809. |
| 816 | null | While the linear transformations are the same across different positions, they use different parameters from layer to layer. | Definitional detail of the position-wise FFN; setup like c473 minus idea content, so null not i02. |
| 818 | null | We use learned embeddings to convert the input tokens and output tokens to vectors of dimension dmodel. | Setup of own model (embedding layer), 809 class; no config number. |
| 821 | null | The positional encodings have the same dimension dmodel as the embeddings, so that the two can be summed. | Definitional statement of how positional encodings enter the model; does not state i05's sinusoidal content, so null. |
| 832 | null | Sentences were encoded using byte-pair encoding [3], which has a shared source-target vocabulary of about 37000 tokens. | Data/preprocessing setup, same paragraph and class as c482/c483 (kept null in g2; c483 carries the 32000 word-piece vocabulary). The [3] cites the BPE method, not the claim. |

## Kept reject (21)

| claim_id | reason |
|---|---|
| 795 | N = 6 config (c460) |
| 799 | d_model config (c463) |
| 800 | decoder N = 6 (c464) |
| 812 | masking implementation (c468) |
| 815 | bare formula fragment |
| 819 | weight tying, [30] (c469) |
| 820 | implementation detail (c468 class) |
| 825 | operator rejected (c480) |
| 826 | prior-mechanism comparison (c480 paragraph; flips only if 828 goes null) |
| 830 | bare future work (c479) |
| 831 | hedge aside (g2 not-added) |
| 834 | hardware (c485) |
| 835 | step timing (c486) |
| 836 | restates c456 (g2 not-added) |
| 837 | training time (c487) |
| 839 | warmup hyperparameter |
| 844 | checkpoint-averaging config |
| 845 | checkpoint-averaging config |
| 846 | beam config, [38] |
| 847 | inference-length config, [38] |
| 850 | parsing beam config |
