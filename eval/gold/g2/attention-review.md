# Gold claim set, attention, `g2`: review sheet (DRAFT)

**Status: draft for operator adjudication** (`D25`, `D54`). The agent drafted every verdict and label
below; the operator is author of record. Proposed file: `eval/gold/g2/attention.draft.json`
(`status: "draft — awaiting review"`). Nothing is frozen. Candidates are the 52 extractor claims of
hub paper 12 (claim ids 451-502). Blind to consolidation output: no `finding` / `finding_claim` row,
no `run.output_json`, no phase-1b findings, no `b4-*.json`, no `src/prompts/` were read.

**Ids.** `attention-c<id>` is hub claim `<id>` (origin `candidate`); `attention-missed-NN` is a claim
the extractor did not propose (origin `missed`), text copied from the PDF `doc_text` and located by
`src.ingest.anchor.locate` in both formats.

**Conventions carried from palimpzest `g2`.** Dedupe = one idea restated in 3 or more claims; a
same-idea pair goes into a merge group. A claim may sit in one dedupe and one merge group. Every
claim carries `merge_group`, `null` when ungrouped. Text is the sentence with its final period; the
anchor's `quote` is the `doc_text` slice `locate` returns (edge punctuation trimmed).

---

## (a) Version identity

| source | evidence | version |
|---|---|---|
| `data/probe/attention.pdf` (hub paper 12) | page 1 text stamp `arXiv:1706.03762v7 [cs.CL] 2 Aug 2023` (pypdfium2, page 0) | v7 |
| `data/probe/attention.html` | 12 asset paths `1706.03762v7/...svg`; LaTeXML 0.7.6 generator comment | v7 |

**Same version (v7). Proceeded.** `[read from source]`, 2026-09-22.

| format | sha256 (file bytes, as ingest computes it) | extractor_version | doc_text chars |
|---|---|---|---|
| pdf | `bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697` | `pypdfium2 5.13.0+wl7fa78ab036bc+pr5` (stored, `doc_text` row of paper 12) | 30,130 |
| html | `fe1288e9c6f8322156429ab44bf5ced203155f8ecc7ea9fe6cfd125872c72a3b` | `beautifulsoup4 4.15.0+wl7fa78ab036bc+pr5` (`parse_html` run 2026-09-22, not ingested) | 29,486 |

The HTML `doc_text` was built with `src.ingest.parse.parse_html`, exactly as ingest would; it is not
in the hub. Its sha256 is the file's, which is what an HTML ingest would store as `paper.sha256`.

**Source discrepancy, not an extraction error.** The abstract says EN-FR **41.8** BLEU (c452, and
Table 2's row), section 6.1 says **41.0** (c492). Both are verbatim in both formats. Kept as two
claims in merge group `at-m13`; the operator may want a `note`.

---

## (b) Accepted claims (51)

`rendered` = the HTML anchor quotes the same sentence as the HTML path renders it (LaTeX math,
`[ n ]` citations, `28.4 .` spacing), so its `quote` differs from `text`. See (e).

| gold_id | origin | adjudication | kind | text | pdf | html |
|---|---|---|---|---|---|---|
| `c451` | candidate | accept | result | Our model achieves 28.4 BLEU on the WMT 2014 English-to-German translation task, improving over the existing best results, including ensembles, by over 2 BLEU. | y | y |
| `c452` | candidate | accept | result | On the WMT 2014 English-to-French translation task, our model establishes a new single-model state-of-the-art BLEU score of 41.8 after training for 3.5 days on eight GPUs, a small fraction of the training costs of the best models from the literature. | y | y |
| `c453` | candidate | accept | assertion | We propose a new simple network architecture, the Transformer, based solely on attention mechanisms, dispensing with recurrence and convolutions entirely. | y | y |
| `c454` | candidate | accept | result | Experiments on two machine translation tasks show these models to be superior in quality while being more parallelizable and requiring significantly less time to train. | y | y |
| `c455` | candidate | accept | result | We show that the Transformer generalizes well to other tasks by applying it successfully to English constituency parsing both with large and limited training data. | y | y |
| `c456` | candidate | accept | result | The Transformer allows for significantly more parallelization and can reach a new state of the art in translation quality after being trained for as little as twelve hours on eight P100 GPUs. | y | y |
| `c457` | candidate | accept | assertion | In this work we propose the Transformer, a model architecture eschewing recurrence and instead relying entirely on an attention mechanism to draw global dependencies between input and output. | y | y |
| `c458` | candidate | accept | assertion | In the Transformer this is reduced to a constant number of operations, albeit at the cost of reduced effective resolution due to averaging attention-weighted positions, an effect we counteract with Multi-Head Attention as described in section 3.2. | y | y |
| `c459` | candidate | accept | assertion | To the best of our knowledge, however, the Transformer is the first transduction model relying entirely on self-attention to compute representations of its input and output without using sequence-aligned RNNs or convolution. | y | y |
| `c460` | candidate | accept | assertion | Encoder: The encoder is composed of a stack of N = 6 identical layers. | y | y (rendered) |
| `c461` | candidate | accept | assertion | Each layer has two sub-layers. The first is a multi-head self-attention mechanism, and the second is a simple, position-wise fully connected feed-forward network. | y | y |
| `c462` | candidate | edit | assertion | We employ a residual connection [11] around each of the two sub-layers, followed by layer normalization. | y | y (rendered) |
| `c465` | candidate | accept | assertion | In addition to the two sub-layers in each encoder layer, the decoder inserts a third sub-layer, which performs multi-head attention over the output of the encoder stack. | y | y |
| `c466` | candidate | accept | assertion | We also modify the self-attention sub-layer in the decoder stack to prevent positions from attending to subsequent positions. | y | y |
| `c467` | candidate | accept | assertion | In this work we employ h = 8 parallel attention layers, or heads. | y | y (rendered) |
| `c472` | candidate | accept | assertion | In addition to attention sub-layers, each of the layers in our encoder and decoder contains a fully connected feed-forward network, which is applied to each position separately and identically. | y | y |
| `c473` | candidate | accept | assertion | This consists of two linear transformations with a ReLU activation in between. | y | y |
| `c474` | candidate | edit | assertion | In this work, we use sine and cosine functions of different frequencies. | y | y |
| `c475` | candidate | accept | assertion | We chose the sinusoidal version because it may allow the model to extrapolate to sequence lengths longer than the ones encountered during training. | y | y |
| `c476` | candidate | accept | assertion | a self-attention layer connects all positions with a constant number of sequentially executed operations, whereas a recurrent layer requires O(n) sequential operations. | y | y |
| `c477` | candidate | edit | assertion | To improve computational performance for tasks involving very long sequences, self-attention could be restricted to considering only a neighborhood of size r in the input sequence centered around the respective output position. | y | y |
| `c478` | candidate | accept | assertion | This would increase the maximum path length to O(n/r). | y | y |
| `c480` | candidate | accept | assertion | A single convolutional layer with kernel width k < n does not connect all pairs of input and output positions. | y | y (rendered) |
| `c481` | candidate | accept | assertion | Convolutional layers are generally more expensive than recurrent layers, by a factor of k. | y | y |
| `c482` | candidate | accept | assertion | We trained on the standard WMT 2014 English-German dataset consisting of about 4.5 million sentence pairs. | y | y |
| `c483` | candidate | edit | assertion | For English-French, we used the significantly larger WMT 2014 English-French dataset consisting of 36M sentences and split tokens into a 32000 word-piece vocabulary. | y | y |
| `c487` | candidate | accept | assertion | The big models were trained for 300,000 steps (3.5 days). | y | y |
| `c489` | candidate | edit | assertion | During training, we employed label smoothing of value ϵls = 0.1. | y | y (rendered) |
| `c490` | candidate | accept | result | On the WMT 2014 English-to-German translation task, the big transformer model (Transformer (big) in Table 2) outperforms the best previously reported models (including ensembles) by more than 2.0 BLEU, establishing a new state-of-the-art BLEU score of 28.4. | y | y (rendered) |
| `c492` | candidate | accept | result | On the WMT 2014 English-to-French translation task, our big model achieves a BLEU score of 41.0, outperforming all of the previously published single models, at less than 1/4 the training cost of the previous state-of-the-art model. | y | y (rendered) |
| `c493` | candidate | accept | result | While single-head attention is 0.9 BLEU worse than the best setting, quality also drops off with too many heads. | y | y |
| `c494` | candidate | accept | assertion | This suggests that determining compatibility is not easy and that a more sophisticated compatibility function than dot product may be beneficial. | y | y |
| `c495` | candidate | accept | result | We further observe in rows (C) and (D) that, as expected, bigger models are better, and dropout is very helpful in avoiding over-fitting. | y | y |
| `c496` | candidate | accept | result | In row (E) we replace our sinusoidal positional encoding with learned positional embeddings [9], and observe nearly identical results to the base model. | y | y (rendered) |
| `c497` | candidate | edit | result | Our results in Table 4 show that despite the lack of task-specific tuning our model performs surprisingly well, yielding better results than all previously reported models with the exception of the Recurrent Neural Network Grammar. | y | y |
| `c498` | candidate | accept | result | In contrast to RNN sequence-to-sequence models [37], the Transformer outperforms the Berkeley-Parser [29] even when training only on the WSJ training set of 40K sentences. | y | y (rendered) |
| `c499` | candidate | accept | assertion | In this work, we presented the Transformer, the first sequence transduction model based entirely on attention, replacing the recurrent layers most commonly used in encoder-decoder architectures with multi-headed self-attention. | y | y |
| `c500` | candidate | accept | result | For translation tasks, the Transformer can be trained significantly faster than architectures based on recurrent or convolutional layers. | y | y |
| `c501` | candidate | accept | result | On both WMT 2014 English-to-German and WMT 2014 English-to-French translation tasks, we achieve a new state of the art. | y | y |
| `c502` | candidate | accept | result | In the former task our best model outperforms even all previously reported ensembles. | y | y |
| `missed-01` | missed | accept | assertion | We compute the dot products of the query with all keys, divide each by √ dk, and apply a softmax function to obtain the weights on the values. | y | y (rendered) |
| `missed-02` | missed | accept | assertion | We suspect that for large values of dk, the dot products grow large in magnitude, pushing the softmax function into regions where it has extremely small gradients. | y | y (rendered) |
| `missed-03` | missed | accept | assertion | Multi-head attention allows the model to jointly attend to information from different representation subspaces at different positions. | y | y |
| `missed-04` | missed | accept | assertion | We chose this function because we hypothesized it would allow the model to easily learn to attend by relative positions. | y | y |
| `missed-05` | missed | accept | result | We also experimented with using learned positional embeddings [9] instead, and found that the two versions produced nearly identical results. | y | y (rendered) |
| `missed-06` | missed | accept | assertion | In terms of computational complexity, self-attention layers are faster than recurrent layers when the sequence length n is smaller than the representation dimensionality d, which is most often the case with sentence representations used by state-of-the-art models in machine translations. | y | y (rendered) |
| `missed-07` | missed | accept | result | Not only do individual attention heads clearly learn to perform different tasks, many appear to exhibit behavior related to the syntactic and semantic structure of the sentences. | y | y |
| `missed-08` | missed | accept | result | This hurts perplexity, as the model learns to be more unsure, but improves accuracy and BLEU score. | y | y |
| `missed-09` | missed | accept | result | Even our base model surpasses all previously published models and ensembles, at a fraction of the training cost of any of the competitive models. | y | y |
| `missed-10` | missed | accept | result | In Table 3 rows (B), we observe that reducing the attention key size dk hurts model quality. | y | y (rendered) |
| `missed-11` | missed | accept | limitation | We plan to extend the Transformer to problems involving input and output modalities other than text and to investigate local, restricted attention mechanisms to efficiently handle large inputs and outputs such as images, audio and video. | y | y |

**Edits (6), extent only.** c462 and c483 and c489 drop a trailing citation; c474 drops the PDF's
mangled formula (`P E(pos,2i) = sin(pos/100002i/dmodel)`), keeping the sentence's claim; c477
extends back to the sentence start ("To improve computational performance for tasks involving very
long sequences, ..."); c497 was truncated at "yielding better results" and is extended to the end of
its sentence.

**Kind retagged from the hub's label (6):** c454, c455, c495, c496, c497, c500 `assertion -> result`
(each reports an experimental outcome). Other kinds as extracted.

---

## (c) Excluded candidates (12)

| gold_id | verdict | collapsed_into | reason |
|---|---|---|---|
| `c463` | reject | | configuration detail (d_model = 512); hyperparameter, not a finding |
| `c464` | collapse | `c460` | restates the N = 6 stack depth for the decoder; the decoder's own content is c465 |
| `c468` | reject | | implementation of c466's masking (setting to -inf); detail below finding level |
| `c469` | reject | | weight tying; implementation detail, attributed to prior work [30] |
| `c470` | reject | | definitional scope of encoder self-attention; not a finding |
| `c471` | collapse | `c466` | decoder self-attention up to the current position restates c466's masking |
| `c479` | reject | | "We plan to investigate this approach further in future work." No referent; content carried by c477 and missed-11 |
| `c484` | reject | | batch-size hyperparameter |
| `c485` | reject | | hardware; restated with its result in c456 (eight P100 GPUs) |
| `c486` | reject | | per-step timing (0.4 s), hyperparameter-level |
| `c488` | reject | | Table 2 caption; restates c451/c452 (palimpzest worksheet rejects captions) |
| `c491` | collapse | `c487` | "Training took 3.5 days on 8 P100 GPUs." restates c487 |

**Missed, considered and not added:** intro background on RNN sequentiality (background); "The
shorter these paths ... the easier it is to learn long-range dependencies" (premise cited to [12]);
additive vs dot-product attention speed and the [3] observation (comparison of prior mechanisms);
multi-head cost "similar to that of single-head attention"; `d_ff = 2048`, Adam betas, warmup 4000,
`P_drop = 0.1`, checkpoint averaging, beam 4 / alpha 0.6 (hyperparameters); base model "100,000
steps or 12 hours" (restates c456); "As side benefit, self-attention could yield more interpretable
models" (hedge, missed-07 carries the finding); parsing setup (4 layers, 40K / 17M sentences);
"Making generation less sequential is another research goals of ours". Any of these is a one-line
add if you disagree.

**Granularity flag.** 51 claims is above the brief's 25-45 and next to palimpzest's 49. Cheapest
trims if you want fewer, all architecture/setup facts: c460, c461, c462 (at-m01), c482, c483
(at-m11), c487, c467. Dropping all seven gives 44.

---

## (d) Proposed idea-cluster labels

### High confidence

#### 1. dedupe: the Transformer relies entirely on attention, dispensing with recurrence and convolution

* `c453`: We propose a new simple network architecture, the Transformer, based solely on attention mechanisms, dispensing with recurrence and convolutions entirely.
* `c457`: In this work we propose the Transformer, a model architecture eschewing recurrence and instead relying entirely on an attention mechanism to draw global dependencies between input and output.
* `c459`: To the best of our knowledge, however, the Transformer is the first transduction model relying entirely on self-attention to compute representations of its input and output without using sequence-aligned RNNs or convolution.
* `c499`: In this work, we presented the Transformer, the first sequence transduction model based entirely on attention, replacing the recurrent layers most commonly used in encoder-decoder architectures with multi-headed self-attention.

Rationale: abstract, introduction, background and conclusion restate the headline. c459 and c499
add "first"; no numbers in any member, so `D58` does not route it.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 2. dedupe: EN-DE new state of the art at 28.4 BLEU, beating all prior models including ensembles by over 2 BLEU

* `c451`: Our model achieves 28.4 BLEU on the WMT 2014 English-to-German translation task, improving over the existing best results, including ensembles, by over 2 BLEU.
* `c490`: On the WMT 2014 English-to-German translation task, the big transformer model (Transformer (big) in Table 2) outperforms the best previously reported models (including ensembles) by more than 2.0 BLEU, establishing a new state-of-the-art BLEU score of 28.4.
* `c502`: In the former task our best model outperforms even all previously reported ensembles.

Rationale: abstract, results, conclusion. **N1-type (`D58`/`D59`):** number sets differ (`{28.4, 2}`,
`{2.0, 28.4}`, `{}`), so the system may route this to merge; `D59` scores a merge covering >= 2
members as recovery.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 3. dedupe: the Transformer generalizes to English constituency parsing

* `c455`: We show that the Transformer generalizes well to other tasks by applying it successfully to English constituency parsing both with large and limited training data.
* `c497`: Our results in Table 4 show that despite the lack of task-specific tuning our model performs surprisingly well, yielding better results than all previously reported models with the exception of the Recurrent Neural Network Grammar.
* `c498`: In contrast to RNN sequence-to-sequence models [37], the Transformer outperforms the Berkeley-Parser [29] even when training only on the WSJ training set of 40K sentences.

Rationale: abstract claim, then its two supporting results. c498 alone carries a number (40K).
Could instead be a merge of c497+c498 with c455 standalone; kept as dedupe because the abstract
sentence is the same idea stated generally, as palimpzest's {g38, g45, g48}.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 4. at-m01 (merge): the encoder layer

* `c460`: Encoder: The encoder is composed of a stack of N = 6 identical layers.
* `c461`: Each layer has two sub-layers. The first is a multi-head self-attention mechanism, and the second is a simple, position-wise fully connected feed-forward network.
* `c462`: We employ a residual connection [11] around each of the two sub-layers, followed by layer normalization.

Rationale: three adjacent sentences, one component. c461 has no referent without c460.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 5. at-m02 (merge): the decoder adds cross-attention and masks future positions

* `c465`: In addition to the two sub-layers in each encoder layer, the decoder inserts a third sub-layer, which performs multi-head attention over the output of the encoder stack.
* `c466`: We also modify the self-attention sub-layer in the decoder stack to prevent positions from attending to subsequent positions.

Rationale: adjacent, the two ways the decoder differs from the encoder.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 6. at-m03 (merge): scaled dot-product attention and why it scales

* `missed-01`: We compute the dot products of the query with all keys, divide each by √ dk, and apply a softmax function to obtain the weights on the values.
* `missed-02`: We suspect that for large values of dk, the dot products grow large in magnitude, pushing the softmax function into regions where it has extremely small gradients.

Rationale: definition and its justification (3.2.1). Both math-bearing.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 7. at-m05 (merge): the position-wise feed-forward network

* `c472`: In addition to attention sub-layers, each of the layers in our encoder and decoder contains a fully connected feed-forward network, which is applied to each position separately and identically.
* `c473`: This consists of two linear transformations with a ReLU activation in between.

Rationale: adjacent; c473's "This" needs c472.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 8. at-m12 (merge): label smoothing and its effect

* `c489`: During training, we employed label smoothing of value ϵls = 0.1.
* `missed-08`: This hurts perplexity, as the model learns to be more unsure, but improves accuracy and BLEU score.

Rationale: adjacent; setting and its measured consequence, missed-08 has no referent alone.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 9. at-m14 (merge): reducing key size hurts, and what that suggests

* `missed-10`: In Table 3 rows (B), we observe that reducing the attention key size dk hurts model quality.
* `c494`: This suggests that determining compatibility is not easy and that a more sophisticated compatibility function than dot product may be beneficial.

Rationale: observation then inference; the extractor took the inference without its observation.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 10. at-m15 (merge): the conclusion's result statement

* `c501`: On both WMT 2014 English-to-German and WMT 2014 English-to-French translation tasks, we achieve a new state of the art.
* `c502`: In the former task our best model outperforms even all previously reported ensembles.

Rationale: adjacent; "the former task" needs c501. c502 is also in dedupe 2.

- [ ] accept  - [ ] reject  - [ ] edit:

### Medium confidence

#### 11. dedupe: the Transformer is more parallelizable and trains in far less time than recurrent or convolutional models

* `c454`: Experiments on two machine translation tasks show these models to be superior in quality while being more parallelizable and requiring significantly less time to train.
* `c456`: The Transformer allows for significantly more parallelization and can reach a new state of the art in translation quality after being trained for as little as twelve hours on eight P100 GPUs.
* `c500`: For translation tasks, the Transformer can be trained significantly faster than architectures based on recurrent or convolutional layers.

Rationale: abstract, introduction, conclusion. c454 and c456 also carry "quality/state of the art",
so they straddle dedupe 2's idea; the shared core is training speed. c456 carries "twelve hours,
eight" (words, not digits).

- [ ] accept  - [ ] reject  - [ ] edit:

#### 12. at-m04 (merge): multi-head attention, its configuration, and the head-count ablation

* `missed-03`: Multi-head attention allows the model to jointly attend to information from different representation subspaces at different positions.
* `c467`: In this work we employ h = 8 parallel attention layers, or heads.
* `c493`: While single-head attention is 0.9 BLEU worse than the best setting, quality also drops off with too many heads.

Rationale: mechanism (3.2.2), setting, and the empirical check (6.2). Spans sections, as ttc-m25.
Suggested edit if c493 should stand with the results: keep missed-03 + c467 as a pair.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 13. at-m06 (merge): sinusoidal positional encoding and the two reasons for it

* `c474`: In this work, we use sine and cosine functions of different frequencies.
* `missed-04`: We chose this function because we hypothesized it would allow the model to easily learn to attend by relative positions.
* `c475`: We chose the sinusoidal version because it may allow the model to extrapolate to sequence lengths longer than the ones encountered during training.

Rationale: one paragraph of 3.5: the choice and both justifications.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 14. at-m07 (merge): learned positional embeddings give nearly identical results

* `missed-05`: We also experimented with using learned positional embeddings [9] instead, and found that the two versions produced nearly identical results.
* `c496`: In row (E) we replace our sinusoidal positional encoding with learned positional embeddings [9], and observe nearly identical results to the base model.

Rationale: same-idea pair (3.5 and 6.2), so merge by convention. Could join at-m06 instead (missed-05
sits between missed-04 and c475); kept apart so at-m06 stays "why sinusoids".

- [ ] accept  - [ ] reject  - [ ] edit:

#### 15. at-m08 (merge): restricted (local) self-attention for long inputs, as future work

* `c477`: To improve computational performance for tasks involving very long sequences, self-attention could be restricted to considering only a neighborhood of size r in the input sequence centered around the respective output position.
* `c478`: This would increase the maximum path length to O(n/r).
* `missed-11`: We plan to extend the Transformer to problems involving input and output modalities other than text and to investigate local, restricted attention mechanisms to efficiently handle large inputs and outputs such as images, audio and video.

Rationale: proposal, its cost, and the conclusion restating it as future work (~11k chars apart).

- [ ] accept  - [ ] reject  - [ ] edit:

#### 16. at-m13 (merge): EN-FR single-model state of the art at a fraction of the cost

* `c452`: On the WMT 2014 English-to-French translation task, our model establishes a new single-model state-of-the-art BLEU score of 41.8 after training for 3.5 days on eight GPUs, a small fraction of the training costs of the best models from the literature.
* `c492`: On the WMT 2014 English-to-French translation task, our big model achieves a BLEU score of 41.0, outperforming all of the previously published single models, at less than 1/4 the training cost of the previous state-of-the-art model.

Rationale: same-idea pair, so merge. **Numbers disagree (41.8 vs 41.0), in the source.** A merge
must carry both; a finding that silently picks one is the `D58` failure.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 17. at-m11 (merge): training data

* `c482`: We trained on the standard WMT 2014 English-German dataset consisting of about 4.5 million sentence pairs.
* `c483`: For English-French, we used the significantly larger WMT 2014 English-French dataset consisting of 36M sentences and split tokens into a 32000 word-piece vocabulary.

Rationale: the two denominators of the evaluation, as palimpzest pz-m07.

- [ ] accept  - [ ] reject  - [ ] edit:

### Low confidence

#### 18. at-m09 (merge): constant path/operations vs recurrence, and when self-attention is cheaper

* `c458`: In the Transformer this is reduced to a constant number of operations, albeit at the cost of reduced effective resolution due to averaging attention-weighted positions, an effect we counteract with Multi-Head Attention as described in section 3.2.
* `c476`: a self-attention layer connects all positions with a constant number of sequentially executed operations, whereas a recurrent layer requires O(n) sequential operations.
* `missed-06`: In terms of computational complexity, self-attention layers are faster than recurrent layers when the sequence length n is smaller than the representation dimensionality d, which is most often the case with sentence representations used by state-of-the-art models in machine translations.

Rationale: "constant number of operations" appears in section 2 (c458, against ConvS2S/ByteNet) and
section 4 (c476, against recurrence); missed-06 is its complexity counterpart. Low because c458's
comparison is to convolutional models and its tail (resolution cost, multi-head) is a separate idea.
Suggested edit: keep c476 + missed-06 as a pair, c458 ungrouped.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 19. at-m10 (merge): the convolutional-layer comparison

* `c480`: A single convolutional layer with kernel width k < n does not connect all pairs of input and output positions.
* `c481`: Convolutional layers are generally more expensive than recurrent layers, by a factor of k.

Rationale: same paragraph, path length and cost of the convolutional alternative. Low: two separate
facts about a baseline.

- [ ] accept  - [ ] reject  - [ ] edit:

#### 20. at-m16 (merge): the EN-DE result extends to the base model

* `c490`: (text in dedupe 2)
* `missed-09`: Even our base model surpasses all previously published models and ensembles, at a fraction of the training cost of any of the competitive models.

Rationale: same paragraph; big model's number, then "even our base model". Low: missed-09 is a
separate result, citable alone.

- [ ] accept  - [ ] reject  - [ ] edit:

### Considered and not clustered

* **c458 with missed-03.** Both say averaging costs resolution and multi-head counters it. A same-idea
  pair, but c458 is placed in at-m09 and a claim takes one merge group; if you drop c458 from at-m09,
  move it to at-m04.
* **c487 with c452.** Both carry "3.5 days"; c452's subject is the BLEU score. c491 (the third copy)
  was collapsed into c487.
* **c495.** Rows (C)/(D) ablation stands alone.
* **missed-07** (heads learn syntactic/semantic behavior) stands alone.
* **c456 with c487.** "Twelve hours" (base) vs "3.5 days" (big): different models.

## Notes

* **N1 (`D58`/`D59`).** Dedupe 2 and 3 hold members with different number sets; at-m13 holds two
  different values of one metric. Handled by `D59` for dedupes; at-m13 is the case `D58`'s guard
  exists for.
* **N2 (coverage).** 48 of 51 claims carry a label (palimpzest 29/49, ttc 39/66 in merge groups).
  High because the paper restates its results in abstract, intro and conclusion, and the extractor
  took many adjacent architecture sentences. Rejecting the three low blocks drops it to 42/51.

---

## (e) Format-specific claims, and the rendered HTML anchors

**Format-specific: 0.** Every claim has an anchor in both formats, so the **coverage** (extent)
ceiling is equal: 51/51 in each.

**The fidelity (text) ceiling is not equal.** 14 claims anchor in HTML only through the HTML
rendering of the same sentence; their gold `text` is the PDF wording, so an HTML-ingested hub claim
cannot text-match them exactly (and usually not by containment either):

| cause | claims |
|---|---|
| math as LaTeX (`N=6`, `h=8`, `k<n`, `\sqrt{d_{k}}`, `d_{k}`, `\epsilon_{ls}=0.1`, ` d ,`) | c460, c467, c480, c489, missed-01, missed-02, missed-06, missed-10 |
| citation spacing `[ 11 ]` inside the sentence | c462, c496, missed-05 |
| number/punctuation spacing `28.4 .`, `41.0 ,` | c490, c492 |
| both, plus `BerkeleyParser` vs PDF `Berkeley-Parser` | c498 |

Each of these carries a claim-level `note` in the draft JSON. The spacing rows (c462, c490, c492,
c496, c498, missed-05) are an HTML-path artifact (`get_text(" ")` spaces around inline elements),
not a math difference; they matter for `D22` because fidelity would score them as HTML misses by
construction. **Operator choice:** (1) score `D22` on coverage only for this paper; or (2) mark the
14 `format_specific` for fidelity and exclude them from both fidelity denominators (37 remain);
or (3) report them as `D45` item 3's math-bearing subset plus a spacing subset. The draft takes no
position and carries no `format_specific` field.

---

## (f) Counts

| item | n |
|---|---|
| candidates (hub paper 12 claims) | 52 |
| accepted from candidates | 40 (34 accept, 6 edit) |
| excluded candidates | 12 (9 reject, 3 collapse) |
| missed added | 11 |
| gold claims | **51** (30 assertion, 20 result, 1 limitation) |
| anchored in both formats | 51 |
| of which HTML anchor via rendered variant | 14 |
| format-specific | 0 |
| dedupe clusters | 4 (13 claims) |
| merge groups | 16 (`at-m01` to `at-m16`, 37 claims) |
| claims labeled (union) | 48 of 51 |
| by confidence | 10 high, 7 medium, 3 low (blocks 1-10, 11-17, 18-20) |

## Verification

Script: `build.py` in the session scratchpad (not in the repo). It re-reads the PDF `doc_text` from
paper 12, re-parses the HTML with `parse_html`, anchors every claim with
`normalize_with_map` + `locate` (the functions ingest and `score_recall.py` use), and asserts: every
hub candidate is either a claim or excluded; every dedupe has > 2 members that are claims; every
merge group has >= 2 members; every `collapsed_into` is a claim; and for every anchor
`doc_text[char_start:char_end] == quote` with `paper_sha256` matching its format. Run 2026-09-22:

```txt
pdf extractor pypdfium2 5.13.0+wl7fa78ab036bc+pr5 | html extractor beautifulsoup4 4.15.0+wl7fa78ab036bc+pr5 | pdf chars 30130 html chars 29486
claims 51 (candidate 40, missed 11), excluded 12
anchors checked 102, all slice == quote; html anchors via text 37, via rendered variant 14
dedupe 4, merge groups 16, labeled 48/51
```

A second pass checked that the HTML anchors, sorted by their PDF position, are strictly increasing
(51/51), so no anchor landed on a duplicate sentence elsewhere in the document.
