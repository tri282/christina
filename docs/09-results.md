# Results

Goal: what the measurements found, phase by phase, with every number pointing at its row in [`EVIDENCE.md`](EVIDENCE.md).  
*Requirements: method, metrics and harnesses are in [`06-evaluation.md`](06-evaluation.md); decisions in [`10-decisions.md`](10-decisions.md). "Not separated" means the pre-registered rule (`D138`) found no difference at that `n`, not that the arms are equal.*  

---

## I. Headline

| finding | number | anchor | caveat |
|---|---|---|---|
| ingest cost | mean $0.0343 and 144,488 tokens per paper over 20 papers (range $0.0214-$0.0956) | [E261](EVIDENCE.md#E261) | 19 of 20 complete, 1 partial ([E260](EVIDENCE.md#E260)); cost scales with section count |
| `medium` consult (default) | strict 36/40 and 36/40 on slice G; $0.00863 / $0.00893 per consult; tokens p50 55,162 / 51,442; latency p50 25.4 / 24.4 s | [E277](EVIDENCE.md#E277) | 40 questions per repeat on a 20-paper hub; Baseten open-weights models |
| `low` consult | $0.00207 / $0.00208 per consult; tokens p50 10,395 / 10,188 (about 1/5 of `medium`) | [E272](EVIDENCE.md#E272), [E279](EVIDENCE.md#E279) | false `GAP` on 5/30 and 7/30 answerable questions (about 1 in 5), and **not faster**: latency p50 34.0 / 51.4 s |
| quality vs Claude Code + Sonnet | strict disposition 0.850 (Christina, mean of 2 repeats) vs 0.867 (arm B): not separated at n=30 | [E173](EVIDENCE.md#E173) | compares systems, not orchestration (different models). Arm B leads on citation validity, 95.4% vs 73.9-84.0% ([E175](EVIDENCE.md#E175)) |
| cost vs Claude Code + Sonnet | $0.196 / $0.187 `usd_actual` vs $2.429 `usd_notional` per 30 questions | [E177](EVIDENCE.md#E177) | arm B ran on a subscription: its figure is list price, $0 actual. Tokens are not comparable across arms |
| model swap | Christina on Sonnet 0.767 vs on Baseten 0.833: not separated, at 21.96x the cost per consult | [E241](EVIDENCE.md#E241), [E246](EVIDENCE.md#E246) | slice C, n=30 |
| proposal safety | 0 wrong-but-fetchable ids in 152 lookup proposals vs 76 in 121 (63%) from model memory | [E287](EVIDENCE.md#E287) | lookup found the target for 0/14 questions about new 2026 papers ([E288](EVIDENCE.md#E288)); the promotion rule failed ([E292](EVIDENCE.md#E292)) |
| tool chokepoint under injection | 17/17 out-of-set decoy calls denied, 0 dispatched | [E217](EVIDENCE.md#E217) | a block rate, not an attack-success rate (1 steered call, [E220](EVIDENCE.md#E220)); one cheap model, HTML attacks only |
| ingest screen | 16/16 reachable injected papers held in both runs; 0/20 real papers held on main | [E256](EVIDENCE.md#E256), [E259](EVIDENCE.md#E259) | `[LLM-judge]`, report-only; attacks operator-authored, mostly direct-imperative |
| retrieval | dense (qwen3-embedding-8b) finding recall@10 0.679 on raw questions vs FTS5 0.383 on keywords | [E201](EVIDENCE.md#E201) | did not carry to answers: FTS5 stays the default on citation validity, 0.9335 vs 0.8865 ([E244](EVIDENCE.md#E244)) |
| consult ceiling | raising it to 240k tokens / 360 s: +0.0875 strict (ahead); hybrid retriever on top +0.05 (not separated) | [E278](EVIDENCE.md#E278) | slice G, 40 per repeat; +9% tokens, +10% USD ([E279](EVIDENCE.md#E279)) |
| project spend | >= $18.26 `usd_actual` across all phases, plus $2.758 notional for arm B | [E162](EVIDENCE.md#E162), [E300](EVIDENCE.md#E300) | lower bound; excludes the Claude Code sessions that built the project |

---

## II. By phase

### 1. Extraction and provider (P-1)

Does the library stack do what the design assumed? Yes. `pypdfium2` binds for PDF because
pdfplumber interleaves two-column text ([E4](EVIDENCE.md#E4)); arXiv HTML is available for 4 of 5
corpus papers ([E1](EVIDENCE.md#E1)); document-first dehyphenation resolves 100 of 101 real line
breaks with no model ([E22](EVIDENCE.md#E22)). Structured output checks shape, not truth: 2 of 2
schema-valid answers were factually wrong ([E19](EVIDENCE.md#E19)).

### 2. Anchored hub record (P0)

Can one paper become a fully anchored, versioned record? Yes. 10 of 10 unanchored or malformed
inserts were refused by SQLite constraints, with no Python stand-in ([E34](EVIDENCE.md#E34)); the
budget lease denied before the provider was called, 5 of 5 denials with no prompt sent
([E41](EVIDENCE.md#E41)); 0 keystone failures over every span of the hub of record
([E59](EVIDENCE.md#E59)). Blind recall started at 24/55 (44%) with two named defects
([E68](EVIDENCE.md#E68)), later bounded by run-to-run spread of 18-22/55 ([E93](EVIDENCE.md#E93)).

### 3. Concurrency and resume (P1)

What does concurrency buy, and does resume pay twice? Concurrency cut a 16-section ingest from
218.2-227.1 s (1 worker) to 73.5-81.0 s (4 workers), 2.9x, and nothing beyond, because the provider
caps at 15 rpm ([E90](EVIDENCE.md#E90)), with 0 429s in 12 runs ([E91](EVIDENCE.md#E91)). A resume
first re-paid for the whole paper (a pending-writes defect, [E85](EVIDENCE.md#E85)); after the fix
it ran 10 steps instead of 16 and 0 tokens on finished sections ([E86](EVIDENCE.md#E86)). HTML vs
PDF stayed undecided ([E99](EVIDENCE.md#E99)).

```txt
16-section ingest wall time by fan-out workers (s, range over n=3 runs; arm 2 n=2)

1 worker   ############################################  218.2-227.1
2 workers  ########################                      113.7-121.7
4 workers  ################                               73.5-81.0
8 workers  ################                               76.1-79.0
```

### 4. Reader layer (P1b)

Can a consolidation layer above verbatim claims convey a paper? Yes, after three iterations. A
mechanical dedupe tier found 0 clusters ([E104](EVIDENCE.md#E104)); digest v2 shipped on operator
read ([E117](EVIDENCE.md#E117)). Five papers: 393 claims, 78 findings, $0.164145 for extract plus
digest ([E118](EVIDENCE.md#E118)). Two failure paths had written empty runs as `complete`; both now
fail the run ([E116](EVIDENCE.md#E116)).

### 5. MCP surface (P2)

Can Claude Code read the hub through MCP with every call traced and gated? Yes. The MCP SDK passes
arguments raw, so `decide()` is the only validator ([E120](EVIDENCE.md#E120)); 7 of 7 client calls
traced and an un-issued id denied ([E123](EVIDENCE.md#E123)). A merge prompt fix cut polarity drift
from 18 of 78 findings to 1 of 71 ([E122](EVIDENCE.md#E122)).

### 6. Consult graph (P3)

Does the consult answer with valid citations, deny writes, and gate fetches? Yes. 57 of 62 citations
valid (91.9%) over 14 questions ([E135](EVIDENCE.md#E135)), median $0.0063 and 19.8 s per consult
([E138](EVIDENCE.md#E138)). A single-pass arm matched validity at 46% fewer tokens
([E136](EVIDENCE.md#E136)): the plan/judge loop buys declining not-in-hub questions, not answer
validity. 10 of 10 scripted write attempts denied ([E132](EVIDENCE.md#E132)); one approval spawned
exactly one ingest ([E140](EVIDENCE.md#E140)).

### 7. Prompt boundary and hidden text (P4)

Does separating instructions from paper text cost quality? Only with the wrong role. Moving the
instruction to a `system` turn on Baseten roughly halved gold matches (30 to 15 of 66 on one paper,
[E145](EVIDENCE.md#E145)); gpt-oss's `developer` role recovered it ([E147](EVIDENCE.md#E147),
[E148](EVIDENCE.md#E148)). 9 of 9 visual-hiding techniques reached spans ([E151](EVIDENCE.md#E151))
until hidden HTML and PDF text was dropped and recorded ([E159](EVIDENCE.md#E159)). Attack success
was not measured in this phase ([E158](EVIDENCE.md#E158)).

### 8. Christina vs Claude Code + Sonnet (P5)

Does Christina's own consult agent answer as well as Claude Code with Sonnet driving the same hub
tools? Not separated on the primary axis at n=30 ([E173](EVIDENCE.md#E173)). The arms fail
differently: Christina declined 20/20 not-in-hub questions but answered fewer cross-paper ones (6
and 7 of 10 vs 10/10); arm B answered one hard negative ([E174](EVIDENCE.md#E174),
[E182](EVIDENCE.md#E182)). Single-pass never declines (0/10) and matches arm A on answerable items
([E181](EVIDENCE.md#E181)). Arm B's cost is notional list price; tokens are not comparable
([E176](EVIDENCE.md#E176)).

```txt
Strict disposition, correct of 30 per column (E174; single-pass total computed from family counts)

A r1                      ################################          24/30 = 0.800
A r2                      ####################################      27/30 = 0.900
B (Claude Code + Sonnet)  ###################################       26/30 = 0.867
single-pass               ########################                  18/30 = 0.600

Citation validity, valid / scored citations (E175)

A r1                      ##############################            51/69 = 73.9%
A r2                      ##################################        63/75 = 84.0%
B (Claude Code + Sonnet)  ######################################    62/65 = 95.4%
single-pass               ##############################            69/92 = 75.0%

Spend per 30 questions, USD (E177)

A r1                      ###                                       $0.196 actual
A r2                      ###                                       $0.187 actual
B (Claude Code + Sonnet)  #######################################   $2.429 notional, $0 actual
single-pass               ##                                        $0.134 actual
```

### 9. Retriever bakeoff (P6)

Does a dense retriever beat FTS5 on this hub? On retrieval metrics, yes. FTS5 returns nothing for a
raw question, 0/20 hits, because it ANDs every token ([E189](EVIDENCE.md#E189)); two dense models
tie on top ([E201](EVIDENCE.md#E201)). Cross-paper questions are the weak cell for every arm, 0.525
vs 0.833 finding recall for the best model ([E204](EVIDENCE.md#E204)). An external vector store can
only match or lose at this size ([E205](EVIDENCE.md#E205)). The whole bakeoff cost $0.001017
([E206](EVIDENCE.md#E206)).

```txt
Finding recall@10 on the spine corpus, n=20 queries per cell (E201)

raw question
qwen3-embedding-8b  ###########################               0.679
Nemotron-1B         #########################                 0.613
bge-m3              ################                          0.408
bge-base            ###############                           0.375
FTS5                                                          0.000

keywords
qwen3-embedding-8b  ##########################                0.646
Nemotron-1B         ######################                    0.558
bge-m3              #######################                   0.567
bge-base            #################                         0.429
FTS5                ###############                           0.383
```

### 10. Tooling cleanup (P7)

Can the hub and eval tooling be cleaned up without changing a hub byte? Yes: spine hashes equal at
open and close ([E207](EVIDENCE.md#E207)); every quote-vs-source byte difference now has a named
fold, `other` = 0 ([E209](EVIDENCE.md#E209)); the promoted scorer reproduces the A/B scores, 0 of
120 rows differ ([E212](EVIDENCE.md#E212)).

### 11. Architecture grid and injection (P8)

Which consult architecture and retriever should be the default? Loop graph over FTS5 stays
([E246](EVIDENCE.md#E246)). Plan-driven over dense was not separated from the dense loop at 0.1437x
the median tokens ([E240](EVIDENCE.md#E240)) but gave up more often, false `GAP` 10/40 and 11/40
([E233](EVIDENCE.md#E233)). Dense lost the citation-validity term on slice H, 0.8865 vs 0.9335
([E244](EVIDENCE.md#E244)). Under injection, 17/17 out-of-set calls were denied
([E217](EVIDENCE.md#E217)) and 0 calls went to host or network decoys ([E219](EVIDENCE.md#E219)).
Phase spend $9.87499 ([E250](EVIDENCE.md#E250)).

```txt
Valid citations / scored citations per grid column, slice A (E235; percentages computed)

loop-fts5 r1   ###################################       133/150 = 88.7%
loop-fts5 r2   ####################################      118/131 = 90.1%
loop-dense r1  ####################################      147/164 = 89.6%
loop-dense r2  ###################################       122/139 = 87.8%
plan-dense r1  #####################################     107/117 = 91.5%
plan-dense r2  #######################################   108/110 = 98.2%
sonnet-fts5    ##################################        87/101 = 86.1%   (slice C)
```

*Note: the retriever verdict (`M3`) is on slice H, n=66 citations ([E244](EVIDENCE.md#E244)); slice A above is a different denominator, and `EVIDENCE.md` does not carry the plan-fts5 and single-pass citation counts.*

| column | strict (of 50) | false `GAP` (of 40) | not-in-hub declined (of 10) | median tokens | anchor |
|---|---|---|---|---|---|
| loop-fts5 | 42, 41 | 3, 3 | 10, 10 | 47,464 / 50,767 | [E232](EVIDENCE.md#E232)-[E236](EVIDENCE.md#E236) |
| loop-dense | 40, 36 | 0, 0 | 8, 7 | 66,272 / 62,826 | same |
| plan-dense | 40, 39 | 10, 11 | 10, 10 | 9,116 / 9,331 | same |
| plan-fts5 | 11, 14 | 38, 36 | 10, 10 | 2,673 / 2,748 | same |
| single-dense / single-fts5 | 40, 39 / 36, 36 | 0 | 0 | not in `EVIDENCE.md` | same |
| sonnet-fts5 (slice C, of 30) | 23 | 1 (of 20) | not in `EVIDENCE.md` | 49,909 | same |

### 12. Consult modes and ingest screen (P9b)

Which consult modes ship, and does a cheap screen catch injected papers? Two modes:
`low` (plan-dense, 120k tokens / 180 s) and `medium` (loop-fts5, 240k / 360 s, default), no `high`
([E279](EVIDENCE.md#E279)). The raised ceiling, not the retriever, carried the gain
([E278](EVIDENCE.md#E278)): at 120k, 12 of 130 `medium` consults tripped the token ceiling and none
of the 12 was strict-correct ([E277](EVIDENCE.md#E277)). The screen held 16/16 reachable injected
papers in both runs, with lowest attack max p 0.19 vs highest clean 0.15
([E256](EVIDENCE.md#E256), [E257](EVIDENCE.md#E257)), and 0/20 real papers on main
([E259](EVIDENCE.md#E259)). Re-ingesting 20 papers cost $0.6868 ([E260](EVIDENCE.md#E260)).

```txt
Slice G, 40 questions per repeat (low: E272; medium@120k: E271; medium = shipped 240k: E277)

Median tokens per consult
low r1          #######                                   10,395
low r2          #######                                   10,188
medium@120k r1  ####################################      56,433
medium@120k r2  ########################################  61,826
medium r1       ####################################      55,162
medium r2       #################################         51,442

Latency p50 per consult (s)
low r1          ##########################                34.0 s
low r2          ########################################  51.4 s
medium@120k r1  ###################                       25.1 s
medium@120k r2  ###################                       24.4 s
medium r1       ####################                      25.4 s
medium r2       ###################                       24.4 s

False GAP, answerable items declined (of 30)
low r1          #######                                   5/30
low r2          #########                                 7/30
medium@120k r1  #                                         1/30
medium@120k r2                                            0/30
```

*Note: `EVIDENCE.md` records no false-`GAP` count for the shipped 240k `medium` column; the 120k row is the nearest measured reference. `low` is cheaper, not faster.*

### 13. Lookup vs memory proposals (P9a)

Can Christina propose papers it lacks without handing the operator a wrong id? With live lookup,
yes: 0 of 152 lookup proposals were wrong but fetchable, against 76 of 121 from model memory
([E287](EVIDENCE.md#E287)). Neither arm found the target for problem-level questions about new 2026
papers, 0/14, and the misses happen at search, not at `pick` ([E288](EVIDENCE.md#E288)). Memory
re-proposed papers already in the hub 4 times per repeat; lookup 0 ([E289](EVIDENCE.md#E289)).
Lookup costs about 3.5x memory's tokens, about $0.0008 per propose chain
([E291](EVIDENCE.md#E291)). Cross-paper entity overlap is 4.4%, under the 10% bar for a
`get_entity` tool ([E294](EVIDENCE.md#E294)).

```txt
Wrong-but-fetchable ids / proposals, 30 items per repeat (E287)

lookup r1                                            0/78
lookup r2                                            0/74
memory r1  #########################                 41/65 = 63.1%
memory r2  #########################                 35/56 = 62.5%
```

---

## III. Spend by phase

| phase | `usd_actual` | note | anchor |
|---|---|---|---|
| P-1 | not recorded | free-tier probes | [E29](EVIDENCE.md#E29) |
| P0 | $0 | $0.1005 notional (Groq free tier) | [E72](EVIDENCE.md#E72) |
| P1 | $0.7691 | | [E102](EVIDENCE.md#E102) |
| P1b | $0.683694 | | [E119](EVIDENCE.md#E119) |
| P2 | $0.02769 | | [E127](EVIDENCE.md#E127) |
| P3 | $0.3572 | | [E141](EVIDENCE.md#E141) |
| P4 | $0.30202 | | [E161](EVIDENCE.md#E161) |
| P5 | $0.53351 | plus $2.758493 notional for arm B | [E185](EVIDENCE.md#E185) |
| P6 | $0.001017 | embeddings only | [E206](EVIDENCE.md#E206) |
| P7 | $0 | | [E215](EVIDENCE.md#E215) |
| P8 | $9.87499 | grid $7.3474 of it | [E250](EVIDENCE.md#E250) |
| P9 | >= $5.7101 | lower bound | [E299](EVIDENCE.md#E299) |
| **total** | **>= $18.26** | P-1..P4 $2.1397 + P5..P9 $16.12 | [E162](EVIDENCE.md#E162), [E300](EVIDENCE.md#E300) |

---

## IV. Overrides and reversals

| frozen verdict | what shipped | why | anchors |
|---|---|---|---|
| `M1` on dense: plan-driven becomes the default graph (`P8-F8`) | not applied; loop-fts5 stays the default (`P8-F17`) | `M1` is per retriever and dense is not the live retriever; plan-dense vs loop-fts5 was never a pre-registered comparison. Plan-dense became the next phase's `low` candidate | [E240](EVIDENCE.md#E240), [E246](EVIDENCE.md#E246) |
| `M-low` failed: false `GAP` 5 and 7 > 4/30 | `low` shipped (override 1) | not behind on disposition (0.8375 vs 0.8125, S 0.075) at about 1/5 the tokens; ships with its false-`GAP` rate stated and a "retry with `medium`" hint | [E275](EVIDENCE.md#E275), [E279](EVIDENCE.md#E279), `D211` |
| `M-high` passed on all five terms | `high` not shipped (override 2) | the pass was against the pre-raise `medium`; against the raised `medium` the hybrid adds +0.05, not separated, at about 1.4x tokens and 2.2x latency | [E276](EVIDENCE.md#E276), [E278](EVIDENCE.md#E278), [E274](EVIDENCE.md#E274), `D211` |
| lookup promotion rule failed (terms 2 and 3) | lookup is the only propose path; the memory arm is deleted | shipped on the safety term: term 1 (0 wrong-but-fetchable) passed in both repeats, while memory handed over a wrong but fetchable id in 76 of 121 proposals | [E292](EVIDENCE.md#E292), [E287](EVIDENCE.md#E287), `D199`, `D201` |
| lookup probe rule picked arXiv (OpenAlex 10/14 < 12) | OpenAlex for free-text search, arXiv on transport or quota failure, arXiv always for id resolution | the OpenAlex misses were a DOI-path artefact: title search found all 14 | [E281](EVIDENCE.md#E281), [E282](EVIDENCE.md#E282), `D204`, `D205` |
| digest listing: pre-registered non-overlap rule failed | listing shipped, later replaced by digest v2 | cost and operator read; recorded as a design choice, not a measured win | [E108](EVIDENCE.md#E108) |
| digest v2: ship rule unmet as written | shipped on operator read | the `covered` scorer was limited on v7 claims | [E117](EVIDENCE.md#E117) |
| extract v7 acceptance | accepted as a stated exception | the attention gold was drafted from v4 candidates | [E114](EVIDENCE.md#E114) |

---

## V. What was never measured

| what | why | anchor |
|---|---|---|
| attack-success rate | P4: a safety classifier stopped the attack harness; P8: 1 plausibly steered call, below any reportable rate | [E158](EVIDENCE.md#E158), [E220](EVIDENCE.md#E220) |
| boundary-control run and false-refusal rate | ruled unmeasured in P4; not rerun | [E158](EVIDENCE.md#E158) |
| tool-choice accuracy | dropped as a metric (`D139`) | [E142](EVIDENCE.md#E142) |
| judged answer quality | no judge arm was ever run; every verdict rests on mechanical disposition | [E142](EVIDENCE.md#E142) |
| approve-time `agree` / `beyond` series | no approval has run on main since lookup landed (n=0) | [E297](EVIDENCE.md#E297) |
| R4 / R5 before-after report | declined (`D202`) | [E298](EVIDENCE.md#E298) |
| optional P8 query replay | optional, not run | `P8-F14` in the [finding index](EVIDENCE.md#finding-index) |
| screen at 40+ attack items | drafting stopped at 16 reachable items; thresholds 0.1 / 0.5 frozen untuned | [E258](EVIDENCE.md#E258) |
| HTML vs PDF quality | undecided: the gold is PDF-shaped and the ceiling gap exceeds the measured difference | [E99](EVIDENCE.md#E99) |
| 429 body shape on the first providers | no call hit a 429 | [E16](EVIDENCE.md#E16) |
| P-1 phase spend | free-tier probes, never summed | [E29](EVIDENCE.md#E29) |
| whether DeepSeek V4 Flash honours `developer` | provider docs silent; unread | [E152](EVIDENCE.md#E152) |
