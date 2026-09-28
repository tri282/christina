# g4 gold: operator review (D144, D25)

Agent-drafted (opus, one per paper) and agent pre-reviewed (fable, independent), both blind to findings/digest. Operator adjudicates: section 1 policy rulings, section 2 disagreements, section 3 a seeded random sample of agreements. Tick the box you choose; untouched boxes in section 2 default to the pre-ticked option. Per-paper detail: `<slug>-draft.md`, `<slug>-prereview.md`.

**Already checked by script:** 172 candidates = every hub claim (papers 15-17) whose located extent matches no current gold anchor (P7-F5); all 172 carry a draft and a review verdict.

| paper | candidates | agree | disagree | operator |
|---|---|---|---|---|
| test-time-compute | 74 | 58 | 5 | 11 |
| palimpzest | 52 | 37 | 10 | 5 |
| attention | 46 | 38 | 4 | 4 |

**Framing that decides most of section 1 (my recommendation).** `g4` is consumed by `cluster_score` only (D144): its job is to say which idea a hub claim belongs to, so a finding built on it is judgeable. It is not a recall target, so "should the extractor have produced this" (the g1/g2 worksheet question) is the wrong test. Under that framing: a sentence that states an idea's content belongs to that idea wherever it sits (restatement, caption, previously collapsed claim); true non-claims (fragments, narration, configuration nobody measures) stay rejects.

## 1. Policy rulings (each settles several items)

**Ruled 2026-09-27 by the operator: all six recommended options accepted.**

**Q1. Restatements.** The g1 worksheet lists "restatement" as a reject class; the palimpzest drafter treated it as superseded by D65 idea units. Affects most `idea` verdicts across all three papers.
- [x] restatement -> the idea it restates (recommended: this is what makes the 7 unjudgeable findings judgeable)
- [ ] restatement -> reject (keeps g1 rule; most unjudgeable findings stay unjudgeable)

**Q2. Prior collapses.** Claims the operator ruled `collapse -> X` in g1/g2 and excluded. palimpzest 715, 724, 742, 762, 782 (and 764 follows); attention 852.
- [x] collapse -> X's idea (recommended: "same content as X" is idea membership under D65)
- [ ] collapse binds as reject

**Q3. Figure captions restating the body.** test-time-compute 602-606 -> i05/i06, 661, 678 -> i05, 673 -> i09, 688, 689 -> i06, 672 -> i02 (607, 687 rejected either way); palimpzest 718 -> i03. Precedent: attention c488 rejected.
- [x] admit, mapped to the idea they restate (recommended; note 672 is the only carrier of the pass@1-with-longer-chains result, so rejecting drops it from gold)
- [ ] reject per c488

**Q4. Table rows (attention 855, 856, drafter's rule R7).**
- [ ] admit a table row as a claim when it is the only statement of a measured result
- [x] reject table fragments per c488 (recommended: rows are not sentences a digest cites; low impact)

**Q5. Configuration exception scope (attention 841, P_drop = 0.1).** The rule: a configuration number is not gold unless a result measures it. c495 measures a dropout effect.
- [ ] admit (c495 measures it)
- [x] reject (recommended: you rejected N = 6 under the same result; keep it narrow)

**Q6. palimpzest i09 scope.** 13 members after g4 (optimization menu, now incl. model selection, input-token reduction, filter reordering). Reviewer agrees with membership.
- [x] retitle i09 to cover them (recommended; drafter's proposed title in `palimpzest-draft.md`)
- [ ] split i09 (name the split)

## 2. Disagreements (19). Pre-ticked = pre-reviewer's verdict unless noted

**Ruled 2026-09-27 by the operator: pre-ticked verdicts accepted as marked (16 pre-reviewer, 3 draft via Q1/Q2).**

Note: some pre-reviewer rejects rest on g1 precedents that Q1/Q2 would overturn (palimpzest 703, 704 restate i03; 764 follows Q2). If you tick the recommended Q1/Q2, those three flip to the draft verdict; I apply that mechanically.

### test-time-compute

**616**: "by augmenting the given prompt with an additional set of tokens that the LLM conditions on to obtain the modified distribution"
- [x] review: reject. R6: prepositional-phrase extent ("by augmenting the given prompt with...") has no subject or verb, so no proposition; 615/691 are intact clauses, this is not. Content is b07 framing, nothing lost.
- [ ] draft: null

**617**: "by sampling multiple candidates from the standard LM and performing surgery on these candidates"
- [x] review: reject. R6: same as 616, "by sampling multiple candidates ... and performing surgery" is a phrase, not a proposition.
- [ ] draft: null

**646**: "It uses lookahead rollouts to improve the accuracy of the PRM’s value estimation in each step of the search process."
- [x] review: idea test-time-compute-i03. Consistency with 645: 645 is the lead-in with no content of its own, 646 is the one-line definition of lookahead (rollouts sharpen the PRM step value); b09c precedent puts the search definition in i03. Either both in i03 or 645 null too.
- [ ] draft: null

**666**: "Therefore, we sampled 64 responses in parallel at a higher temperature and post-hoc constructed multi-turn rollouts from these independent samples."
- [x] review: idea test-time-compute-i02. b08b (the intro sentence on the finetuning data recipe) sits in i02 by the operator-confirmed g1 merge m08; 666 is that recipe as actually done (64 parallel samples, post-hoc multi-turn rollouts). Counter-precedent: b16/b18a null (method choices).
- [ ] draft: null

**667**: "Specifically, following the recipe of [1], we pair up each correct answer with a sequence of incorrect answers from this set as context to construct multi-turn finetuning data."
- [x] review: idea test-time-compute-i02. Same as 666: pairing correct answers with incorrect-answer context is the revision finetuning recipe that b08b states at intro level.
- [ ] draft: null

### palimpzest

**703**: "The system uses a cost optimization framework — which explores the search space of AI models, prompting techniques, and related foundation model optimizations."
- [ ] review: reject. g33 precedent: 'large space of optimizations is the core feature' was rejected as generic; 703 is the abstract's version of the same sentence, no estimation or policy content.
- [x] draft: idea palimpzest-i03 (flipped by Q1/Q2)

**704**: "PALIMPZEST implements the query while navigating the trade-offs between runtime, financial cost, and output data quality."
- [ ] review: reject. g32 precedent: a purpose sentence naming the three axes with no mechanism; g53 was accepted only because it names sample data and logical+physical planning.
- [x] draft: idea palimpzest-i03 (flipped by Q1/Q2)

**705**: "PALIMPZEST applies its optimizations automatically, requiring no additional work from the user."
- [x] review: reject. g05/g47 class: unmeasured value claim ('no additional work from the user'); g21's content is 'automatically compute an implementation', which 705 does not state.
- [ ] draft: idea palimpzest-i04

**722**: "Each relation has a corresponding Schema."
- [x] review: reject. One-line data-model fact with no claim content (missed-14 'just a fact' class); the typed-schema content is already carried by g18 and g07.
- [ ] draft: idea palimpzest-i04

**723**: "The user also describes a series of operations to be applied that transform the input(s) into the output."
- [x] review: reject. Generic dataflow statement true of any query system (g34/g35 genericness rulings); g18 already carries the programming model.
- [ ] draft: idea palimpzest-i04

**732**: "This stage includes decisions specific to AI systems, such as model choice and prompt generation."
- [x] review: reject. Continuation of the step-3 narration (731); 'includes decisions such as model choice and prompt generation' states no mechanism. Model selection itself is carried by 752.
- [ ] draft: idea palimpzest-i09

**753**: "It might be fine to use a cheap, small, fast model for easy operations, and only use the expensive model for harder ones."
- [x] review: reject. Hedged rationale ('It might be fine to ...'), g13 class intuition sentence; the mechanism is already in 752.
- [ ] draft: idea palimpzest-i09

**759**: "PALIMPZEST dynamically profiles and optimizes based on these considerations and user-specified policies."
- [x] review: reject. 'based on these considerations' has no referent in the extent (g27 'what is this' ruling) and the rest is a g32-class purpose sentence.
- [ ] draft: idea palimpzest-i09

**764**: "Our first experimental claim is that PALIMPZEST can use its three optimization strategies to create a set of physical plans that offer appealing trade-offs regardless of the user policy."
- [ ] review: reject. g46 precedent: the 'second experimental claim' sentence was excluded as a collapse into its finding; 764 is the sibling 'first experimental claim', its finding is g38. Follows the collapse question (715) if the operator converts collapses to ideas.
- [x] draft: idea palimpzest-i10 (flipped by Q1/Q2)

**765**: "We have implemented the optimizations described in Section 4: model selection, code synthesis, multi-data prompt marshaling, and input token reduction."
- [x] review: null. Prototype implementation fact conditioning the results, missed-15 class (models tested, accepted null); it names the menu but states no optimization content, and says four where 764 says three.
- [ ] draft: idea palimpzest-i09

### attention

**817**: "Another way of describing this is as two convolutions with kernel size 1."
- [x] review: reject. pedagogical aside adding nothing to c472/c473; operator rejected c474, a plain descriptive restatement whose content other claims carry; not the c471 duplicate case
- [ ] draft: idea attention-i02

**828**: "Separable convolutions [6], however, decrease the complexity considerably, to O(k · n · d + n · d 2 )."
- [x] review: null. cost fact about convolutions in the same paragraph as c481, which the operator ticked ok and kept null; c481 is also a prior-mechanism comparison, so R6 does not separate them
- [ ] draft: reject

**849**: "We trained a 4-layer transformer with dmodel = 1024 on the Wall Street Journal (WSJ) portion of the Penn Treebank [25], about 40K training sentences."
- [x] review: reject. subject is model configuration (4 layers, d_model = 1024), c460/c463 class; the 40K dataset size is already carried by c498 in i09; g2 review listed parsing setup as not added and the operator did not add it; drafter applies that list as reject for 838/839/844/846 but null here
- [ ] draft: null

**860**: "Making generation less sequential is another research goals of ours."
- [x] review: reject. g2 review listed this exact sentence as not added and the operator did not add it; a one-line goal with no supporting content, closer to c479 than to missed-11; i11's title names two items and this would be a third
- [ ] draft: idea attention-i11

## 3. Spot-check: 14 of 133 agreements (seed 20260927)

Tick OK or write the fix. One wrong here means I re-open that paper's agreements of the same verdict class.

- [ ] OK  **test-time-compute 637** -> null: "Our PRM’s per-step predictions therefore correspond to value estimates of reward-to-go for the base model’s sampling policy, similar to recent work [31, 45]."
- [ ] OK  **test-time-compute 640** -> idea test-time-compute-i03: "We sample N answers independently from the base LLM and then select the best answer according to the PRM’s final answer judgement."
- [ ] OK  **test-time-compute 652** -> null: "we can view beam search as a special case of lookahead search with 𝑘 = 0"
- [ ] OK  **test-time-compute 655** -> null: "Lookahead search, however, utilizes additional compute: at each step of the search, we sample 𝑘 additional steps ahead"
- [ ] OK  **test-time-compute 683** -> null: "utilizing additional test-time computation can enable us to represent more complex distributions than the one predicted by the base LLM itself, thereby impro..."
- [ ] OK  **palimpzest 710** -> reject: "the definition of "best" can change over time: a developer might prefer "cheap and low-quality" execution when quickly testing initial proof-of-concept ideas..."
- [ ] OK  **palimpzest 741** -> idea palimpzest-i08: "The quality of plan outputs is then evaluated against the output from a “champion" plan, at the granularity of an individual operator."
- [ ] OK  **palimpzest 748** -> idea palimpzest-i09: "By evaluating all possible permutations, PALIMPZEST can potentially minimize the number of records processed, even though initial selectivities are unknown a..."
- [ ] OK  **palimpzest 751** -> reject: "Dependencies between operations are considered to ensure plan equivalence."
- [ ] OK  **palimpzest 779** -> null: "Policy A aimed to maximize quality while keeping costs below $3."
- [ ] OK  **attention 809** -> reject: "In a self-attention layer all of the keys, values and queries come from the same place, in this case, the output of the previous layer in the encoder."
- [ ] OK  **attention 833** -> reject: "Each training batch contained a set of sentence pairs containing approximately 25000 source tokens and 25000 target tokens."
- [ ] OK  **attention 838** -> reject: "We used the Adam optimizer [20] with β1 = 0.9, β2 = 0.98 and ϵ = 10−9."
- [ ] OK  **attention 840** -> reject: "In addition, we apply dropout to the sums of the embeddings and the positional encodings in both the encoder and decoder stacks."

**Operator 2026-09-27:** 13 of 14 OK (683 null stands: motivation, consistent with the g3 rejection of i01, claims -> null). **809 -> null** (setup definition, D65). Per the rule above, the other 27 attention reject agreements are re-checked for the same class: `attention-recheck.md`.

## 4. Sign-off

**Recheck ruled 2026-09-27:** 810, 816, 818, 821, 832 -> null; 808 kept reject.

- [x] Operator: rulings above are mine; freeze `g4` (author of record, D25). Signed 2026-09-27; frozen as `eval/gold/g4/{test-time-compute,palimpzest,attention}.json`.
