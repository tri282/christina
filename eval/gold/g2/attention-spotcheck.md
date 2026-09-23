# Attention `g2` gold: operator spot-check (option a, `D25`)

Drafted by an agent (blind to findings), reviewed by the main session. Full draft:
`eval/gold/g2/attention.draft.json`; agent's sheet: `attention-review.md`. ~15 min. Tick, then tell me.

**Already verified by script (you don't need to):** arXiv 1706.03762v7 in both files; 51 claims,
102 anchors (pdf + html) all exact `doc_text[start:end] == quote`; sha256 of both sources match;
every claim text verbatim in the PDF text; all 52 extractor candidates accounted for (40 kept, 12 excluded).

## 1. My review: recommended edits (pre-ticked = I recommend)

Consistency rule the draft half-applied: **a configuration number is not a gold claim unless a result
in the paper measures it.** The draft rejects `d_model = 512` (c463) and batch/hardware/timing
(c484-c486) but keeps the same kind of detail elsewhere.

- [x] **reject c460**: `Encoder: The encoder is composed of a stack of N = 6 identical layers.` (N = 6: same class as the rejected d_model; removes it from at-m01)
- [x] **reject c487**: `The big models were trained for 300,000 steps (3.5 days).` (training time: same class as rejected c485/c486; its 3.5 days survives in c452; c491's collapse target moves to c452)
- [x] **keep c467**: `In this work we employ h = 8 parallel attention layers, or heads.` (h = 8 is config, but c493's head-count ablation measures it; stays with at-m04)
- [x] **keep c489**: `During training, we employed label smoothing of value ϵls = 0.1.` (label smoothing 0.1 is config, but missed-08 measures its effect; stays with at-m12)
- [x] **reject merge at-m10**: c480 + c481: two separate facts about convolutions, not one finding (agent: low confidence). Both claims stay, unlabeled
- [x] **split dedupe 'relies entirely on attention'**: {c453, c457, c459, c499}: c459 and c499 add "the **first** transduction model", a novelty claim c453/c457 don't make. Under keep-one the novelty could be dropped (no number, so `D58` can't see it). Option: dedupe {c453, c457} is a pair, so make it a merge; keep {c459, c499} as merge. I lean **keep as drafted**: it's the paper's thesis restated 4x, and the dedupe canonical rule prefers the most specific member

**Not changing, noted for the record:**
- 14 claims anchor in HTML through HTML wording (8 LaTeX math, 6 spacing around citations/numbers). Coverage scoring uses anchors, so both formats have the **same ceiling** (what `D45` needs); only text-fidelity scoring is lower on HTML. Not marked format-specific.
- c452 (41.8) vs c492 (41.0) EN-FR BLEU: the paper contradicts itself (abstract vs §6.1). Both verbatim, paired in at-m13. Correct as drafted.

## 2. All labels (accept / reject / edit each)

- [x] **dedupe: the Transformer relies entirely on attention, dispensing with recurrence and convolution**
  - c453: We propose a new simple network architecture, the Transformer, based solely on attention mechanisms, dispensing with recurrence and convolutions entirely.
  - c457: In this work we propose the Transformer, a model architecture eschewing recurrence and instead relying entirely on an attention mechanism to draw global depende
  - c459: To the best of our knowledge, however, the Transformer is the first transduction model relying entirely on self-attention to compute representations of its inpu
  - c499: In this work, we presented the Transformer, the first sequence transduction model based entirely on attention, replacing the recurrent layers most commonly used
- [x] **dedupe: the Transformer is more parallelizable and trains in far less time than recurrent or convolutional models**
  - c454: Experiments on two machine translation tasks show these models to be superior in quality while being more parallelizable and requiring significantly less time t
  - c456: The Transformer allows for significantly more parallelization and can reach a new state of the art in translation quality after being trained for as little as t
  - c500: For translation tasks, the Transformer can be trained significantly faster than architectures based on recurrent or convolutional layers.
- [x] **dedupe: EN-DE: new state of the art at 28.4 BLEU, beating all prior models including ensembles by over 2 BLEU**
  - c451: Our model achieves 28.4 BLEU on the WMT 2014 English-to-German translation task, improving over the existing best results, including ensembles, by over 2 BLEU.
  - c490: On the WMT 2014 English-to-German translation task, the big transformer model (Transformer (big) in Table 2) outperforms the best previously reported models (in
  - c502: In the former task our best model outperforms even all previously reported ensembles.
- [x] **dedupe: the Transformer generalizes to English constituency parsing**
  - c455: We show that the Transformer generalizes well to other tasks by applying it successfully to English constituency parsing both with large and limited training da
  - c497: Our results in Table 4 show that despite the lack of task-specific tuning our model performs surprisingly well, yielding better results than all previously repo
  - c498: In contrast to RNN sequence-to-sequence models [37], the Transformer outperforms the Berkeley-Parser [29] even when training only on the WSJ training set of 40K
- [x] **at-m01**
  - c460: Encoder: The encoder is composed of a stack of N = 6 identical layers.
  - c461: Each layer has two sub-layers. The first is a multi-head self-attention mechanism, and the second is a simple, position-wise fully connected feed-forward networ
  - c462: We employ a residual connection [11] around each of the two sub-layers, followed by layer normalization.
- [x] **at-m02**
  - c465: In addition to the two sub-layers in each encoder layer, the decoder inserts a third sub-layer, which performs multi-head attention over the output of the encod
  - c466: We also modify the self-attention sub-layer in the decoder stack to prevent positions from attending to subsequent positions.
- [x] **at-m03**
  - missed-01: We compute the dot products of the query with all keys, divide each by √ dk, and apply a softmax function to obtain the weights on the values.
  - missed-02: We suspect that for large values of dk, the dot products grow large in magnitude, pushing the softmax function into regions where it has extremely small gradien
- [x] **at-m04**
  - c467: In this work we employ h = 8 parallel attention layers, or heads.
  - c493: While single-head attention is 0.9 BLEU worse than the best setting, quality also drops off with too many heads.
  - missed-03: Multi-head attention allows the model to jointly attend to information from different representation subspaces at different positions.
- [x] **at-m05**
  - c472: In addition to attention sub-layers, each of the layers in our encoder and decoder contains a fully connected feed-forward network, which is applied to each pos
  - c473: This consists of two linear transformations with a ReLU activation in between.
- [x] **at-m06**
  - c474: In this work, we use sine and cosine functions of different frequencies.
  - c475: We chose the sinusoidal version because it may allow the model to extrapolate to sequence lengths longer than the ones encountered during training.
  - missed-04: We chose this function because we hypothesized it would allow the model to easily learn to attend by relative positions.
- [x] **at-m07**
  - c496: In row (E) we replace our sinusoidal positional encoding with learned positional embeddings [9], and observe nearly identical results to the base model.
  - missed-05: We also experimented with using learned positional embeddings [9] instead, and found that the two versions produced nearly identical results.
- [x] **at-m08**
  - c477: To improve computational performance for tasks involving very long sequences, self-attention could be restricted to considering only a neighborhood of size r in
  - c478: This would increase the maximum path length to O(n/r).
  - missed-11: We plan to extend the Transformer to problems involving input and output modalities other than text and to investigate local, restricted attention mechanisms to
- [ ] **at-m09** *(agent: low confidence)*
  - c458: In the Transformer this is reduced to a constant number of operations, albeit at the cost of reduced effective resolution due to averaging attention-weighted po
  - c476: a self-attention layer connects all positions with a constant number of sequentially executed operations, whereas a recurrent layer requires O(n) sequential ope
  - missed-06: In terms of computational complexity, self-attention layers are faster than recurrent layers when the sequence length n is smaller than the representation dimen
- [x] **at-m10** *(agent: low confidence)*
  - c480: A single convolutional layer with kernel width k < n does not connect all pairs of input and output positions.
  - c481: Convolutional layers are generally more expensive than recurrent layers, by a factor of k.
- [x] **at-m11**
  - c482: We trained on the standard WMT 2014 English-German dataset consisting of about 4.5 million sentence pairs.
  - c483: For English-French, we used the significantly larger WMT 2014 English-French dataset consisting of 36M sentences and split tokens into a 32000 word-piece vocabu
- [x] **at-m12**
  - c489: During training, we employed label smoothing of value ϵls = 0.1.
  - missed-08: This hurts perplexity, as the model learns to be more unsure, but improves accuracy and BLEU score.
- [x] **at-m13**
  - c452: On the WMT 2014 English-to-French translation task, our model establishes a new single-model state-of-the-art BLEU score of 41.8 after training for 3.5 days on 
  - c492: On the WMT 2014 English-to-French translation task, our big model achieves a BLEU score of 41.0, outperforming all of the previously published single models, at
- [x] **at-m14**
  - c494: This suggests that determining compatibility is not easy and that a more sophisticated compatibility function than dot product may be beneficial.
  - missed-10: In Table 3 rows (B), we observe that reducing the attention key size dk hurts model quality.
- [ ] **at-m15**
  - c501: On both WMT 2014 English-to-German and WMT 2014 English-to-French translation tasks, we achieve a new state of the art.
  - c502: In the former task our best model outperforms even all previously reported ensembles.
- [] **at-m16** *(agent: low confidence)*
  - c490: On the WMT 2014 English-to-German translation task, the big transformer model (Transformer (big) in Table 2) outperforms the best previously reported models (in
  - missed-09: Even our base model surpasses all previously published models and ensembles, at a fraction of the training cost of any of the competitive models.

## 3. Ten random claims (seed 12): is each a real, citable finding at the right extent?

- [x] ok  [ ] reject  [ ] edit: **c451** (result, candidate): Our model achieves 28.4 BLEU on the WMT 2014 English-to-German translation task, improving over the existing best results, including ensembles, by over 2 BLEU.
- [ ] ok  [x] reject  [ ] edit: **c460** (assertion, candidate): Encoder: The encoder is composed of a stack of N = 6 identical layers.
- [ ] ok  [x] reject  [ ] edit: **c474** (assertion, candidate): In this work, we use sine and cosine functions of different frequencies.
- [ ] ok  [x] reject  [ ] edit: **c480** (assertion, candidate): A single convolutional layer with kernel width k < n does not connect all pairs of input and output positions.
- [x] ok  [ ] reject  [ ] edit: **c481** (assertion, candidate): Convolutional layers are generally more expensive than recurrent layers, by a factor of k.
- [x] ok  [ ] reject  [ ] edit: **c482** (assertion, candidate): We trained on the standard WMT 2014 English-German dataset consisting of about 4.5 million sentence pairs.
- [x] ok  [ ] reject  [ ] edit: **c493** (result, candidate): While single-head attention is 0.9 BLEU worse than the best setting, quality also drops off with too many heads.
- [x] ok  [ ] reject  [ ] edit: **c496** (result, candidate): In row (E) we replace our sinusoidal positional encoding with learned positional embeddings [9], and observe nearly identical results to the base model.
- [x] ok  [ ] reject  [ ] edit: **missed-03** (assertion, missed): Multi-head attention allows the model to jointly attend to information from different representation subspaces at different positions.
- [x] ok  [ ] reject  [ ] edit: **missed-09** (result, missed): Even our base model surpasses all previously published models and ensembles, at a fraction of the training cost of any of the competitive models.

## 4. Sign-off

- [x] I adjudicated sections 1-3; freeze as `eval/gold/g2/attention.json` with me as author of record.
