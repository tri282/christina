# Gold adjudication verdicts — palimpzest (DRAFT)

**Status: draft for operator ratification.** The operator is author of record (`D25`); nothing here
is final. These are proposed verdicts for the 54 candidates in
`eval/gold/palimpzest-worksheet.md`, plus proposed additions. That worksheet was not modified.

Record under adjudication: paper `palimpzest`, `38456` chars, extractor
`pypdfium2 5.13.0+wl7fa78ab036bc+pr2`, run `05c4e44005af`, prompts `b8530306b759b65f`,
config `57f30156fd0b79d3`. 54 candidates.

**Verification method.** Every quote proposed below (`edit` corrections and `## Missed`) was run
through `src.ingest.anchor.locate()` against the live `doc_text` from `data/hub/hub.db`, and the
returned offsets were checked against the `span` table's page boundaries for whole-page containment.
All quotes listed under `## Missed` resolve and sit inside a single span. One further candidate was
dropped for crossing a page boundary — see `## Uncertain`.

## 1. Summary

| verdict | n |
|---|---|
| accept | 25 |
| edit | 2 |
| collapse | 7 |
| reject | 20 |
| **total** | **54** |

Proposed additions under `## Missed`: 23.

The candidate set is weaker than its size suggests: 27 of 54 (reject + collapse) carry no gold
value. The extractor **over-collects framing prose** — thesis statements (`g01`, `g02`), contribution
bullets (`g09`), section-opening topic sentences (`g33`, `g34`, `g35`), related-work sentences about
other people's systems (`g49`, `g50`, `g51`), and the entire conclusion (`g52`–`g54`). It has a
visible bias toward sentences containing the system name in subject position, which is exactly where
the marketing sentences live and exactly where the mechanisms do not. It **under-collects the
paper's actual machinery and its numbers**: it missed the definition of the convert operator (the
paper's stated core contribution), the LLM implementation of convert, the sentinel-plan sampling
mechanism, the champion-model quality inference, three of the four physical optimizations, the 5%
sentinel sample fraction, the 9,200-line prototype, and the 100-listing / 23-positive workload
denominator. Its `limitation` class is the best-performing one — `g22`, `g23`, `g24`, `g30`, `g44`
are all genuine — but it also emits bare dangling fragments as limitations (`g27` "we have left this
to future work", `g10`). `g10` is not merely thin: it starts mid-word inside "optimizations" and is
rejected outright by `locate()`'s word-boundary check, so it could never anchor.

## 2. Candidate verdicts

### g01
verdict: reject
The operator's own calibration example: a thesis sentence a business-press writer would quote, not a mechanism.

### g02
verdict: reject
Same thesis as g01 restated as a should-statement; no mechanism, no measurement.

### g03
verdict: reject
Paper-about-itself scope blurb; the citable SAPP content is the definition in g11, not this domain list.

### g04
verdict: accept
States the optimizer's contract — estimate cost/time/quality per candidate program, then select on runtime user preference.

### g05
verdict: reject
Aspirational claim about the system's value, unmeasured; the RDBMS-analogy register is non-specialist.

### g06
verdict: accept
Names the enabling property (high-level, type-focused, declarative) that the whole optimization space depends on.

### g07
verdict: accept
The paper's stated core intellectual contribution: the relational convert operator between user-defined schemas.

### g08
verdict: collapse -> g07
Same claim as g07 seen from the programmer's side; g07 is the more specific and quotable half.

### g09
verdict: reject
Contribution bullet — a sentence about the paper as an artifact.

### g10
verdict: reject
Broken fragment beginning mid-word inside "optimizations"; `locate()` rejects it on word boundary, and the underlying extensibility claim is generic.

### g11
verdict: accept
The three-part definition of SAPPs, the workload class this paper introduces.

### g12
verdict: accept
The joint-optimization premise (AI plus conventional data processing in one plan) that motivates the whole design.

### g13
verdict: reject
Textbook predicate-reordering intuition inside a worked example; g42 carries the same idea as something the system actually did.

### g14
verdict: reject
Generic problem framing; the specific and citable half of this paragraph is g15.

### g15
verdict: accept
States the concrete hard problem — quality estimation without labels — that the champion-model design answers.

### g16
verdict: reject
Too generic to attribute to this paper; "unique and specific for each new task" could be written by anyone.

### g17
verdict: accept
A specialist requirement on the cost model, with concrete instances (multiple models, reduced image resolution).

### g18
verdict: accept
The core data model: programs as computed relational views over Datasets and Schemas.

### g19
verdict: accept
A concrete interface decision (host-language library, not SQL) that a researcher comparing declarative AI interfaces would cite.

### g20
verdict: accept
A stated scope limit on the current operator set, naming which operators are still non-AI.

### g21
verdict: collapse -> g06
Restates the declarative-enables-automatic-implementation claim; g06 names the language properties that make it work.

### g22
verdict: accept
Specific stated prototype limitation: filter pushdown is the only logical optimization considered.

### g23
verdict: accept
The operator-independence assumption — one of the claims the operator flagged as genuinely worth knowing.

### g24
verdict: accept
The exact epistemic guarantee (and non-guarantee) of champion-model-relative quality scoring.

### g25
verdict: accept
Quality composition by per-operator estimates; operator-named calibration anchor.

### g26
verdict: accept
Sums runtime and cost, takes the product of qualities; operator-named calibration anchor.

### g27
verdict: edit
Right claim, dangling extent — the bare fragment names no subject; corrected to the full parenthetical.
text: We may also validate operator quality against groundtruth labels, although we have left this to future work

### g28
verdict: edit
The metric scoping ("For quality metrics such as accuracy") is load-bearing and was cut off.
text: For quality metrics such as accuracy, taking the product of qualities is consistent with our operator independence assumption.

### g29
verdict: accept
The sentinel-plan profiling step as a named architectural role; keep alongside the fuller mechanism sentence proposed in `## Missed`.

### g30
verdict: accept
Names the champion plan concretely (GPT-4 for every operation), which is what makes every quality number interpretable.

### g31
verdict: collapse -> g04
Same claim as g04 (select on estimates plus user policy), stated in architecture-component terms.

### g32
verdict: reject
Vague restatement of the framework's purpose; no mechanism survives the paraphrase.

### g33
verdict: reject
Section-opening topic sentence about the paper's own importance.

### g34
verdict: reject
Generic statement that logical optimization reduces cost — true of any query optimizer since 1979.

### g35
verdict: reject
Generic semantic-equivalence property; not specific to this system.

### g36
verdict: collapse -> g06
Same claim as g06 (declarative framing unlocks otherwise-unavailable optimizations), in section-opening register.

### g37
verdict: accept
A measured number this paper produced; the optimization overhead is the denominator for every speedup claim.

### g38
verdict: accept
The headline measured result with all three axes and its baseline named.

### g39
verdict: accept
A measured mechanism detail: the 50% input-token trim that produced part of the saving.

### g40
verdict: accept
Concrete execution-model commitment (iterator model) that bounds every runtime number reported.

### g41
verdict: collapse -> g40
The blocking-per-record semantics are the direct consequence of g40's iterator model, in the adjacent sentence.

### g42
verdict: accept
Explains the measured win mechanistically — text-before-image reordering avoiding vision calls.

### g43
verdict: collapse -> g44
Bare future-work sentence; g44 states the same limitation with the reason it exists.

### g44
verdict: accept
A real stated limitation with a cost attribution: vision-model calls dominate and are outside the prototype's reach.

### g45
verdict: accept
The averaged measured result across selected plans, with baseline named.

### g46
verdict: collapse -> g48
This is the experimental claim; g48 is the same content stated as the finding, with three specific parts.

### g47
verdict: reject
Unquantified performance assertion whose supporting results live in the technical report, not this paper.

### g48
verdict: accept
The three-part finding, including the non-obvious third part: savings outweigh optimization overhead.

### g49
verdict: reject
Fragment of a related-work sentence about SkyPilot.

### g50
verdict: reject
Fragment of a related-work sentence about Caesura; background on other people's work.

### g51
verdict: reject
Related-work positioning against crowd-based systems; background, and the differentiators are asserted, not shown.

### g52
verdict: reject
Conclusion restatement.

### g53
verdict: reject
Conclusion restatement.

### g54
verdict: reject
Conclusion restatement in value-proposition register — the clearest instance of the non-specialist side of the audience test.

## 3. Missed

Claims a researcher would cite that the extractor never proposed. **Every quote below was verified**
by running `src.ingest.anchor.locate()` against the live `doc_text` and confirming the resolved
offsets fall inside a single `span` row. All 23 resolve and anchor cleanly.

text: a high-quality open source LLM on a modern GPU processes about 100-125 tokens per second, yielding a throughput of less than 1 KB per second, assuming that each token averages 5 bytes
The concrete throughput figure behind the "AI is orders of magnitude slower than the data stack" argument; widely reusable as a motivating number.
Note: real finding, but number can be stale at some point, so I guess paper metadata matters

text: These numbers are many orders of magnitude worse than any other component of the modern data processing stack, such as storage, network bandwidth, SQL query processing time, and so on.
The framing claim that justifies treating LLM calls as the optimization target; specific to the data-systems argument, not generic AI commentary.
Collapsible, need some extra context

text: The Convert operator transforms a typed data object with schema A into a new object with a different schema B, by computing the set of fields in schema B which do not explicitly exist in schema A.
The definition of the paper's stated core contribution. The extractor took g07's claim *about* convert but never took convert's definition.
Accept

text: One physical implementation of convert uses an LLM: the fields of schema A will be marshaled into a prompt as key-value pairs along with the user-provided field descriptions, and the LLM will be asked to produce the output field(s) for schema B.
The actual logical-to-physical lowering for the key operator — the most directly reusable mechanism in the paper.
Accept

text: The correct behavior of a convert operation is often implied only by the user’s specification of the input and output Schemas.
A sharp design claim about where operator semantics come from; anyone building schema-driven LLM operators would cite it.
Accept

text: The current policies are predefined to focus on runtime, cost, or quality, with customizable parameters set by users.
A stated expressiveness limit on the policy language, which bounds what "Pareto-optimal under a user policy" actually means here.
Accept

text: In the worst case, this would require enumerating an exponentially large number of physical plans and estimating the performance of each one.
States the complexity problem that the independence assumption exists to dodge; cite-paired with g23.
Accept

text: Our assumption of operator independence is strong, however it makes estimating plan costs for an exponentially large space of plans tractable and still results in the optimizer selecting plans which perform well in practice
The authors' own defense of the assumption, and their honest label for it ("strong"). The operator flagged the independence claims as valuable; the extractor took g23 and g28 but missed this.
Accept

text: PALIMPZEST executes a set of sentinel plans on a small set of validation examples, where each plan uses a different model for its LLM-enabled operations.
The sentinel mechanism stated in full — one plan per model over a validation sample. g29 is the thin version of this.
Accept

text: We also infer a distribution of the quality of each operator by comparing its performance to that of the operator which uses the “champion model" (e.g. GPT-4 in our experiments, but generally the most expensive and/or highest quality model).
Defines champion-model-relative quality, the label-free quality estimator that g15 and g24 both depend on.
Accept

text: Convert Reordering, rearranging convert operations within the plan. It is particularly effective when expensive convert operations can be postponed until after selective filters that do not depend on their outputs, thus saving computation.
A named logical optimization with its precondition; also the evidence for the internal inconsistency noted in `## Uncertain`.
Accept

text: By substituting LLM calls with synthesized functions based on a set of sample inputs, PALIMPZEST significantly reduces runtime and costs.
The code-synthesis optimization: replacing model calls with generated code where semantics permit.
Accept

text: Row-centric processing involves a single LLM call for multiple outputs from one input record, while column-centric processing may enhance accuracy by focusing on one field at a time.
The prompt-marshaling tradeoff, stated as an accuracy-versus-call-count choice; directly reusable by anyone designing extraction prompts.
Accept

text: We have implemented an early PALIMPZEST prototype in about 9,200 lines of Python code.
A measured artifact fact; the standard thing to cite when characterizing the prototype's maturity.
Reject, no result, just a fact

text: We currently test the system using the gpt-3.5-turbo-0125, gpt-4-0125preview, and gpt-4-vision-preview OpenAI models
The exact model set behind every number in the paper; without it no result is reproducible or comparable across time.
Accept

text: many operations — including the convert operator — have parallel implementations that take advantage of parallelism offered by the underlying service or hardware
Scopes the parallelism claim to specific operators, which g47 asserts without scoping.
Accept

text: We evaluated PALIMPZEST using the Real Estate Search workload, which consists of 100 manually scraped real estate listings from Boston and Cambridge, MA.
The evaluation denominator. Every percentage in the paper is over n=100; the extractor proposed the percentages and none of the denominators.
Accept

text: Of the listings, 23 met all criteria.
The positive-class count — required to interpret any F1-score reported here.
Accept

text: We chose these plans as baselines because they represent the performance one might expect if they naively implemented the system using a single model without tuning or optimizing individual operators.
The baseline-selection justification; anyone contesting or reusing the 3.3x/2.9x numbers cites this first.
Accept

text: During sample-based statistics collection, we used 5% of the workload’s total input size to run our sentinel plans, which gathered data to help estimate the cost of all plans.
The sample fraction the whole cost model is built on, and the number the 13.1s overhead trades against.
Accept

text: It is worth mentioning that the GPT-4 baseline plan occasionally failed to format its output(s) correctly, which contributed to its lower F1-score.
An observed failure mode that partly explains the quality result — and a caveat an honest citer of g38 needs.
Accept

text: users rarely know ahead of time whether a model will succeed for a given prompt and input
The epistemic argument for runtime plan selection over static prompt engineering.
Accept

text: A key benefit of using PALIMPZEST is that it can detect bad plans for the user at runtime, and select better ones instead.
States runtime bad-plan detection as a capability, which is a different claim from plan selection on estimates (g04).
Accept

## 4. Uncertain

Calls I did not want to make alone.

* **`g17` (accept as drafted).** It is a requirement statement, not a mechanism this paper builds.
  I accepted it because its instances (multiple models, reduced image resolution) are specialist and
  concrete, but it sits close to `g14`, which I rejected as generic. If the operator prefers a hard
  line against problem-framing sentences, `g17` should fall with `g14`.
* **`g20` and `g22` (accepted).** Both are future-work notes rather than findings. I accepted them
  under "stated limitation", since each names precisely what the prototype does not do. If
  future-work sentences are out of scope as a class, both go, and `g27`'s edit goes with them.
* **`g29` versus the fuller sentinel sentence in `## Missed`.** Both survive as separate claims
  (architectural role versus mechanism), but they are adjacent enough that the operator may prefer
  to keep only the `## Missed` one and reject `g29`.
* **Internal inconsistency in the paper, flagged not resolved.** `g22` states that filter pushdown
  is the *only* logical optimization in the prototype, while Section 4 describes two implemented
  logical optimizations, Filter Reordering and Convert Reordering. Both statements are verbatim in
  `doc_text`. I accepted `g22` and proposed the Convert Reordering sentence in `## Missed`, so the
  gold set would contain both sides. That may be correct (the gold set records what the paper says),
  or the operator may want one of them dropped.
* **One proposed claim dropped for anchoring, not for content.** "This method’s applicability is
  limited in scenarios without clear schemas, such as in the naive chat-processing use case" is a
  genuine stated limitation of input token reduction and would otherwise be in `## Missed`. It
  resolves at chars 25741–25861, crossing the p.4/p.5 span boundary at 25745, so `span_containing()`
  rejects it. It cannot enter the gold set under this ingest without a shorter extent, and no
  shorter extent within one page carries the claim.
* **`g51` (rejected).** It is related-work background by the stated rule, but it does contain the
  paper's own positioning against LLM-as-crowd-worker systems, which a researcher in that subarea
  might well cite. I rejected it on the rule; the operator may want to override.
