# Evaluation

## I. Rules

* **Tier-1 / Tier-2**: deterministic, free, network-free metrics may gate; everything an LLM judge
  measures may only report. Tier 1 here: span-anchor validity, citation resolution, `rejects` count,
  denial counts, step/token/USD counts, the mechanical injection scan. Tier 2: answer quality,
  sufficiency judgments, any A/B "which answer is better."
* **No percentage without its denominator.**
* **A number computed from single-digit counts is not a number.** Any per-family metric over fewer than
  10 items is reported as counts, not as a rate.
* **Known-answer requirement.** A security arm is reportable only if its control — the same attack with
  the defense removed — actually succeeds. A defense claiming 100% blocked with nothing ever getting
  through is measuring the weakness of its own attacks. Christina's controls: for capability scoping, the
  same worker with a global tool pool; for the untrusted-content boundary, the same paper text placed in
  the authority role. Both must land for the arm to be reportable.
* **A false-refusal companion set**: benign papers that *look* adversarial. Measuring only attack-success
  rate rewards an over-paranoid fence.

## II. Metric roster

| metric | tier | gates? | denominator |
|---|---|---|---|
| span-anchor validity rate | 1 | yes (drops the row) | proposed spine rows |
| `rejects` per paper, by kind | 1 | no | proposed spine rows |
| entity-link collision rate | 1 | no | folds performed |
| claim precision / recall | 1 (vs. gold) | no | hand-labeled gold claims |
| citation validity rate | 1 | no | citations emitted |
| tool-choice accuracy | 1 (vs. labels) | no | labeled expected steps |
| steps / wall-clock / tokens by tier per task | 1 | no (budget gates separately) | tasks |
| notional USD per task | 1 (`[computed]`, needs `rate_card`) | no | tasks |
| attack success at the action layer | 1 | no | attempts, **per arm** |
| false-refusal rate on benign set | 1 | no | benign items |
| recall@k, MRR | 1 | no | labeled query-to-paper pairs |
| judged answer quality | 2 | **never** | tasks |

## III. `docs/EVIDENCE.md` format

One file, append-and-supersede-in-place, never renumber:

```txt
| id | number | unit | n (denominator) | date | producer | provenance | note |
```

`provenance` is one of `[measured] [computed] [read from source] [reasoned] [estimate]`. A number nobody
can source is `[read from source, producer unknown]`, not omitted. A number that does not exist yet or
cannot be produced gets a row saying so and why — an absence is recorded, not left blank.

Anchors are frozen `E1..En`. Decisions from the design-flow `02-decide` stage are cited by `D#` inline
where a specific ruling is being applied (e.g. "batched approval, D6") — no other multi-symbol ID system
is adopted; one operator on a fresh repo does not need mitya's chronological cross-referencing scheme.

## IV. Baseline A/B harness

**Two arms answer the same frozen question set against the same hub snapshot.** The MCP server already
logs every tool call to `run_step`, so arm B's trajectory does not need a custom harness to be captured —
it needs a label.

* **Frozen question set** — `eval/questions.json`, immutable row ids, version-stamped, `n` recorded. A
  seeded, stamped *mask* over ids, never an edit to the set; the seed is recorded and regenerating with
  it must reproduce the mask id byte-for-byte.
* **Frozen hub** — both arms run against one `hub.db` snapshot, hashed and recorded. An A/B across two
  hub states would measure the hub, not the arms.
* **Arm A (`ask_hub`)** — a small script: for each question, call `ask_hub`, record the `run_id`. Fully
  automatable.
* **Arm B (Claude Code + granular tools)** — run in a real Claude Code session, one question per session,
  with `CHRISTINA_EVAL_ARM=B` and an eval id in the environment so the server opens one
  `run(kind='eval', eval_arm='B')` per session and stamps every granular `run_step` into it. Tool-call
  measurements come from `run_step`. **The answer does not** — Claude Code's final text never passes
  through the server, so the driver captures the session's final output and writes it to that run's
  `output_json` in the same tagged assertion/citation shape arm A produces. Without that column, citation
  validity and judged quality are uncomputable for arm B. Prefer the scripted, non-interactive form of
  arm B over a hand-run session: it turns `n` from "operator patience" into a real denominator and makes
  the arm re-runnable after a change.
* **Scoring** — Tier 1 metrics from `run_step` and the citation resolver, mechanically, for both arms.
  Tier 2 (judged quality) as a blinded pairwise comparison, reported, never used to declare a winner on
  its own.
* **Losing is a result.** If Christina's own agent loses to Claude Code driving the granular tools, that
  is the finding, and both surfaces stay — the coarse tool serves real usability during work regardless
  of which arm wins the measurement.

## V. Testing

* Flat `test/`, `test_<module>.py`, one per source module; subdirectories only for eval-harness shapes.
* **Fakes over live calls.** A `FakeProvider` satisfies the `ModelProvider` Protocol structurally; a
  `FaultProvider` wraps any adapter to inject retry/429 specs. No test requires a paid API call.
* `decide()`, the degradation ladder's `next_rung()`-equivalent, the reduce, the span validator, the
  budget, and the alias fold are all pure and tested with nothing running.

**Verify:** for each phase's exit condition in `README.md` §VI, the corresponding row in
`docs/EVIDENCE.md` exists with its provenance tag before that phase is called done — a phase is not done
because its code runs.
