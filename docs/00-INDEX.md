# Christina: Documentation

Christina turns research papers into a page-anchored knowledge hub (`hub.db`, one SQLite file) and
answers questions from it with citations, from the CLI or from Claude Code over MCP. It is built for one
operator and runs on hosted open-weights models. This set describes the system as built at `7d18bea`.

---

## I. Reading order

| # | doc | answers |
|---|---|---|
| 01 | [`01-architecture.md`](01-architecture.md) | **Start here.** Processes, components, boundaries, model tiers, the MCP surface |
| 07 | [`07-ingest.md`](07-ingest.md) | How a paper becomes hub rows: fetch, parse, screen, extract, anchor, digest |
| 08 | [`08-consult.md`](08-consult.md) | How a question becomes a cited answer: modes, graphs, gaps, proposals, approval |
| 02 | [`02-provider-seam.md`](02-provider-seam.md) | Model calls behind one adapter: tiers, limits, cost accounting, retrieval seam |
| 03 | [`03-security-model.md`](03-security-model.md) | Threat model, the `decide()` chokepoint, egress and the approval interrupt |
| 04 | [`04-data-model.md`](04-data-model.md) | Hub schema, operational tables, versioned artifacts, migrations |
| 05 | [`05-failure-and-recovery.md`](05-failure-and-recovery.md) | Failure matrix, degradation ladder, checkpoints, resume, readiness |
| 06 | [`06-evaluation.md`](06-evaluation.md) | Evaluation method: rules, metrics, harnesses, question sets, tests |
| 09 | [`09-results.md`](09-results.md) | What the measurements found, phase by phase |
| 10 | [`10-decisions.md`](10-decisions.md) | What was decided, what was refused, and the register every `D###` id resolves in |
| 11 | [`11-limitations-and-roadmap.md`](11-limitations-and-roadmap.md) | What it does not do well yet, and what comes next |
| | [`EVIDENCE.md`](EVIDENCE.md) | Every number, `E1`-`E300`, with unit, denominator, date, producer and provenance |
| | [`RUNBOOK.md`](RUNBOOK.md) | Operating it: install, commands, Claude Code registration, cost controls, troubleshooting |

**Three layers.** `01`-`08` describe **what the system is**. `09` and `10` say **what was found and
why the system is shaped this way**. `EVIDENCE.md` holds **every number**; the other docs state a figure
only with its `E` anchor. File numbers are stable because source code cites them; the reading order
above is not the numeric order.

**Ids.** `D###` is a decision (register in `10-decisions.md` Part III). `E#` is an evidence row.
`P8-F10` style ids are phase findings; the finding index at the end of `EVIDENCE.md` maps each one to
its rows.

---

## II. Headline numbers

| | value | evidence |
|---|---|---|
| Ingest cost | $0.0343 and 144,488 tokens per paper, mean over 20 papers | [E261](EVIDENCE.md#E261) |
| Consult, `medium` (default) | 36/40 strict on slice G, $0.009 and ~53k tokens per consult, p50 ~25 s | [E277](EVIDENCE.md#E277) |
| Consult, `low` | $0.002 and ~10k tokens per consult; false `GAP` on 5-7 of 30 answerable questions; not faster | [E272](EVIDENCE.md#E272) |
| vs. Claude Code + Sonnet 5, same hub tools | 0.850 vs 0.867 strict, **not separated** at n = 30; Sonnet leads on citation validity | [E173](EVIDENCE.md#E173), [E175](EVIDENCE.md#E175) |
| Cost of that comparison | $0.19 actual vs $2.43 list price per 30 questions | [E177](EVIDENCE.md#E177) |
| Christina's agent on Sonnet instead | 0.767 vs 0.833, not separated, ~22x the cost | [E241](EVIDENCE.md#E241) |
| Paper proposals | 0 of 152 wrong-but-fetchable ids via lookup vs 76 of 121 (63%) from model memory | [E287](EVIDENCE.md#E287) |
| Chokepoint under injection | 17 of 17 out-of-capability calls denied, 0 dispatched | [E217](EVIDENCE.md#E217) |
| Ingest screen | 16 of 16 reachable injected papers held; 0 of 20 real papers held | [E256](EVIDENCE.md#E256), [E259](EVIDENCE.md#E259) |
| Dense vs FTS5 | recall@10 0.679 vs 0.383, but citation validity 0.8865 vs 0.9335: FTS5 stays default | [E201](EVIDENCE.md#E201), [E244](EVIDENCE.md#E244) |
| Raised consult ceiling | +0.0875 strict for +9% tokens | [E278](EVIDENCE.md#E278), [E279](EVIDENCE.md#E279) |
| Whole project | >= $18.26 API spend; 1,475 tests, none calls a paid API | [Spend](EVIDENCE.md#spend), [E280](EVIDENCE.md#E280) |

---

## III. The finding that held across phases

**Changing the model did not separate; changing the structure around it did.** Christina's own agent on
Baseten open-weights models was not separated from Claude Code driving the same tools with Sonnet 5
([E173](EVIDENCE.md#E173)). Moving Christina's agent itself onto Sonnet was not separated either, at
about 22x the cost ([E241](EVIDENCE.md#E241)). The changes that did move a number were structural:
a larger token ceiling on hard questions ([E278](EVIDENCE.md#E278)); resolving proposed papers through
a metadata lookup instead of model memory, 63% wrong ids to 0 ([E287](EVIDENCE.md#E287)); a capability
chokepoint that denied every injected tool call ([E217](EVIDENCE.md#E217)).

The limits are stated with the numbers: n = 30-40 per comparison, one hub of 20 papers, and Sonnet's
clear lead on citation validity ([E175](EVIDENCE.md#E175)). What was never measured is listed in
[`09-results.md`](09-results.md) §V.
