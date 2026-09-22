# Gold adjudication worksheet — palimpzest

**Operator is author of record** (`D25`). Mark every candidate, then this becomes
`eval/gold/<gold_version>/palimpzest.json` in `D36`'s shape: claim text is identity, offsets live
in a per-ingest `anchors` list.

**How to mark.** Replace `pending` on each `verdict:` line with one of:

* `accept` — a claim worth citing this paper for, quoted correctly.
* `reject` — not citable (background, paper-about-itself, caption, restatement), or misquoted.
* `edit` — right claim, wrong extent. Put the corrected quote on the `text:` line beneath it; it
  must still be verbatim from `doc_text` or it will fail the anchor check.

**Add what was missed.** Candidates are what the extractor proposed; a gold set also needs claims
it never offered. Append them under `## Missed` at the end, one `text:` per line, verbatim.

**Record under adjudication:** paper `palimpzest`, `38456` chars, extractor
`pypdfium2 5.13.0+wl7fa78ab036bc+pr2`, run `05c4e44005af`, prompts `b8530306b759b65f`,
config `57f30156fd0b79d3`. 54 candidates.

---

## p. 1

### g01  (assertion)

```
The key insight is that machines, not human engineers, should decide how best to optimize AI
applications.
```

verdict: reject
text:

### g02  (assertion)

```
Engineers should be able to write AI programs at a high level of abstraction and rely on an
optimizer to find a physical implementation that best fits their use case.
```

verdict: reject
text:

## p. 2

### g03  (assertion)

```
PALIMPZEST is designed to optimize a broad class of data-intensive AI workloads we term Semantic
Analytics Applications (defined in Section 2), which includes large-scale information
extraction, data integration, discovery from scientific papers, image understanding tasks, and
multimodal analytics.
```

verdict: reject
text:

### g04  (assertion)

```
PALIMPZEST estimates the cost, time, and quality of each one, then chooses a program based on
runtime user preferences.
```

verdict: accept
text:

### g05  (assertion)

```
PALIMPZEST will allow engineers to write better AI programs more quickly than they could
unaided.
```

verdict: reject
text:

### g06  (assertion)

```
By using a high-level, type-focused, and declarative language, PALIMPZEST can exploit many
optimizations that are not otherwise available.
```

verdict: accept, bare claim with some generic remarks, weak but ok
text:

### g07  (assertion)

```
The core intellectual difference between PALIMPZEST and previous database-style systems is the
addition of the relational convert operator, which transforms an object of one user-defined
schema to another.
```

verdict: accept
text:

### g08  (assertion)

```
This operator, implemented using various methods, often based on foundation models — allows the
programmer to implement many AI tasks in a relational and optimizable style.
```

verdict: collapse
text:

### g09  (assertion)

```
Present experimental results demonstrating that with these optimizations, PALIMPZEST can execute
SAPP workloads in both single and parallel modes, while offering a range of trade-offs that are
more favorable than those of a baseline approach.
```

verdict: reject
text:

### g10  (limitation)

```
zations can be easily added in the future.
```

verdict: reject
text:

### g11  (assertion)

```
SAPPs (1) combine traditional data processing and AI elements, (2) potentially process large
amounts of data, and (3) can be decomposed into a tree of operations over sets of data objects.
```

verdict: accept
text:

### g12  (assertion)

```
The ideal implementation of an AI system for a SAPP workload will jointly optimize its AI-and
conventional data processing elements.
```

verdict: accept
text:

## p. 3

### g13  (assertion)

```
A slightly more sophisticated implementation would reorder the plan so that it applies the
cheapest and most restrictive constraints first, thereby avoiding the time and expense of
invoking a vision model on candidates that will later be discarded.
```

verdict: reject
text:

### g14  (assertion)

```
Optimizing an AI system for SAPP workloads involves accurately predicting runtime, cost, and
quality for each data processing step, which is particularly challenging for semantic tasks.
```

verdict: reject
text:

### g15  (limitation)

```
Additionally, assessing output quality without labeled data often relies on error-prone
heuristics or costly comparisons with a superior model.
```

verdict: accept, it's a claim, though quite obvious in some extent
text:

### g16  (assertion)

```
The decisions around which optimizations to employ are unique and specific for each new task and
dataset.
```

verdict: reject
text:

### g17  (assertion)

```
The system must also forecast how various physical optimizations, like using multiple models or
reducing image resolution, will affect these metrics.
```

verdict: accept
text:

### g18  (assertion)

```
PALIMPZEST treats its programs primarily as a form of computing relational views: the user
specifies a (set of) input relation(s) (called Datasets) and a target output relation to be
computed.
```

verdict: accept
text:

### g19  (assertion)

```
Unlike SQL, PALIMPZEST is intended mainly to be used as a library in a host language: the
current implementation is in Python although there is no reliance on any language-specific
features.
```

verdict: accept
text:

### g20  (limitation)

```
in the future groupby and aggregation could also be implemented using AI-based operations.
```

verdict: accept
text:

### g21  (assertion)

```
By employing a range of different AI models and generation techniques, PALIMPZEST can
automatically compute an implementation for the data-flow corresponding to a user’s program.
```

verdict: collapse, agent is correct, many ideas are repeated
text:

### g22  (limitation)

```
For our prototype implementation, the only logical optimization we consider is filter pushdown,
but more optimizations (e.g. join re-ordering) could also be considered in the future.
```

verdict: accept
text:

## p. 4

### g23  (limitation)

```
In practice, we make the simplifying assumption that operators are independent.
```

verdict: accept
text:

### g24  (limitation)

```
While there is no guarantee that the champion model’s output is correct, computing quality in
this manner guarantees that (at worst) we can identify operators and plans which provide similar
output quality to the champion model at a fraction of the cost.
```

verdict: accept
text:

### g25  (assertion)

```
PALIMPZEST estimates the quality of each physical plan by composing its per-operator estimates
```

verdict: accept
text:

### g26  (assertion)

```
it sums the runtime and cost of each operator and takes the product of their qualities
```

verdict: accept
text:

### g27  (limitation)

```
we have left this to future work
```

verdict: reject, missing context, what is "this", agent suggest edit is ok if the context is verified from paper
text:

### g28  (limitation)

```
taking the product of qualities is consistent with our operator independence assumption
```

verdict: accept (agent's edit is fine), this limitation is known/somewhat assumed from g23
text:

### g29  (assertion)

```
The Plan Executor executes a small set of sentinel plans to gather sample data on plan execution
statistics
```

verdict: accept
text:

### g30  (limitation)

```
We currently test against the plan which uses GPT-4 for every operation
```

verdict: accept
text:

### g31  (assertion)

```
Program Optimizer selects the best physical plan based on its plan estimates and the policy
provided by the user
```

verdict: collapse is correct move
text:

### g32  (assertion)

```
This optimization framework helps PALIMPZEST hypothesize, select, and execute plans better
optimized for user preferences
```

verdict: reject
text:

### g33  (assertion)

```
Managing and exploiting a large space of useful optimizations is PALIMPZEST’s core feature
```

verdict: reject
text:

### g34  (assertion)

```
PALIMPZEST employs logical optimizations to refine the logical plan derived from a user’s
program, aiming to enhance runtime efficiency and reduce costs
```

verdict: reject
text:

### g35  (assertion)

```
These optimizations ensure that the logical plans remain semantically equivalent while
potentially differing in their physical execution, which is crucial for maintaining the
integrity of the results as described below
```

verdict: reject
text:

### g36  (assertion)

```
PALIMPZEST unlocks numerous low-level optimizations that are unavailable through standard LLM
API services, thanks to our declarative programming framework
```

verdict: rehect/collapse is also fine
text:

## p. 5

### g37  (result)

```
The optimization process took 13.1s.
```

verdict: accept
text:

### g38  (result)

```
PALIMPZEST was able to produce physical plans (e.g. PLAN 1) that obtained 3.3x lower runtime,
2.9x lower cost, and up to 1.1x better F1-score than the GPT-4 baseline.
```

verdict: accept
text:

### g39  (result)

```
The plan used input token reduction to trim the real-estate listing text by 50%.
```

verdict: accept
text:

### g40  (assertion)

```
PALIMPZEST is implemented using the iterator model.
```

verdict: collapse
text:

### g41  (assertion)

```
Plan execution proceeds one record at a time with each operator blocking until it receives the
necessary input record(s) from its source operator(s).
```

verdict: accept
text:

### g42  (assertion)

```
The plan re-ordered the execution of the convert and filter operations such that the text-based
operators were executed before the image-based operators.
```

verdict: accept
text:

### g43  (limitation)

```
In the future, we will explore options for visual processing optimizations.
```

verdict: reject/collapse
text:

### g44  (limitation)

```
the majority of the cost and runtime on this workload are dominated by calls to the vision model
— which cannot be optimized away using the methods in our current prototype.
```

verdict: accept
text:

## p. 6

### g45  (result)

```
The plans chosen by PALIMPZEST achieved (on average) 67.5% lower runtime, 65.7% lower cost, and
6% better F1-score than the baseline GPT-4 plan.
```

verdict: accept
text:

### g46  (assertion)

```
PALIMPZEST can identify plans that have better end-to-end runtime, cost, and quality than a
naive plan that uses the same state-of-the-art language model for each operation.
```

verdict: accept/collapse
text:

### g47  (assertion)

```
PALIMPZEST’s straightforward parallel processing abstractions significantly enhance performance
without additional user effort.
```

verdict: collapse
text:

### g48  (assertion)

```
Overall, we found that PALIMPZEST identifies plans in the space of physical candidates which (1)
offer significant performance improvements over the GPT-4 baseline, (2) generally satisfy policy
constraints, and (3) have speedups and cost savings which outweigh the optimization overhead.
```

verdict: accept
text:

### g49  (assertion)

```
PALIMPZEST also seeks efficient program-specific implementations
```

verdict: reject
text:

### g50  (assertion)

```
a gap PALIMPZEST addresses with explicit programmer input for logic construction
```

verdict: reject, no context
text:

### g51  (assertion)

```
Unlike crowd-based systems, PALIMPZEST leverages LLMs to offer broader flexibility (e.g., rapid
code generation), addresses unique challenges like token optimization, and avoids issues with
inconsistent human labor
```

verdict: preject, generic
text:

### g52  (assertion)

```
PALIMPZEST allows users to program AI workloads using a declarative language and optimizes them
efficiently, enabling focus on application logic rather than AI model intricacies
```

verdict: reject
text:

### g53  (assertion)

```
It integrates logical and physical planning for optimal execution and uses sample data to
balance runtime, cost, and quality
```

verdict: accept/collapse
text:

### g54  (assertion)

```
This makes PALIMPZEST valuable for developers and organizations leveraging modern AI efficiently
and affordably, particularly in developing SAPPs
```

verdict: reject
text:

---

## Missed

Claims the extractor did not propose. One per line, verbatim from the paper.

text:
