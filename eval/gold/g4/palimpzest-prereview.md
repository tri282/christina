# g4 pre-review, palimpzest

Reviewer: agent (fable), blind to findings (`D144`), independent of the drafter. Verdicts formed from the candidates, `g3` gold, the worksheet, the g1 verdicts draft, the g2 labels review and the D65 relabel review, then compared to `eval/gold/g4/palimpzest-verdicts.draft.json`. Machine-readable: `eval/gold/g4/palimpzest-prereview.json`.

## Counts

| status | n |
|---|---|
| agree | 37 |
| disagree | 10 |
| operator | 5 |
| **total** | **52** |

## Policy questions for the operator

1. **Collapse semantics in g4** (715, 724, 742, 762, 782; 764 by analogy). Five candidates are verbatim claims the operator ruled `collapse -> X` at g1. Collapsed claims were excluded from g1 to g3 gold (relabel review: 'none of them is a gold claim'). The drafter's R1 converts a collapse into membership of X's idea, which re-admits excluded text. Either a prior collapse binds as `reject` (my reading, claim text is identity per D36), or D65's one-idea-per-claim converts it to X's idea. One ruling covers all six.
2. **R2, restatement to idea.** The worksheet header lists 'restatement' as a reject class; the drafter declares it superseded by D65. Operator practice is mixed: g38/g45/g48 and g53 accepted, g32/g33/g52/g54 rejected. I applied the precedent per sentence (703, 704 to reject; 706, 727 to idea). Confirm or replace with a blanket rule.
3. **i09 scope.** The drafter reads i09 as 'the optimization menu' and adds model selection, input token reduction and filter reordering. I agree on membership for the definition and mechanism sentences (747, 748, 752, 754, 756, 757, 760, 761), which follows the one-menu-idea ruling in D65. The retitle is the operator's; a split into several ideas would move those eight.

## Disagree and operator items

### 703 [disagree]

* text: The system uses a cost optimization framework, which explores the search space of AI models, prompting tec...
* draft: idea (palimpzest-i03); review: reject
* why: g33 precedent: 'large space of optimizations is the core feature' was rejected as generic; 703 is the abstract's version of the same sentence, no estimation or policy content.
* operator chooses: reject by g32/g33 precedent, or admit as an abstract restatement under R2 (question 2).

### 704 [disagree]

* text: PALIMPZEST implements the query while navigating the trade-offs between runtime, financial cost, and output...
* draft: idea (palimpzest-i03); review: reject
* why: g32 precedent: a purpose sentence naming the three axes with no mechanism; g53 was accepted only because it names sample data and logical+physical planning.
* operator chooses: reject by g32/g33 precedent, or admit as an abstract restatement under R2 (question 2).

### 705 [disagree]

* text: PALIMPZEST applies its optimizations automatically, requiring no additional work from the user.
* draft: idea (palimpzest-i04); review: reject
* why: g05/g47 class: unmeasured value claim ('no additional work from the user'); g21's content is 'automatically compute an implementation', which 705 does not state.
* operator chooses: reject as drafted here, or the drafter's idea placement.

### 715 [operator]

* text: This operator, implemented using various methods, often based on foundation models, allows the programmer ...
* draft: idea (palimpzest-i05); review: reject
* why: Verbatim g08, which the operator excluded as 'collapse -> g07'. Collapsed claims were excluded from g1-g3 gold (relabel review: 'none of them is a gold claim'). Whether a prior collapse binds as reject in g4 or converts to the target's idea under D65 is the operator's call. My reading: excluded stays excluded.
* operator chooses: does a g1 collapse bind as reject, or convert to the target's idea (question 1)?

### 722 [disagree]

* text: Each relation has a corresponding Schema.
* draft: idea (palimpzest-i04); review: reject
* why: One-line data-model fact with no claim content (missed-14 'just a fact' class); the typed-schema content is already carried by g18 and g07.
* operator chooses: reject as drafted here, or the drafter's idea placement.

### 723 [disagree]

* text: The user also describes a series of operations to be applied that transform the input(s) into the output.
* draft: idea (palimpzest-i04); review: reject
* why: Generic dataflow statement true of any query system (g34/g35 genericness rulings); g18 already carries the programming model.
* operator chooses: reject as drafted here, or the drafter's idea placement.

### 724 [operator]

* text: By employing a range of different AI models and generation techniques, PALIMPZEST can automatically compute...
* draft: idea (palimpzest-i04); review: reject
* why: Verbatim g21, operator 'collapse -> g06'. Same collapse-semantics question as 715.
* operator chooses: does a g1 collapse bind as reject, or convert to the target's idea (question 1)?

### 732 [disagree]

* text: This stage includes decisions specific to AI systems, such as model choice and prompt generation.
* draft: idea (palimpzest-i09); review: reject
* why: Continuation of the step-3 narration (731); 'includes decisions such as model choice and prompt generation' states no mechanism. Model selection itself is carried by 752.
* operator chooses: reject as drafted here, or the drafter's idea placement.

### 742 [operator]

* text: Finally, the Program Optimizer selects the best physical plan based on its plan estimates and the policy pr...
* draft: idea (palimpzest-i03); review: reject
* why: g31 with a longer extent, operator 'collapse -> g04'. Same collapse-semantics question as 715.
* operator chooses: does a g1 collapse bind as reject, or convert to the target's idea (question 1)?

### 753 [disagree]

* text: It might be fine to use a cheap, small, fast model for easy operations, and only use the expensive model fo...
* draft: idea (palimpzest-i09); review: reject
* why: Hedged rationale ('It might be fine to ...'), g13 class intuition sentence; the mechanism is already in 752.
* operator chooses: reject as drafted here, or the drafter's idea placement.

### 759 [disagree]

* text: PALIMPZEST dynamically profiles and optimizes based on these considerations and user-specified policies.
* draft: idea (palimpzest-i09); review: reject
* why: 'based on these considerations' has no referent in the extent (g27 'what is this' ruling) and the rest is a g32-class purpose sentence.
* operator chooses: reject as drafted here, or the drafter's idea placement.

### 762 [operator]

* text: PALIMPZEST is implemented using the iterator model.
* draft: null; review: reject
* why: Verbatim g40, operator 'collapse -> g41'. Same collapse-semantics question as 715; if collapses convert, the draft's null is the right target.
* operator chooses: does a g1 collapse bind as reject, or convert to the target's idea (question 1)?

### 764 [disagree]

* text: Our first experimental claim is that PALIMPZEST can use its three optimization strategies to create a set o...
* draft: idea (palimpzest-i10); review: reject
* why: g46 precedent: the 'second experimental claim' sentence was excluded as a collapse into its finding; 764 is the sibling 'first experimental claim', its finding is g38. Follows the collapse question (715) if the operator converts collapses to ideas.
* operator chooses: reject by the g46 precedent, or i10 if collapses convert (question 1).

### 765 [disagree]

* text: We have implemented the optimizations described in Section 4: model selection, code synthesis, multi-data p...
* draft: idea (palimpzest-i09); review: null
* why: Prototype implementation fact conditioning the results, missed-15 class (models tested, accepted null); it names the menu but states no optimization content, and says four where 764 says three.
* operator chooses: null as a setup fact (missed-15 class), or i09 as the menu statement.

### 782 [operator]

* text: PALIMPZEST’s straightforward parallel processing abstractions significantly enhance performance without add...
* draft: idea (palimpzest-i09); review: reject
* why: Verbatim g47, operator 'collapse -> missed-16' (the g1 agent draft had rejected it as unquantified). Same collapse-semantics question as 715.
* operator chooses: does a g1 collapse bind as reject, or convert to the target's idea (question 1)?
