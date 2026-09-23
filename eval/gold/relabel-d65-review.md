# D65 gold relabel: review sheet (DRAFT)

## Agent pre-review (2026-09-22)

Second reviewer, blind (no `finding` / `finding_claim`, no `run.output_json`, nothing under `plans/christina/04-plan/phase-1b/`, no `b4-*` / `d60-*`, no `src/prompts/`). Ruled only where the answer follows from your stated rules, your earlier adjudications (g1 blind notes, g2 palimpzest outcome, attention spot-check), or the paper's plain text. A ticked box is a ruling; a `keep null` ruling leaves the promote box unticked. Partial rulings are marked and their open half is in the list below. Every ruling is yours to reverse when you sign.

**Counts** (items = ideas + null lines + overlap resolutions; flags counted separately)

| paper | ruled | left | notes |
|---|---|---|---|
| test-time-compute | 16 | 12 | ideas 5/7, nulls 6/5, overlaps 5/0; i06 partial (counted left) |
| palimpzest | 12 | 11 | ideas 5/7, nulls 4/4, overlaps 3/0; i06, i10 partial (counted left) |
| attention | 15 | 6 | ideas 7/4, nulls 3/1, overlaps 4/1, plus flag c464 ruled |
| flags (5) | 1 | 2 | ruled: c464; partial: folds (4 of 10 ruled), low-confidence placements (missed-09 ruled); left: at-m09, ttc's 12 unanchorable |

**Edits made as rulings** (the rest of the rulings are accept-as-drafted or keep-null, no change to the JSON)

* attention `c464`: `excluded` verdict `collapse -> c460` becomes **plain `reject`** (`collapsed_into: null`). It is "Decoder: ... a stack of N = 6 identical layers", the same configuration class as c460/c463 you rejected.

No other JSON change is ruled: every other ruling accepts the draft's placement.

**Left for you** (priority order; this is the whole remaining job)

1. [ ] **ttc's 12 HTML-unanchorable claims**: adjudicate in this `g2` edit or not; either way, state it in `decisions_log`.
2. [ ] **Large folds, one idea or split**: ttc i08 (m21+m23, 11 claims: split by budget / by difficulty?); ttc i07 (difficulty dedupe + b03/b12/s04: finding vs mechanism?); ttc i09 (m28+m29+s07); pz i02 (m03 + g11/g12); attention i02 (m01+m02+m05); attention i10 (m12+m14+c495).
3. [ ] **Attention at-m09** (`c458`, `c476`, `missed-06`): in i06 or null. Note from the text: c458 is in §2 Background and its "this" is the number of operations to relate two *distant positions* (path length, vs ConvS2S/ByteNet), not sequential operations or parallelism; c476/missed-06 (§4) are the parallelism/complexity argument.
4. [ ] **New ideas built from claims no g2 group held** (does a reader need it?): ttc i01 (b01), pz i03 (g04/g53/missed-06), pz i04 (g06/g18), pz i09 (optimization menu; also missed-11 vs g22 contradiction), pz i12 (g44).
5. [ ] **Low-confidence members**: ttc b26 (i02 or null), ttc b13 (i06; its text sits in §4 *Datasets* as the reason for choosing MATH), ttc i12 whole (b33/s11 or null); pz missed-07 (i06 or null), pz g37 (i10 or null); attention missed-07 (i04, null or own idea), attention c501 (null or an idea).
6. [ ] **Null promotions not ruled**: ttc b07, b14, b17, s06, b36; pz g19, g20, g22, g41.
7. [ ] Reverse any agent ruling you disagree with, then sign.

---

**Status: agent draft for operator adjudication** (`D25`, `D65`). The agent drafted, you are author of record. Drafted blind: no `finding` / `finding_claim` rows, no `run.output_json`, no phase-1b findings, no `b4-*.json`, no `src/prompts/`.

Files: `eval/gold/g2/test-time-compute.draft.json` (g2), `eval/gold/g3/palimpzest.draft.json` (g3), `eval/gold/g2/attention.idea-draft.json` (g2, spot-check ticks applied). Claims byte-identical to their sources minus `merge_group`, verified by script.

Ideas are ordered by role (problem, approach, result, limitation), then by first position in the PDF (`D61`'s read order). The role is the agent's guess, used only for ordering; it is not stored in the JSON.

## Digest previews (the 60-70% test)

**test-time-compute**

1. Letting an LLM spend more compute at inference time is a route to models that improve their own outputs
2. Revisions: finetune a model to revise its own answer step by step, because prompting off-the-shelf models does not work
3. Search: sample candidate solutions and pick or prune them with a process reward model (PRM) verifier, by best-of-N or tree search
4. Compute-optimal scaling: for each prompt, choose the test-time strategy's settings that maximize accuracy under a fixed compute budget
5. Compute-optimal allocation matches or beats best-of-N with about 4x less test-time compute, for both search and revisions
6. Test-time compute can stand in for pretraining on easy and medium questions (beating a 14x larger model, FLOPs-matched), but pretraining wins on the hardest
7. Which strategy works best depends on question difficulty as the base model sees it, and a verifier-predicted difficulty is enough to choose
8. Beam search beats best-of-N at low budgets and on medium-hard questions, but loses at high budgets and on easy questions by over-exploiting the PRM
9. Sequential revisions beat parallel sampling at equal budget, and the best sequential-to-parallel mix depends on difficulty: easy questions want all-sequential
10. On the hardest questions, no test-time method helps much
11. Estimating question difficulty itself costs non-trivial test-time compute, which the experiments do not count
12. Not studied: PRM tree search combined with revisions, or critique-and-revise methods

**palimpzest**

1. LLM inference is orders of magnitude slower than every other part of the data-processing stack
2. AI data-processing workloads (SAPPs) need their AI and conventional steps optimized jointly, which is hard because cost and quality must be predicted without labels
3. The optimizer estimates cost, time and quality for candidate plans and picks one to match a user policy
4. Users write declarative programs over typed datasets, which lets Palimpzest apply optimizations otherwise unavailable
5. The core addition is the convert operator: an LLM-implemented transformation from one user-defined schema to another
6. Plan estimates compose per-operator estimates (sum cost and time, multiply quality) under a strong operator-independence assumption that keeps the exponential plan space tractable
7. Sentinel plans run on a small sample to gather execution statistics for estimating plan costs
8. Quality is measured against a champion model (GPT-4), which guarantees at worst champion-level quality at a fraction of the cost
9. Physical optimizations include convert reordering, replacing LLM calls with synthesized code, row- vs column-wise prompting, and parallel operators
10. Palimpzest's chosen plans beat the GPT-4 baseline on runtime, cost and F1 (e.g. 3.3x faster, 2.9x cheaper), mostly by reordering operators and trimming input tokens
11. Palimpzest catches bad plans at runtime (e.g. the GPT-4 baseline's formatting failures) that users could not foresee
12. Vision-model calls dominate cost and runtime, and the prototype cannot optimize them away

**attention**

1. The Transformer: the first sequence transduction model built entirely on attention, with no recurrence or convolution
2. Encoder and decoder are stacks of layers combining multi-head self-attention and a position-wise feed-forward network, with residuals and layer norm; the decoder adds attention over the encoder and masks future positions
3. Scaled dot-product attention: a softmax over query-key dot products divided by the square root of dk, so large dk does not saturate the softmax
4. Multi-head attention: 8 parallel heads attend to different representation subspaces; one head is 0.9 BLEU worse, too many also hurts, and heads learn distinct syntactic and semantic roles
5. Sinusoidal positional encodings, chosen for relative-position attention and extrapolation to longer sequences; learned embeddings do about as well
6. Self-attention needs only a constant number of sequential operations (vs O(n) for recurrence), so the Transformer parallelizes better and trains far faster
7. WMT14 English-German: new state of the art at 28.4 BLEU, more than 2 BLEU over all prior models including ensembles
8. WMT14 English-French: new single-model state of the art (41.8 BLEU in the abstract, 41.0 in the results) at a fraction of prior training cost
9. The Transformer generalizes to English constituency parsing, beating nearly all prior models without task-specific tuning
10. Model variations: bigger models and dropout help, smaller attention keys hurt, and label smoothing hurts perplexity but raises BLEU
11. Future work: restricted local attention for very long inputs, and modalities beyond text

## Flags for the operator (read before ticking)

* **Low-confidence placements:** ttc `b26` in the revisions idea, ttc idea on unstudied combinations (`b33`, `s11`); palimpzest optimization-menu idea (`missed-11/12/13/16`), `missed-07` in the independence idea, `g37` in the headline idea; attention `missed-09` in EN-DE, `c458` in the parallelization idea, `missed-07` in multi-head, `c501` as null. — **agent ruling (partial):** attention `missed-09` in EN-DE accepted (the sentence sits in the §6.1 EN-DE paragraph, right after c490, and says the same SOTA-over-ensembles result for the base model). — **left for operator:** all the others (list item 5; c458 is item 3).
* **Attention at-m09 claims** (`c458`, `c476`, `missed-06`): you dropped the group; they are not recreated as an idea but placed in the parallelization idea as the reason it holds. If 'dropped' meant 'not an idea', set all three to null. — **left for operator:** in i06 or null? (g2 "unlabeled" did not mean `null`, so the drop does not decide it; see list item 3 for c458's context.)
* **Attention `c464`** is excluded as a collapse into `c460`, which you have now rejected. Left untouched; say if it should point elsewhere or become a plain reject. `c491`'s target was moved to `c452`, as your c487 line said.
  - [x] **agent ruling:** c464 becomes a plain `reject` (`collapsed_into: null`): its text is "Decoder: The decoder is also composed of a stack of N = 6 identical layers.", the N = 6 configuration you rejected in c460, same class as c463.
* **ttc's 12 claims unanchorable in HTML** are not adjudicated here; `decisions_log` says you may do it in this same `g2` edit. — **left for operator:** adjudicate the 12 now or defer, and say which in `decisions_log`.
* **Folds of several labeled groups into one idea** (each is a ruling you may reverse): ttc m21+m23, m28+m29, headline dedupe+m24, difficulty dedupe+b03/b12/s04; palimpzest m06+independence dedupe, headline dedupe+m08, m03+g11/g12; attention m01+m02+m05, m06+m07, m12+m14+c495. — **agent ruling (partial):** four folds follow from your own words and are accepted: ttc headline dedupe+m24 (your g1 blind note on 25: "Same as 24 ... very very merge-able", and b25c is in the headline dedupe); pz m06+independence dedupe (your g2 block-12 ruling: "the independence idea is already carried by block 4 and pz-m06"); pz headline dedupe+m08 (your g2 block 9/11 edit); attention m06+m07 (both are the positional-encoding choice; c496/missed-05 are its ablation, restated). — **left for operator:** ttc m21+m23, m28+m29, difficulty dedupe+b03/b12/s04; pz m03+g11/g12; attention m01+m02+m05, m12+m14+c495 (list item 2).

---

## test-time-compute

`eval/gold/g2/test-time-compute.draft.json` (from `eval/gold/g1/test-time-compute.json`)

### Ideas

#### test-time-compute-i01 (problem, medium): Letting an LLM spend more compute at inference time is a route to models that improve their own outputs

* `b01`: Enabling LLMs to improve their outputs by using more test-time computation is a critical step towards building generally self-improving agents that can operate on open-ended natural language.

Why: The only problem statement in the claim set; the question the paper answers is how best to spend that compute.

- [ ] accept  - [x] reject  - [ ] edit: — **left for operator:** is the motivation sentence (b01, no g1 group) a digest idea, or null as framing?

Note: claim, not a finding

#### test-time-compute-i02 (approach, medium): Revisions: finetune a model to revise its own answer step by step, because prompting off-the-shelf models does not work

* `b08a`: Since prompting off-the-shelf models is not effective at enabling effective revisions at test time, we specifically finetune models to iteratively revise their answers in complex reasoning-based settings.
* `b08b`: To do so, we utilize the approach of finetuning on on-policy data with Best-of-N guided improvements to the model response
* `b26`: We find that indeed, similar to Qu et al. [28], around 38% of correct answers get converted back to incorrect ones with our revision model using a naïve approach.

Why: ttc-m08 as labeled. b26 (naive revision flips ~38% of correct answers to wrong) added: a caveat of the revision model, the reason answers are selected with a verifier or majority vote. b26 is the low-confidence member; null is the alternative.

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** m08 itself is as labeled; does b26 (38% of correct answers flipped by naive revision) belong here or go null?

#### test-time-compute-i03 (approach, high): Search: sample candidate solutions and pick or prune them with a process reward model (PRM) verifier, by best-of-N or tree search

* `b09a`: The most canonical way to use such a verifier is by applying best-of-N sampling, wherein we sample N complete solutions and then select the best one according to a verifier [7
* `b09b`: However, this approach can be further improved by training a process-based verifier [22], or a process reward model (PRM), which produces a prediction of the correctness of each intermediate step in an solution, rather than just the final answer.
* `b09c`: We can then utilize these per-step predictions to perform tree search over the space of solutions, enabling a potentially more efficient and effective way to search against a verifier, compared to naïve best-of-N

Why: ttc-m09 as labeled: the search mechanism.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your g1 merge group (your blind item 9, one sentence group) converted one-to-one under `D65`.

#### test-time-compute-i04 (approach, high): Compute-optimal scaling: for each prompt, choose the test-time strategy's settings that maximize accuracy under a fixed compute budget

* `b10a`: To this end, for any given approach of utilizing test-time compute (e.g., revisions and search against a verifier in this paper, various other methods elsewhere), we define the “test-time compute-optimal scaling strategy” as the strategy that chooses hyperparameters corresponding to a given test-time strategy for maximal performance benefits on a given prompt at test time.
* `b10b`: Formally, define Target(𝜃, 𝑁, 𝑞) as the distribution over natural language output tokens induced by the model for a given prompt 𝑞, using test-time compute hyper-parameters 𝜃, and a compute budget of 𝑁.
* `b10c`: We would like to select the hyper-parameters 𝜃 which maximize the accuracy of the target distribution for a given problem.

Why: ttc-m10 as labeled: the paper's central definition.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your g1 merge group (blind item 10) converted one-to-one; the paper's central definition.

#### test-time-compute-i05 (result, high): Compute-optimal allocation matches or beats best-of-N with about 4x less test-time compute, for both search and revisions

* `b04`: By appropriately allocating test-time compute in this way, we are able to greatly improve test-time compute scaling, surpassing the performance of a best-of-N baseline while only using about 4x less computation with both revisions and search (Sections 5 and 6
* `b11`: Despite being only an approximate solution to the problem shown in Equation 1, we find that it can still induce substantial improvements in performance over a baseline strategy of allocating this inference-time compute in an ad-hoc or uniformly-sampled manner.
* `b24a`: We see that in the low generation budget regime, using both the oracle and predicted difficulty, compute-optimal scaling can nearly outperform best-of-N using up to 4x less test-time compute (e.g. 16 verses 64 generations
* `b24b`: While in the higher budget regime, some of these benefits diminish with the use of predicted difficulty, with oracle bins we still see continued improvements from optimally scaling test-time compute.
* `b24c`: This result demonstrates the performance gains that could be obtained by adaptively allocating test-time compute during search.
* `b25c`: Moreover, by selecting the best search setting for a given question difficulty and test-time compute budget, we can nearly outperform best-of-N using up to 4x less test-time compute.
* `b30`: For both oracle and predicted difficulty bins, we see that compute-optimal scaling can outperform best-of-N using up to 4x less test-time compute (e.g. 64 samples verses 256
* `b32`: By applying such a compute-optimal scaling strategy, we find that can improve the efficiency of test-time compute scaling by a factor of 2 − 4×.
* `s01`: Using this compute-optimal strategy, we can improve the efficiency of test-time compute scaling by more than 4× compared to a best-of-N baseline.

Why: The headline: the g1 dedupe {b04, b25c, b30, b32, s01} folded with ttc-m24 {b24a, b24b, b24c}, the search-section statement of the same 4x result, and b11 (the approximate solution still beats ad-hoc/uniform allocation). Mirrors the palimpzest fold of the headline dedupe with pz-m08. Members carry different numbers (16 vs 64, 64 vs 256, 2-4x, >4x): one idea restated, as the operator ruled in g1.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your g1 headline dedupe plus m24, which your blind note on item 25 calls "Same as 24 ... very very merge-able" (b25c is a dedupe member); b11 states the same result qualitatively (compute-optimal beats ad-hoc/uniform allocation).

#### test-time-compute-i06 (result, high): Test-time compute can stand in for pretraining on easy and medium questions (beating a 14x larger model, FLOPs-matched), but pretraining wins on the hardest

* `b05`: We find that on easy and intermediate questions, and even hard questions (depending on the specific conditions on the pretraining and inference workload), additional test-time compute is often preferable to scaling pretraining.
* `b06`: This finding suggests that rather than focusing purely on scaling pretraining, in some settings it is be more effective to pretrain smaller models with less compute, and then apply test-time compute to improve model outputs.
* `b13`: We expect test-time compute to be most helpful when models already have all the basic “knowledge” needed to answer a question, and instead the primary challenge is about drawing (complex) inferences from this knowledge.
* `s02`: Additionally, in a FLOPs-matched evaluation, we find that on problems where a smaller base model attains somewhat non-trivial success rates, test-time compute can be used to outperform a 14× larger model.
* `s09`: Test-time and pretraining compute are not 1-to-1 “exchangeable
* `s10`: However, on challenging questions which are outside a given base model’s capabilities or under higher inference requirement, pretraining is likely more effective for improving performance.

Why: ttc-s09 {s09, s10} folded with the intro's statement of the same trade-off (b05, b06), the 14x result (s02) and the hypothesis that frames it (b13).

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling (partial):** s09, s10, b05, b06, s02 are one idea (the intro and §7 state the same test-time vs pretraining trade-off; s02 is its 14x FLOPs-matched number). — **left for operator:** b13 here or null? In the text b13 opens §4 *Datasets* as the reason MATH was chosen, not as part of the pretraining trade-off.

#### test-time-compute-i07 (result, medium): Which strategy works best depends on question difficulty as the base model sees it, and a verifier-predicted difficulty is enough to choose

* `b02`: With both approaches, we find that the efficacy of a particular test-time compute strategy depends critically on both the nature of the specific problem at hand and the base LLM used.
* `b03`: We also show that a notion of question difficulty (Section 4) from the perspective of the base LLM can be used to predict the efficacy of test-time computation, enabling us to practically instantiate this ‘compute-optimal’ strategy given a prompt.
* `b12`: Therefore, we approximate the problem’s difficulty via a model-predicted notion of difficulty, which performs the same binning procedure over the the averaged final answer score from a learned verifier (and not groundtruth answer correctness checks) on the same set of 2048 samples per problem.
* `b25a`: We find that the efficacy of any given verifier search method depends critically on both the compute budget and the question at hand.
* `b31`: In general, we found that the efficacy of a given approach heavily correlates with the difficulty of the problem from the perspective of the base LLM’s capabilities.
* `s04`: We found this notion of model-specific difficulty bins to be more predictive of the efficacy of using test-time compute in contrast to the hand-labeled difficulty bins in the MATH dataset.

Why: The g1 dedupe {b02, b25a, b31} (efficacy depends on the question) folded with b03 (difficulty predicts efficacy), b12 (difficulty predicted from verifier scores, no ground truth) and s04 (model-specific bins beat MATH's hand labels): one idea, how the compute-optimal choice is made in practice. Could be split into 'efficacy depends on difficulty' (result) and 'difficulty as the selector' (approach) if you want the finding and the mechanism apart.

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** one idea, or split 'efficacy depends on difficulty' {b02, b25a, b31} from 'predicted difficulty as the selector' {b03, b12, s04}?

#### test-time-compute-i08 (result, medium): Beam search beats best-of-N at low budgets and on medium-hard questions, but loses at high budgets and on easy questions by over-exploiting the PRM

* `b19`: We see that at low generation budgets, beam search performs best, but as we scale the budget further the improvements diminish, falling below the best-of-N baseline.
* `b20`: On the medium difficulty problems (bins 3 and 4), we see beam search demonstrating consistent improvements over best-of-N.
* `b21a`: As shown in Figure 3 (left), with smaller generation budgets, beam search significantly outperforms best-of-N.
* `b21b`: However, as the budget is scaled up, these improvements greatly diminish, with beam search often underperforming the best-of-N baseline.
* `b21c`: We also see that, lookahead-search generally underperforms other methods at the same generation budget, likely due to the additional computation inducted by simulating the lookahead rollouts.
* `b21d`: The diminishing returns from search are likely due to exploitation of the PRM’s predictions.
* `b22`: This explains why the most powerful search method (i.e., lookahead search) underperforms the most.
* `b23a`: In Figure 3 (right) we see that while in aggregate, beam search and best-of-N perform similarly with a high generation budget, evaluating their efficacy over difficulty bins reveals very different trends.
* `b23b`: On the easy questions (levels 1 and 2), the stronger optimizer of the two approaches, beam search, degrades performance as the generation budget increases, suggesting signs of exploitation of the PRM signal.
* `b23c`: In contrast, on the harder questions (levels 3 and 4), beam search consistently outperforms best-of-N.
* `b25b`: Specifically, beam-search is more effective on harder questions and at lower compute budgets, whereas best-of-N is more effective on easier questions and at higher budgets.

Why: ttc-m21 (by budget, with the exploitation explanation and lookahead) and ttc-m23 (by difficulty) folded, plus b19/b20 (restatements) and b25b (the section summary, which states both axes in one sentence). Largest idea on the paper (11 claims). If too large: split by budget {b19, b21a-d, b22} and by difficulty {b20, b23a-c}, b25b to either.

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** keep the 11-claim fold of m21+m23 as one idea, or split by budget / by difficulty? (b25b states both axes, so a split must pick a side for it.)

#### test-time-compute-i09 (result, medium): Sequential revisions beat parallel sampling at equal budget, and the best sequential-to-parallel mix depends on difficulty: easy questions want all-sequential

* `b28a`: Sampling answers in parallel may act as more of a global search process, that could in principle, provide coverage over many totally different approaches for solving a problem, for instance, different candidates might utilize different high-level approaches altogether.
* `b28b`: Sequential sampling, on the other hand, may work more as a local refinement process, revising responses that are already somewhat on the right track.
* `b28c`: Due to these complementary benefits, we should strike a balance between these two extremes by allocating some of our inference-time budget to parallel sampling (e.g. √ 𝑁) and the rest to sequential revisions (e.g. √ 𝑁
* `b29a`: We see, in Figure 7 (left), that indeed, at a given generation budget, there exists an ideal sequential to parallel ratio, that
* `s07`: We see in Figure 6 (right), that with both the verifier-based and majority-based selection mechanisms sampling solutions in sequence outperforms sampling them in parallel.
* `s08`: Specifically, easier questions benefit from purely sequential test-time compute, whereas harder questions often perform best with some ideal ratio of sequential to parallel compute.

Why: ttc-m28 (why: parallel is global search, sequential is local refinement, so balance them) folded with ttc-m29 (the ideal ratio exists and depends on difficulty) and s07 (sequential beats parallel).

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** m28 + m29 + s07 as one sequential-vs-parallel idea, or two ('sequential beats parallel' and 'the best ratio depends on difficulty')?

#### test-time-compute-i10 (limitation, high): On the hardest questions, no test-time method helps much

* `b23d`: On the most difficult questions (level 5), no method makes much meaningful progress.
* `b34`: Additionally, we found that across the board these schemes provided small gains on hard problems; future work should work to develop new ways of using test-time compute which can circumvent this limitation.
* `s03`: That said, with the most challenging questions, we observe very little benefits from scaling up test-time compute.

Why: The g1 dedupe as labeled.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your g1 dedupe 'little or no gain on the hardest questions', converted one-to-one.

#### test-time-compute-i11 (limitation, high): Estimating question difficulty itself costs non-trivial test-time compute, which the experiments do not count

* `b35`: While this scheme was effective, estimating our notion of difficulty requires applying a non-trivial amount of test-time compute itself.
* `s05`: This is a crucial avenue for future work (see Section 8) and our experiments do not account for this cost largely for simplicity, since our goal is to present some of the first results of what is in fact possible by effectively allocating test-time compute.

Why: ttc-m35 as labeled.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your g1 merge group m35 (b35 + accepted s05), converted one-to-one.

#### test-time-compute-i12 (limitation, low): Not studied: PRM tree search combined with revisions, or critique-and-revise methods

* `b33`: While we combined verifiers with revisions in Section 6, we did not experiment with PRM tree-search techniques in combination with revisions.
* `s11`: Neither did we study other techniques such as critique and revise [23

Why: ttc-m33 as labeled. Low: a minor scope note; null is the alternative if you want fewer ideas.

- [ ] accept  - [x] reject  - [ ] edit: — **left for operator:** does a reader need this scope note as an idea, or do b33/s11 go null?

### `idea: null` (promote any by ticking)

**setup**

- [ ] promote `b27`: the equal-budget sequential vs parallel comparison design. "To test the efficacy of modifying the proposal distribution via revisions, we setup an even comparison between..." — **agent ruling:** keep null; an experimental-protocol fact (`D60`/`D62`: setup is citable support, never an idea alone).

**minor**

- [ ] promote `b07`: framing sentence (test-time compute as modifying the predicted distribution); the search and revision ideas carry the content. "First, we view the use of additional test-time compute through the lens of modifying the model’s predicted dis..." — **left for operator:** null framing, or support for the search/revision ideas?
- [ ] promote `b14`: a PRM trained on that dataset is easy to exploit; motivates the PRM training choice. "We found that it was easy to exploit a PRM trained on this dataset via even naïve strategies such as best-of-N..." — **left for operator:** a finding about PRM exploitability (your blind item 14: "Assertion/Result"), or null?
- [ ] promote `b15a`: PRM step-wise aggregation (method detail, ttc-m15). "To do this, we first aggregate each individual answer’s per-step scores to obtain a final score for the full a..." — **agent ruling:** keep null; verifier aggregation is a configuration choice (`D62`), support not an idea.
- [ ] promote `b15b`: PRM inter-answer aggregation (method detail, ttc-m15). "We then aggregate across answers to determine the best answer (inter-answer aggregation" — **agent ruling:** keep null; same as b15a (configuration, `D62`).
- [ ] promote `b16`: last-step PRM score used as the answer score (method detail). "Rather than aggregating the per-step scores by taking the product or minimum [22, 45], we instead use the PRM’..." — **agent ruling:** keep null; configuration choice (`D62`).
- [ ] promote `b17`: last-step aggregation performed best (result on a method choice). "We found this to perform the best out of all aggregation methods we studied (see Appendix E" — **left for operator:** a result on a method choice; null, or does a reader need it?
- [ ] promote `b18a`: best-of-N weighted selection (method detail, ttc-m18). "We follow Li et al. [21] and apply “best-of-N weighted” selection rather than standard best-of-N." — **agent ruling:** keep null; answer-selection configuration (`D62`).
- [ ] promote `b18b`: what best-of-N weighted does (method detail, ttc-m18). "Best-of-N weighted selection marginalizes the verifier’s correctness scores across all solutions with the same..." — **agent ruling:** keep null; same as b18a (configuration, `D62`).
- [ ] promote `s06`: PRM beats an ORM baseline. "We also compared to an ORM baseline (Appendix F) but found that our PRM consistently outperforms the ORM." — **left for operator:** null, or support for the search idea (i03)?
- [ ] promote `b36`: future vision: distill test-time outputs back into the base LLM. "However, in the future, we envision that the outputs of applying additional test-time compute can be distilled..." — **left for operator:** null future vision, or an idea (limitation / future work)?

### Overlap resolutions

* `b23d` was in ttc-m23 + dedupe 'little or no gain on the hardest questions' -> **hardest-questions limitation**: it is the level-5 instance of that limitation; the rest of m23 is the beam-vs-best-of-N-by-difficulty result. — **agent ruling:** accept; you put b23d in the hardest-questions dedupe in g1.
* `b25a` was in ttc-m25 + dedupe 'efficacy depends on difficulty' -> **difficulty idea**: its content is 'efficacy depends on budget and question', the dedupe's idea; m25 dissolved. — **agent ruling:** accept; your g1 dedupe membership, and the text is that idea.
* `b25c` was in ttc-m25 + headline dedupe -> **headline 4x idea**: it is the 4x statement for search. — **agent ruling:** accept; your g1 headline dedupe membership.
* `b30` was in ttc-m25 + headline dedupe -> **headline 4x idea**: it is the 4x statement for revisions. — **agent ruling:** accept; your g1 headline dedupe membership.
* `b25b` was in ttc-m25 only (m25 dissolved by the three moves above) -> **beam search vs best-of-N idea**: it is the search section's summary of budget and difficulty trends. — **agent ruling:** accept; its text is beam vs best-of-N by budget and difficulty, whatever you decide on splitting i08.

### Counts

| ideas | claims | labeled | null | single-claim ideas |
|---|---|---|---|---|
| 12 | 66 | 55 | 11 | 1 |

---

## palimpzest

`eval/gold/g3/palimpzest.draft.json` (from `eval/gold/g2/palimpzest.json`)

### Ideas

#### palimpzest-i01 (problem, high): LLM inference is orders of magnitude slower than every other part of the data-processing stack

* `missed-01`: a high-quality open source LLM on a modern GPU processes about 100-125 tokens per second, yielding a throughput of less than 1 KB per second, assuming that each token averages 5 bytes
* `missed-02`: These numbers are many orders of magnitude worse than any other component of the modern data processing stack, such as storage, network bandwidth, SQL query processing time, and so on.

Why: pz-m01 as labeled.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your g2 block 1 (accepted, high), converted one-to-one.

#### palimpzest-i02 (problem, medium): AI data-processing workloads (SAPPs) need their AI and conventional steps optimized jointly, which is hard because cost and quality must be predicted without labels

* `g11`: SAPPs (1) combine traditional data processing and AI elements, (2) potentially process large amounts of data, and (3) can be decomposed into a tree of operations over sets of data objects.
* `g12`: The ideal implementation of an AI system for a SAPP workload will jointly optimize its AI-and conventional data processing elements.
* `g15`: Additionally, assessing output quality without labeled data often relies on error-prone heuristics or costly comparisons with a superior model.
* `g17`: The system must also forecast how various physical optimizations, like using multiple models or reducing image resolution, will affect these metrics.

Why: pz-m03 (the two estimation challenges) folded with the SAPP definition (g11) and the joint-optimization premise (g12): one problem statement. Split back into {g11, g12} and pz-m03 if you read them as two.

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** one problem idea, or split {g11, g12} (SAPPs need joint optimization) from pz-m03 (estimation without labels)? Your g2 kept g11/g12 apart as "separate claims".

#### palimpzest-i03 (approach, medium): The optimizer estimates cost, time and quality for candidate plans and picks one to match a user policy

* `g04`: PALIMPZEST estimates the cost, time, and quality of each one, then chooses a program based on runtime user preferences.
* `g53`: It integrates logical and physical planning for optimal execution and uses sample data to balance runtime, cost, and quality
* `missed-06`: The current policies are predefined to focus on runtime, cost, or quality, with customizable parameters set by users.

Why: No prior group; the g2 label review left {g04, g53, missed-06} 'ambiguous' as a pair-level dedupe. Under D65 they are one idea: plan selection by policy. g53 also mentions sample data (the sentinel idea); placed here for its 'balance runtime, cost, and quality'.

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** new idea from claims g2 left 'ambiguous'; is policy-driven plan selection a reader idea, and does g53 (your worksheet: "accept/collapse") belong here or with sentinel sampling (i07)?

#### palimpzest-i04 (approach, medium): Users write declarative programs over typed datasets, which lets Palimpzest apply optimizations otherwise unavailable

* `g06`: By using a high-level, type-focused, and declarative language, PALIMPZEST can exploit many optimizations that are not otherwise available.
* `g18`: PALIMPZEST treats its programs primarily as a form of computing relational views: the user specifies a (set of) input relation(s) (called Datasets) and a target output relation to be computed.

Why: No prior group. g06 (declarative enables optimizations) with g18 (programs as relational views over Datasets): the programming model.

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** new idea from ungrouped claims (your worksheet on g06: "weak but ok"); a reader idea, or null?

#### palimpzest-i05 (approach, high): The core addition is the convert operator: an LLM-implemented transformation from one user-defined schema to another

* `g07`: The core intellectual difference between PALIMPZEST and previous database-style systems is the addition of the relational convert operator, which transforms an object of one user-defined schema to another.
* `missed-03`: The Convert operator transforms a typed data object with schema A into a new object with a different schema B, by computing the set of fields in schema B which do not explicitly exist in schema A.
* `missed-04`: One physical implementation of convert uses an LLM: the fields of schema A will be marshaled into a prompt as key-value pairs along with the user-provided field descriptions, and the LLM will be asked to produce the output field(s) for schema B.
* `missed-05`: The correct behavior of a convert operation is often implied only by the user’s specification of the input and output Schemas.

Why: pz-m02 as labeled.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your g2 block 5 (accepted with g07), converted one-to-one.

#### palimpzest-i06 (approach, medium): Plan estimates compose per-operator estimates (sum cost and time, multiply quality) under a strong operator-independence assumption that keeps the exponential plan space tractable

* `g23`: In practice, we make the simplifying assumption that operators are independent.
* `g25`: PALIMPZEST estimates the quality of each physical plan by composing its per-operator estimates
* `g26`: it sums the runtime and cost of each operator and takes the product of their qualities
* `g28`: For quality metrics such as accuracy, taking the product of qualities is consistent with our operator independence assumption.
* `missed-07`: In the worst case, this would require enumerating an exponentially large number of physical plans and estimating the performance of each one.
* `missed-08`: Our assumption of operator independence is strong, however it makes estimating plan costs for an exponentially large space of plans tractable and still results in the optimizer selecting plans which perform well in practice

Why: pz-m06 folded with the independence dedupe {g23, g28, missed-08}; the operator's g2 ruling on pz-m04 ('the independence idea is already carried by block 4 and pz-m06') reads them as one. missed-07 (exponential plan space) added low-confidence: it is the problem independence answers; null is the alternative.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling (partial):** the fold of pz-m06 with the independence dedupe is accepted; your g2 block-12 line reads them as one ("already carried by block 4 and pz-m06"). — **left for operator:** missed-07 here or null? You rejected pz-m04, the group that attached it to independence, as redundant; g2 "unlabeled" did not mean null.

#### palimpzest-i07 (approach, high): Sentinel plans run on a small sample to gather execution statistics for estimating plan costs

* `g29`: The Plan Executor executes a small set of sentinel plans to gather sample data on plan execution statistics
* `missed-09`: PALIMPZEST executes a set of sentinel plans on a small set of validation examples, where each plan uses a different model for its LLM-enabled operations.
* `missed-20`: During sample-based statistics collection, we used 5% of the workload’s total input size to run our sentinel plans, which gathered data to help estimate the cost of all plans.

Why: Dedupe as labeled. missed-20 carries the 5% sample size (setup), kept with the idea it conditions.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your g2 block 10 dedupe, converted one-to-one; missed-20's 5% is setup, and setup may be support of the idea it conditions (`D62`).

#### palimpzest-i08 (approach, high): Quality is measured against a champion model (GPT-4), which guarantees at worst champion-level quality at a fraction of the cost

* `missed-10`: We also infer a distribution of the quality of each operator by comparing its performance to that of the operator which uses the “champion model" (e.g. GPT-4 in our experiments, but generally the most expensive and/or highest quality model).
* `g24`: While there is no guarantee that the champion model’s output is correct, computing quality in this manner guarantees that (at worst) we can identify operators and plans which provide similar output quality to the champion model at a fraction of the cost.
* `g30`: We currently test against the plan which uses GPT-4 for every operation

Why: pz-m05 as labeled.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your g2 block 6, converted one-to-one.

#### palimpzest-i09 (approach, low): Physical optimizations include convert reordering, replacing LLM calls with synthesized code, row- vs column-wise prompting, and parallel operators

* `missed-11`: Convert Reordering, rearranging convert operations within the plan. It is particularly effective when expensive convert operations can be postponed until after selective filters that do not depend on their outputs, thus saving computation.
* `missed-12`: By substituting LLM calls with synthesized functions based on a set of sample inputs, PALIMPZEST significantly reduces runtime and costs.
* `missed-13`: Row-centric processing involves a single LLM call for multiple outputs from one input record, while column-centric processing may enhance accuracy by focusing on one field at a time.
* `missed-16`: many operations — including the convert operator — have parallel implementations that take advantage of parallelism offered by the underlying service or hardware

Why: No prior group; the g2 review kept these as distinct optimizations. Grouped as 'the optimization menu', one reader idea. Low: could be four nulls, or four ideas; missed-11 also conflicts with g22 ('only filter pushdown').

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** one 'optimization menu' idea, four ideas, or four nulls? (Your g2 kept these as distinct optimizations, ungrouped.)

#### palimpzest-i10 (result, high): Palimpzest's chosen plans beat the GPT-4 baseline on runtime, cost and F1 (e.g. 3.3x faster, 2.9x cheaper), mostly by reordering operators and trimming input tokens

* `g37`: The optimization process took 13.1s.
* `g38`: PALIMPZEST was able to produce physical plans (e.g. PLAN 1) that obtained 3.3x lower runtime, 2.9x lower cost, and up to 1.1x better F1-score than the GPT-4 baseline.
* `g39`: The plan used input token reduction to trim the real-estate listing text by 50%.
* `g42`: The plan re-ordered the execution of the convert and filter operations such that the text-based operators were executed before the image-based operators.
* `g45`: The plans chosen by PALIMPZEST achieved (on average) 67.5% lower runtime, 65.7% lower cost, and 6% better F1-score than the baseline GPT-4 plan.
* `g48`: Overall, we found that PALIMPZEST identifies plans in the space of physical candidates which (1) offer significant performance improvements over the GPT-4 baseline, (2) generally satisfy policy constraints, and (3) have speedups and cost savings which outweigh the optimization overhead.

Why: The headline dedupe {g38, g45, g48} folded with pz-m08 {g38, g42, g39, g48}, as the operator's g2 edit on blocks 9/11 said ('same idea, g48 mergeable with pz-m08'). g37 (13.1s optimization time) added low-confidence: it is the overhead g48(3) says the savings outweigh; null is the alternative.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling (partial):** the fold of the headline dedupe {g38, g45, g48} with pz-m08 {g38, g39, g42, g48} is your own g2 edit on blocks 9 and 11; accepted. — **left for operator:** g37 (13.1s optimization time) here or null? g2 did not group it ("different experiments").

#### palimpzest-i11 (result, medium): Palimpzest catches bad plans at runtime (e.g. the GPT-4 baseline's formatting failures) that users could not foresee

* `missed-21`: It is worth mentioning that the GPT-4 baseline plan occasionally failed to format its output(s) correctly, which contributed to its lower F1-score.
* `missed-22`: users rarely know ahead of time whether a model will succeed for a given prompt and input
* `missed-23`: A key benefit of using PALIMPZEST is that it can detect bad plans for the user at runtime, and select better ones instead.

Why: pz-m09 as labeled.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your g2 block 8, converted one-to-one.

#### palimpzest-i12 (limitation, medium): Vision-model calls dominate cost and runtime, and the prototype cannot optimize them away

* `g44`: the majority of the cost and runtime on this workload are dominated by calls to the vision model — which cannot be optimized away using the methods in our current prototype.

Why: Single claim, unlabeled in g2. The paper's one stated limitation on its headline workload.

- [ ] accept  - [x] reject  - [ ] edit: — **left for operator:** a single ungrouped claim promoted to an idea; does a reader need this limitation?

### `idea: null` (promote any by ticking)

**setup**

- [ ] promote `missed-15`: the three OpenAI models tested. "We currently test the system using the gpt-3.5-turbo-0125, gpt-4-0125preview, and gpt-4-vision-preview OpenAI ..." — **agent ruling:** keep null; models tested is a setup fact (`D62`).
- [ ] promote `missed-17`: Real Estate Search workload, 100 listings (pz-m07, D65). "We evaluated PALIMPZEST using the Real Estate Search workload, which consists of 100 manually scraped real est..." — **agent ruling:** keep null; pz-m07 -> null is `D65`'s own conversion rule, and your dataset-size guidance.
- [ ] promote `missed-18`: 23 of 100 listings met all criteria (pz-m07, D65). "Of the listings, 23 met all criteria." — **agent ruling:** keep null; same as missed-17 (`D65`, pz-m07).
- [ ] promote `missed-19`: why single-model GPT plans were chosen as baselines. "We chose these plans as baselines because they represent the performance one might expect if they naively impl..." — **agent ruling:** keep null; why the baselines were chosen is a protocol fact (`D62`).

**minor**

- [ ] promote `g19`: used as a Python library, no language-specific features. "Unlike SQL, PALIMPZEST is intended mainly to be used as a library in a host language: the current implementati..." — **left for operator:** null, or support for the programming-model idea (i04)?
- [ ] promote `g20`: future: AI-based groupby and aggregation. "in the future groupby and aggregation could also be implemented using AI-based operations." — **left for operator:** null, or a future-work idea?
- [ ] promote `g22`: only filter pushdown as a logical optimization (contradicts missed-11 in the source). "For our prototype implementation, the only logical optimization we consider is filter pushdown, but more optim..." — **left for operator:** null, or with the optimization idea (i09) despite contradicting missed-11? Tied to your i09 decision.
- [ ] promote `g41`: iterator-model, record-at-a-time execution. "Plan execution proceeds one record at a time with each operator blocking until it receives the necessary input..." — **left for operator:** null implementation detail, or with parallel operators (missed-16)?

### Overlap resolutions

* `g28` was in pz-m06 + independence dedupe -> **estimate-composition idea**: the two groups fold into one idea, so the overlap disappears. — **agent ruling:** accept; follows from your g2 block-12 line (independence carried by block 4 and pz-m06).
* `g38` was in pz-m08 + headline dedupe -> **headline result idea**: the two groups fold into one idea, per the operator's g2 edit. — **agent ruling:** accept; your g2 block 9/11 edit.
* `g48` was in pz-m08 + headline dedupe -> **headline result idea**: same fold. — **agent ruling:** accept; your g2 edit ("g48 the 3 points merge-able with pz-m08").

### Counts

| ideas | claims | labeled | null | single-claim ideas |
|---|---|---|---|---|
| 12 | 49 | 41 | 8 | 1 |

---

## attention

`eval/gold/g2/attention.idea-draft.json` (from `eval/gold/g2/attention.draft.json`)

### Ideas

#### attention-i01 (approach, high): The Transformer: the first sequence transduction model built entirely on attention, with no recurrence or convolution

* `c453`: We propose a new simple network architecture, the Transformer, based solely on attention mechanisms, dispensing with recurrence and convolutions entirely.
* `c457`: In this work we propose the Transformer, a model architecture eschewing recurrence and instead relying entirely on an attention mechanism to draw global dependencies between input and output.
* `c459`: To the best of our knowledge, however, the Transformer is the first transduction model relying entirely on self-attention to compute representations of its input and output without using sequence-aligned RNNs or convolution.
* `c499`: In this work, we presented the Transformer, the first sequence transduction model based entirely on attention, replacing the recurrent layers most commonly used in encoder-decoder architectures with multi-headed self-attention.

Why: The 4-member dedupe, one idea by operator input (D65).

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your `D65` input and spot-check ("keep as drafted").

#### attention-i02 (approach, medium): Encoder and decoder are stacks of layers combining multi-head self-attention and a position-wise feed-forward network, with residuals and layer norm; the decoder adds attention over the encoder and masks future positions

* `c461`: Each layer has two sub-layers. The first is a multi-head self-attention mechanism, and the second is a simple, position-wise fully connected feed-forward network.
* `c462`: We employ a residual connection [11] around each of the two sub-layers, followed by layer normalization.
* `c465`: In addition to the two sub-layers in each encoder layer, the decoder inserts a third sub-layer, which performs multi-head attention over the output of the encoder stack.
* `c466`: We also modify the self-attention sub-layer in the decoder stack to prevent positions from attending to subsequent positions.
* `c472`: In addition to attention sub-layers, each of the layers in our encoder and decoder contains a fully connected feed-forward network, which is applied to each position separately and identically.
* `c473`: This consists of two linear transformations with a ReLU activation in between.

Why: at-m01 (minus rejected c460), at-m02 and at-m05 folded: one architecture idea for a digest reader. Split back into encoder / decoder / feed-forward if you want the component level.

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** one architecture idea from three ticked groups (m01, m02, m05), or keep them at the component level?

#### attention-i03 (approach, high): Scaled dot-product attention: a softmax over query-key dot products divided by the square root of dk, so large dk does not saturate the softmax

* `missed-01`: We compute the dot products of the query with all keys, divide each by √ dk, and apply a softmax function to obtain the weights on the values.
* `missed-02`: We suspect that for large values of dk, the dot products grow large in magnitude, pushing the softmax function into regions where it has extremely small gradients.

Why: at-m03 as labeled.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** at-m03 ticked in your spot-check, converted one-to-one.

#### attention-i04 (approach, medium): Multi-head attention: 8 parallel heads attend to different representation subspaces; one head is 0.9 BLEU worse, too many also hurts, and heads learn distinct syntactic and semantic roles

* `c467`: In this work we employ h = 8 parallel attention layers, or heads.
* `c493`: While single-head attention is 0.9 BLEU worse than the best setting, quality also drops off with too many heads.
* `missed-03`: Multi-head attention allows the model to jointly attend to information from different representation subspaces at different positions.
* `missed-07`: Not only do individual attention heads clearly learn to perform different tasks, many appear to exhibit behavior related to the syntactic and semantic structure of the sentences.

Why: at-m04 as labeled, plus missed-07 (heads learn different tasks; unlabeled in the draft) low-confidence: null or a single-claim idea are the alternatives.

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** at-m04 itself is as ticked; missed-07 (from the §4 "interpretable models" aside) here, null, or its own idea?

#### attention-i05 (approach, medium): Sinusoidal positional encodings, chosen for relative-position attention and extrapolation to longer sequences; learned embeddings do about as well

* `c475`: We chose the sinusoidal version because it may allow the model to extrapolate to sequence lengths longer than the ones encountered during training.
* `missed-04`: We chose this function because we hypothesized it would allow the model to easily learn to attend by relative positions.
* `c496`: In row (E) we replace our sinusoidal positional encoding with learned positional embeddings [9], and observe nearly identical results to the base model.
* `missed-05`: We also experimented with using learned positional embeddings [9] instead, and found that the two versions produced nearly identical results.

Why: at-m06 (minus rejected c474) folded with at-m07; the draft review already noted at-m07 could join at-m06.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** both ticked groups are the positional-encoding choice; c496 and missed-05 restate one experiment (learned embeddings ~ sinusoidal) that bears on that choice. c474 already rejected by you.

#### attention-i06 (result, medium): Self-attention needs only a constant number of sequential operations (vs O(n) for recurrence), so the Transformer parallelizes better and trains far faster

* `c454`: Experiments on two machine translation tasks show these models to be superior in quality while being more parallelizable and requiring significantly less time to train.
* `c456`: The Transformer allows for significantly more parallelization and can reach a new state of the art in translation quality after being trained for as little as twelve hours on eight P100 GPUs.
* `c500`: For translation tasks, the Transformer can be trained significantly faster than architectures based on recurrent or convolutional layers.
* `c458`: In the Transformer this is reduced to a constant number of operations, albeit at the cost of reduced effective resolution due to averaging attention-weighted positions, an effect we counteract with Multi-Head Attention as described in section 3.2.
* `c476`: a self-attention layer connects all positions with a constant number of sequentially executed operations, whereas a recurrent layer requires O(n) sequential operations.
* `missed-06`: In terms of computational complexity, self-attention layers are faster than recurrent layers when the sequence length n is smaller than the representation dimensionality d, which is most often the case with sentence representations used by state-of-the-art models in machine translations.

Why: The parallelization dedupe {c454, c456, c500} plus the complexity argument that explains it (c476, missed-06, c458). Those three were at-m09, which you dropped as a group; they are placed here with the result they explain rather than recreated as their own idea. Low for c458 (its tail is the multi-head resolution point, i04 is its alternative); null for all three is the other alternative.

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** the dedupe {c454, c456, c500} is yours; do c476/missed-06 join it, and c458 (text: path length between distant positions, §2) here, i04, or null?

#### attention-i07 (result, high): WMT14 English-German: new state of the art at 28.4 BLEU, more than 2 BLEU over all prior models including ensembles

* `c451`: Our model achieves 28.4 BLEU on the WMT 2014 English-to-German translation task, improving over the existing best results, including ensembles, by over 2 BLEU.
* `c490`: On the WMT 2014 English-to-German translation task, the big transformer model (Transformer (big) in Table 2) outperforms the best previously reported models (including ensembles) by more than 2.0 BLEU, establishing a new state-of-the-art BLEU score of 28.4.
* `c502`: In the former task our best model outperforms even all previously reported ensembles.
* `missed-09`: Even our base model surpasses all previously published models and ensembles, at a fraction of the training cost of any of the competitive models.

Why: EN-DE dedupe as labeled, plus missed-09 (even the base model beats all prior models; at-m16, dropped) low-confidence.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your dedupe; missed-09 is in the §6.1 EN-DE paragraph right after c490 and states the same SOTA-over-ensembles result for the base model, so it is this idea. Dropping at-m16 removed a group whose other member (c490) was already here.

#### attention-i08 (result, high): WMT14 English-French: new single-model state of the art (41.8 BLEU in the abstract, 41.0 in the results) at a fraction of prior training cost

* `c452`: On the WMT 2014 English-to-French translation task, our model establishes a new single-model state-of-the-art BLEU score of 41.8 after training for 3.5 days on eight GPUs, a small fraction of the training costs of the best models from the literature.
* `c492`: On the WMT 2014 English-to-French translation task, our big model achieves a BLEU score of 41.0, outperforming all of the previously published single models, at less than 1/4 the training cost of the previous state-of-the-art model.

Why: at-m13 as labeled; the two numbers disagree in the source.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** at-m13 ticked; your spot-check notes "Correct as drafted" on the 41.8 vs 41.0 pair.

#### attention-i09 (result, high): The Transformer generalizes to English constituency parsing, beating nearly all prior models without task-specific tuning

* `c455`: We show that the Transformer generalizes well to other tasks by applying it successfully to English constituency parsing both with large and limited training data.
* `c497`: Our results in Table 4 show that despite the lack of task-specific tuning our model performs surprisingly well, yielding better results than all previously reported models with the exception of the Recurrent Neural Network Grammar.
* `c498`: In contrast to RNN sequence-to-sequence models [37], the Transformer outperforms the Berkeley-Parser [29] even when training only on the WSJ training set of 40K sentences.

Why: Parsing dedupe as labeled.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** your ticked parsing dedupe, converted one-to-one.

#### attention-i10 (result, medium): Model variations: bigger models and dropout help, smaller attention keys hurt, and label smoothing hurts perplexity but raises BLEU

* `c489`: During training, we employed label smoothing of value ϵls = 0.1.
* `c494`: This suggests that determining compatibility is not easy and that a more sophisticated compatibility function than dot product may be beneficial.
* `c495`: We further observe in rows (C) and (D) that, as expected, bigger models are better, and dropout is very helpful in avoiding over-fitting.
* `missed-08`: This hurts perplexity, as the model learns to be more unsure, but improves accuracy and BLEU score.
* `missed-10`: In Table 3 rows (B), we observe that reducing the attention key size dk hurts model quality.

Why: at-m12 (label smoothing) and at-m14 (key size) folded with c495 (bigger/dropout, unlabeled): the Table 3 ablation idea. The head-count (c493) and positional (c496) ablations stay with the component they test (i04, i05). Split into three if you want each ablation as its own idea.

- [x] accept  - [ ] reject  - [ ] edit: — **left for operator:** one 'model variations' idea (m12 + m14 + unlabeled c495), or three? Note label smoothing (c489/missed-08) is stated in §5.4, not only in Table 3.

#### attention-i11 (limitation, medium): Future work: restricted local attention for very long inputs, and modalities beyond text

* `c477`: To improve computational performance for tasks involving very long sequences, self-attention could be restricted to considering only a neighborhood of size r in the input sequence centered around the respective output position.
* `c478`: This would increase the maximum path length to O(n/r).
* `missed-11`: We plan to extend the Transformer to problems involving input and output modalities other than text and to investigate local, restricted attention mechanisms to efficiently handle large inputs and outputs such as images, audio and video.

Why: at-m08 as labeled.

- [x] accept  - [ ] reject  - [ ] edit: — **agent ruling:** at-m08 ticked in your spot-check, converted one-to-one.

### `idea: null` (promote any by ticking)

**setup**

- [ ] promote `c482`: WMT14 EN-DE, 4.5M sentence pairs (at-m11, D65). "We trained on the standard WMT 2014 English-German dataset consisting of about 4.5 million sentence pairs." — **agent ruling:** keep null; your spot-check at-m11 -> null (`D65`) and the dataset-size guidance.
- [ ] promote `c483`: WMT14 EN-FR, 36M sentences, 32k word-piece vocabulary (at-m11, D65). "For English-French, we used the significantly larger WMT 2014 English-French dataset consisting of 36M sentenc..." — **agent ruling:** keep null; same as c482 (at-m11, `D65`).

**background**

- [ ] promote `c481`: convolutions cost k times more than recurrent layers (at-m10 dropped, c480 rejected). "Convolutional layers are generally more expensive than recurrent layers, by a factor of k." — **agent ruling:** keep null; a background fact about convolutions, not this paper's contribution (`D65` names background as null); you rejected its only group (at-m10).

**minor**

- [ ] promote `c501`: conclusion's 'new state of the art on both' spans the EN-DE and EN-FR ideas; one claim takes one idea (at-m15 dropped). "On both WMT 2014 English-to-German and WMT 2014 English-to-French translation tasks, we achieve a new state of..." — **left for operator:** null (spans i07 and i08), or placed in one of them? A digest finding citing only c501 scores `no_idea` while it is null.

### Rejected into `excluded` (operator's spot-check ticks, applied)

* `c460`: operator spot-check 2026-09-22: configuration (N = 6), same class as rejected c463
* `c487`: operator spot-check 2026-09-22: training time, same class as rejected c485/c486; 3.5 days survives in c452
* `c474`: operator spot-check 2026-09-22 (section 3 tick)
* `c480`: operator spot-check 2026-09-22 (section 3 tick); at-m10 dropped

### Overlap resolutions

* `c502` was in EN-DE dedupe + at-m15 (dropped) -> **EN-DE idea**: at-m15 dropped by the operator; 'the former task' is EN-DE. — **agent ruling:** accept; your EN-DE dedupe, and the text's "the former task" is EN-DE.
* `c490` was in EN-DE dedupe + at-m16 (dropped) -> **EN-DE idea**: at-m16 dropped by the operator. — **agent ruling:** accept; your EN-DE dedupe membership.
* `c493` was in at-m04, and an ablation result -> **multi-head idea**: kept with the component it measures, not the ablation idea. — **agent ruling:** accept; your ticked at-m04 holds it, and your spot-check keeps c467 because c493 measures it.
* `c496` was in at-m07, and an ablation result -> **positional-encoding idea**: kept with the component it measures, not the ablation idea. — **agent ruling:** accept; your ticked at-m07 holds it (see i05 ruling).
* `c458` was in at-m09 (dropped); content also matches missed-03 (multi-head) -> **parallelization idea**: its main clause is 'reduced to a constant number of operations'; low confidence. — **left for operator:** tied to the at-m09 flag (list item 3); in context "this" is the operations needed to relate distant positions (path length), not sequential operations.

### Counts

| ideas | claims | labeled | null | single-claim ideas |
|---|---|---|---|---|
| 11 | 47 | 43 | 4 | 0 |
