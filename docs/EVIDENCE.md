# Evidence Log

Every number the project published, one row each, frozen at the close of the build (code revision
`7d18bea`, 2026-10-04); rows after `E300` are later additions, appended, never renumbered. Other docs state a figure only by pointing at its `E` anchor here. The rows were
measured phase by phase; this file is the single sweep over what survived (`D31`). A number that a later
phase superseded keeps its row, marked `superseded by E#`, so the history of a figure stays visible.

## How to read a row

| column | meaning |
|---|---|
| `E` | stable anchor, cited from the other docs as `E#` |
| number, unit, n | the figure, its unit, and its denominator. No percentage appears without `n` |
| date, producer | when it was taken, and the script, command or person that produced it |
| provenance | `[measured]` read off a run; `[computed]` arithmetic over measured rows; `[read from source]` read from code, docs or a provider page; `[reasoned]` argued, not measured; `[estimate]` |
| source | the phase finding id the row came from (`P8-F10` = phase 8, finding 10); see the finding index at the end |
| verdict | `survived`, `superseded by E#`, or `absent because ...` (the number was planned and does not exist, with the reason) |

Mechanical metrics may gate a decision; LLM-judge metrics are report-only and never gate. Rows from a
judge say so.

## Conventions

* **Providers by phase.** P-1 and P0 ran on Groq's free tier (`gpt-oss-20b` cheap, `gpt-oss-120b` deep):
  `usd_actual` is 0 and `usd_notional` is priced at list. From P1 on, a paid Baseten key: `gpt-oss-120b`
  for extract, digest and synthesize; `DeepSeek-V4-Flash-0731` for summarize, plan, worker and judge.
  P8 added Claude Sonnet 5 through OpenRouter as a comparison arm, and P8/P9 used `typesafe/jev-1.13` as
  a report-only decision model.
* **Two costs, never pooled.** `usd_actual` is money billed. `usd_notional` is list price for calls that
  were not billed (free tier, subscription). Tokens are the primary unit for comparing runs; USD is
  derived.
* **Arm A / arm B** (P5). Arm A is Christina's own consult agent on Baseten open-weights models. Arm B is
  Claude Code with `claude-sonnet-5` driving Christina's granular MCP tools on the same hub. Arm B ran on a
  subscription, so its cost is notional only. Token counts are not comparable across the two arms (arm B
  counts whole Claude Code sessions, cache reads included).
* **"Not separated."** The pre-registered comparison rule (`D138`): a difference counts only if
  |delta| > S (the spread between repeats) and |delta| x n >= 2.
* **Strict disposition.** An answerable question answered with at least one valid citation, or a
  not-in-hub question declined.
* **Gold and blind.** Gold sets are operator-adjudicated claim sets (`eval/gold/`). Blind claims are
  claims the operator wrote from the paper without seeing the extractor's candidates.

## Spend

| scope | row |
|---|---|
| P-1 .. P4 total | E162 |
| P5 .. P9 total | E300 |
| P9 alone (lower bound) | E299 |
| **project total** | **>= $18.26 `usd_actual`** `[computed]` = $2.1397 (E162) + $16.12 (E300); a lower bound, since P-1/P0 re-runs and some P9 smoke runs were never summed. Arm B's $2.758 is notional only |

Spend excludes the Claude Code sessions that built the project, which are not metered per call.

## P-1: Which extractor, which provider, and do the libraries do what the design assumed?

pypdfium2 binds for PDF (pdfplumber scrambles two-column reading order), bs4+lxml for arXiv HTML with a
top-level-section filter, and a document-first dehyphenation rule fixes 100 of 101 real line breaks.
Groq won the provider probe on cheap+deep models, system role and rate-limit headers. LangGraph `Send`
fan-out, `AsyncSqliteSaver` cross-process resume, and arXiv HTML 404 detection all verified live.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E1"></a>E1 | 4 of 5 | papers with arXiv HTML | 5 corpus papers | 2026-09-14 | agent, abstract-page fetch | `[read from source]` | P-1-F2 | survived | Even the 2014 and 2017 papers have an arXiv HTML rendering; only the CIDR 2025 paper is PDF-only. |
| <a id="E2"></a>E2 | 0.15 / 0.60 (120b); 0.075 / 0.30 (20b) | USD per 1M tokens in/out | 2 Groq models | 2026-09-14 | agent, Groq docs | `[read from source]` | P-1-F3 | survived (Groq binding later replaced by Baseten, E73) | Groq list prices for the two gpt-oss models used at P0. |
| <a id="E3"></a>E3 | 1 of 3 | providers with a machine-readable price feed | 3 providers | 2026-09-14 | agent | `[read from source]` | P-1-F7 | survived | Only OpenRouter publishes prices as JSON; the rate card stays a hand-maintained, dated file. |
| <a id="E4"></a>E4 | pdfplumber rejected; 30-60x slower, glued tokens 13 / 20 | categorical; glue count | 2 PDFs | 2026-09-14 | `probe_extract.py` | `[measured]` | P-1-F8 | survived | pdfplumber interleaves the two columns line by line, so every anchor would point at scrambled text. |
| <a id="E5"></a>E5 | 16 / 85 | U+FFFE noncharacters at line-break hyphens | attention.pdf / palimpzest.pdf | 2026-09-14 | `probe_extract.py` | `[measured]` | P-1-F9 | survived | pypdfium2 emits an invalid codepoint where a word breaks across lines; pymupdf emits `- ` (14 / 80) instead. |
| <a id="E6"></a>E6 | 39 raw -> 23 kept (attention); 8 (palimpzest) | sections | 1 paper per extractor, 2 extractors | 2026-09-14 | `probe_extract.py` | `[measured]` | P-1-F10 | survived (splitting convention later changed, E39) | A numbered-heading regex alone matches table cells; requiring section numbers to advance by at most 1 fixes it, and both extractors agree on the same boundaries. |
| <a id="E7"></a>E7 | 9 of 29 | `<section>` elements that are top-level | 1 HTML paper | 2026-09-14 | `probe_extract.py` | `[measured]` | P-1-F11 | survived | LaTeXML nests subsections; without a top-level filter the fan-out would be 3x too wide and duplicate work. |
| <a id="E8"></a>E8 | +17% (47123 vs 40421) | chars, HTML over PDF | 1 paper | 2026-09-14 | `probe_extract.py` | `[measured]` | P-1-F12 | superseded by E98 (math kept once via `alttext`, D33) | Raw arXiv HTML emits each formula twice (rendered and LaTeX), paying for it twice in prompt tokens. |
| <a id="E9"></a>E9 | 9 vs 23 | sections, HTML vs PDF, same paper | 1 paper | 2026-09-14 | `probe_extract.py` | `[measured]` | P-1-F13 | survived | Format alone changed fan-out width 2.5x, so HTML-vs-PDF compares two shapes, not just two texts. |
| <a id="E10"></a>E10 | 10 .. 8244 | chars per section | 23 sections, 1 paper | 2026-09-14 | `probe_extract.py` | `[measured]` | P-1-F14, P-1-F31 | survived | The tiny section is a heading whose body is in subsections; the huge one is the conclusion swallowing references (headings found at char 30613 / 39690). |
| <a id="E11"></a>E11 | floor 500 / ceiling 6000 | chars per section | 2 papers | 2026-09-14 | agent | `[reasoned]` | P-1-F15 | survived | Starting clamp values from the observed distribution, not a measured optimum. |
| <a id="E12"></a>E12 | 56 models; system role honored; native `json_schema` | categorical | 1 key | 2026-09-15 | `probe_providers.py` | `[measured]` | P-1-F16 | survived | Google's OpenAI-compatible endpoint works, so one adapter covers all three providers. |
| <a id="E13"></a>E13 | ~95% (total 136 vs prompt+completion 7) | tokens under-reported | 1 call, reproduced | 2026-09-15 | `probe_providers.py` | `[measured]` | P-1-F17, P-1-F18 | survived (reconfirmed E50) | Gemini thinking models hide reasoning tokens in `total_tokens` only, so the seam must take the provider total, never prompt+completion. |
| <a id="E14"></a>E14 | 503 on 4/4 (3.7-flash); 503 on every structured call (3.6-flash, flash-latest) | HTTP status | 8 calls, 1 key, 1 day | 2026-09-15 | `probe_providers.py` | `[measured]` | P-1-F19 | superseded by E51 (4 of 6 Gemini models served structured output on 2026-09-15 retest) | A 503 is availability, not capability; recorded as unmeasured, not unsupported. |
| <a id="E15"></a>E15 | 1 of 3 | providers returning `x-ratelimit-*` headers | 3 providers | 2026-09-15 | `probe_providers.py` | `[measured]` | P-1-F20 | survived | Only Groq says where you stand; for the others the only signal is the 429 itself, so a local sliding window is required. |
| <a id="E16"></a>E16 | 0 of ~20 | calls that returned 429 | ~20 calls | 2026-09-15 | `probe_providers.py` | `[measured]` (absence) | P-1-F21 | absent because no call hit a 429; P1 sweep also saw 0 (E91) | The 429 body shape and `retry-after` presence were not observed in this phase. |
| <a id="E17"></a>E17 | HTTP 403, code 1010 | status | 1 probe | 2026-09-15 | `probe_providers.py` | `[measured]` | P-1-F22 | survived | Groq's Cloudflare edge rejects urllib's default User-Agent; it looks like an auth failure and is not. |
| <a id="E18"></a>E18 | 186 of 200 | reasoning tokens drawn from `max_tokens` | 1 call | 2026-09-15 | `probe_providers.py` | `[measured]` | P-1-F23 | survived | A reasoning model spends the output budget on thinking and truncates silently when the ceiling is sized for the answer. |
| <a id="E19"></a>E19 | 2 of 2 | schema-valid but factually wrong answers | 2 calls | 2026-09-15 | `probe_providers.py` | `[measured]` | P-1-F24 | survived | Structured output checks shape, not truth (both models returned France's population for Paris). |
| <a id="E20"></a>E20 | canary returned; denial has `is_error=false` | categorical | 2 runs | 2026-09-15 | `claude -p --mcp-config` | `[measured]` | P-1-F25, P-1-F26 | survived | Claude Code's headless mode attaches a stdio MCP server; a blocked tool call is a structured denial, not an error, so a harness must read `permission_denials`. |
| <a id="E21"></a>E21 | $0.26 | USD for a 2-turn Claude Code call | 1 run | 2026-09-15 | `claude -p` JSON output | `[measured]` | P-1-F27 | survived (reaffirmed by P5 as O7) | Christina's arm and the Claude Code arm run different models on different accounts: comparable on outcomes and trajectories, not on USD or tokens. |
| <a id="E22"></a>E22 | 100 of 101 (99%); document evidence alone 70 of 101 (69%) | line breaks resolved correctly | 101 breaks, 2 papers | 2026-09-15 | agent, rule replay | `[measured]` | P-1-F28, P-1-F29 | survived | Dehyphenation: ask the document first, then a wordlist; the one error is an author name in a reference list. |
| <a id="E23"></a>E23 | 142 of 142 | `<math>` elements carrying LaTeX `alttext` | 1 paper | 2026-09-15 | agent | `[measured]` | P-1-F30 | superseded by E98 (85/85 on a second paper) | Every formula in arXiv HTML carries its LaTeX source as an attribute. |
| <a id="E24"></a>E24 | `Send` fan-out `{results: [10,20,30]}` from 3 items | categorical | 1 run | 2026-09-21 | `verify_langgraph.py` | `[measured]` | P-1-F32 | survived | LangGraph's `Send` dispatches one worker per item and an `operator.add` reducer merges the results. |
| <a id="E25"></a>E25 | checkpoint read back by a fresh instance | categorical | 2 instances, same path | 2026-09-21 | `verify_langgraph.py` | `[measured]` | P-1-F33 | survived | `AsyncSqliteSaver` takes any file path and resumes a thread across instances; the sync saver is not async-capable. |
| <a id="E26"></a>E26 | 404 (~8 kB) vs 200 (86-790 kB) | HTTP status | 17 arXiv ids | 2026-09-21 | `probe_arxiv.py`, `probe_arxiv2.py` | `[measured]` | P-1-F34 | survived | A missing arXiv HTML rendering is detectable from the status code alone; Content-Type does not discriminate. |
| <a id="E27"></a>E27 | e-print 302 -> `/src/`; 1 `ltx_ERROR` on 1 of 4 papers | categorical; count | 7 ids x 3 patterns; 4 papers | 2026-09-21 | `probe_arxiv.py` | `[measured]` | P-1-F35 | survived | The source URL redirects and must be followed; a partial HTML conversion is invisible to the status code. |
| <a id="E28"></a>E28 | Groq free tier 1000 rpd / 8000 TPM | requests/day, tokens/min | live headers | 2026-09-15 | `probe_providers.py` | `[measured]` | C2 sign-off (no F id) | survived as a Groq fact; binding superseded by E73 | 8000 TPM made a meaningful concurrency sweep impossible on Groq, which drove the P1 provider change. |
| <a id="E29"></a>E29 | not recorded | USD, phase spend | - | 2026-09-15 | - | - | P-1 C4 sign-off, P-1-F27 | absent because the probes ran on free-tier keys and no phase spend was summed; the $0.26 Claude Code call (E21) was billed to the operator's own account, not the project | Phase spend never recorded. |

## P0: Can one paper become a fully anchored, versioned hub record, and does the budget lease deny?

Yes. SQLite refuses every unanchored row by constraint, version ids reproduce across processes, the
budget lease trips cleanly before a paid key binds, and five papers were ingested on Groq for
$0.10 notional ($0 actual). Blind recall was 24 of 55 claims (44%) with two named defects (abstract
never sent, per-section cap). Several provider and SQLite surprises are recorded as rules.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E30"></a>E30 | ASC is best-first; weights silently accepted at any arity | categorical | 6-row index, 7 weight forms | 2026-09-15 | scratch `q1.py`..`q4.py` | `[measured]` + `[read from source]` | P0-F1, P0-F2 | survived | FTS5 bm25 is negative-is-better; wrong weight lists mis-rank without error, so no weights and no score threshold are used. |
| <a id="E31"></a>E31 | 11 of 18 raised, 5 of 18 silently changed meaning | inputs | 18 ordinary or hostile queries | 2026-09-15 | scratch scripts | `[measured]` | P0-F3 | survived | An FTS5 query string is an expression; SQL parameter binding does not protect it. Per-token quoting parsed all 18 cleanly. |
| <a id="E32"></a>E32 | triggers fire once per cascaded row under every pragma setting | categorical | 2 children, 3 settings | 2026-09-15 | scratch scripts | `[measured]` + `[read from source]` | P0-F4 | survived | Cascade deletes fire triggers, so the search index is trigger-maintained and cannot go stale. |
| <a id="E33"></a>E33 | DEFERRED read-then-write fails at 0.000 s; IMMEDIATE waits 0.530 s and succeeds | seconds | 4 scenarios | 2026-09-15 | scratch scripts | `[measured]` | P0-F5 | survived | `busy_timeout` cannot save a read-then-write deferred transaction; `persist` issues `BEGIN IMMEDIATE`. |
| <a id="E34"></a>E34 | 10 of 10 refused by SQLite; 0 Python stand-ins | insert attempts | 10 | 2026-09-15 | `pytest` (72 passed) | `[measured]` | P0-F6 | survived | Every path to an unanchored or malformed spine row is blocked by a schema constraint, not by application code. |
| <a id="E35"></a>E35 | byte-identical | `prompt_set_version` | 2 processes, 2 hash seeds | 2026-09-15 | `pytest` | `[measured]` | P0-F7 | survived | The prompt-set hash does not depend on Python's hash seed. |
| <a id="E36"></a>E36 | 5 of 5 import boundaries hold | boundaries | 23 source files | 2026-09-15 | `pytest` (ast-parsed) | `[measured]` | P0-F8 | survived | Only the mediation layer reaches providers; only the provider adapter builds an HTTP client. |
| <a id="E37"></a>E37 | `usd_notional` None, unpriced 1, `usd_actual` 0.0 | categorical | 1 run, 3 steps | 2026-09-15 | `pytest`, real hub file | `[measured]` | P0-F9 | survived | One unpriced call poisons the notional total; a free call is a real zero and does not. |
| <a id="E38"></a>E38 | 6 steps in fixed order, 3 unbuilt and phase-marked | count | 1 function | 2026-09-15 | code read + test | `[measured]` | P0-F10 | survived (all six live by P3, E131) | The single `decide()` chokepoint existed from P0 with its missing checks labelled. |
| <a id="E39"></a>E39 | 7 (top-level run) vs 23 (monotonic incl. subsections) | sections | 1 paper | 2026-09-15 | `christina ingest --dry-run` | `[measured]` | P0-F12, P0-F13, P0-F14 | superseded by E63 and E79 (front matter adds one section per paper) | P0 split top-level sections only, to match the HTML path; two splitter bugs found in the dry run were fixed. |
| <a id="E40"></a>E40 | 5 allow, 1 `deny:budget:tokens`, 4 `deny:budget`; run and paper `partial` | steps | 1 forced run, 10 steps | 2026-09-15 | `christina ingest --dry-run --max-tokens 8000` | `[measured]` | P0-F15 | superseded by E41 (same result under the compiled graph) | First budget-trip demonstration, on the pre-graph linear runner. |
| <a id="E41"></a>E41 | 5 allow, 1 `deny:budget:tokens`, 4 `deny:budget`; 5 of 5 denials with `prompt_tokens=None`; `verify_hub` clean | steps | 1 forced run, 10 steps | 2026-09-15 | `christina ingest --dry-run --max-tokens 8000` | `[measured]` | P0-F21, P0-F22 | survived | The budget lease denies before the provider is called and the run ends `partial` with completed work persisted, proven before any paid key. |
| <a id="E42"></a>E42 | 10 spans, 14 claims, 7 prose, 0 rejects of 14 | rows | 1 paper, fake adapter | 2026-09-15 | `christina ingest --dry-run` | `[measured]` | P0-F16 | survived (dry-run only) | The full ingest path lands an anchored record on a fake model. |
| <a id="E43"></a>E43 | `langgraph` 1.2.11; async nodes need `ainvoke`; result is a dict | categorical | 1 probe | 2026-09-15 | agent probe | `[measured]` | P0-F17, P0-F18, P0-F19, P0-F20, P0-F11 | survived | LangGraph surface verified; a node must return its state or the change is lost; sync nodes run off-thread and break SQLite. 11 nodes, 1 conditional edge. |
| <a id="E44"></a>E44 | HTTP 400 | status | 1 call | 2026-09-15 | first live Groq call | `[measured]` | P0-F23 | survived (Groq-specific, see E74) | Groq's strict mode rejects a schema without `additionalProperties:false` on every object. |
| <a id="E45"></a>E45 | fails at 512; 1138 completion tokens at 2048 for a 2-sentence input | tokens | 2 calls | 2026-09-15 | live Groq calls | `[measured]` | P0-F24, P0-F33 | survived | Reasoning dominates completion tokens; an output ceiling sized for the answer fails closed with an empty generation. |
| <a id="E46"></a>E46 | 554 + 1138 tokens, $0.00038 notional, $0 actual, 2057 ms | tokens / USD / ms | 1 call | 2026-09-15 | live Groq call | `[measured]` | P0-F25 | survived | First end-to-end live extract call, native structured output. |
| <a id="E47"></a>E47 | 415,787 entries | wordlist entries | 1 list | 2026-09-15 | agent | `[measured]` | P0-F26 | survived | Public-domain wordlist vendored and versioned inside `extractor_version`. |
| <a id="E48"></a>E48 | 0/5 -> 5/5 key concepts; 5 -> 22 claims (120b) | concepts / claims | 1 section, 4 model arms | 2026-09-15 | agent, prompt v1 vs v2 | `[measured]` | P0-F29 | survived | Prompt v2 mattered more than any model choice: the 120B was prompt-limited, not capability-limited. Overhead ~120 -> ~753 tokens per call. |
| <a id="E49"></a>E49 | 22 claims / 7313 tokens at 8k TPM vs 9 claims / 3355 tokens at 250k TPM | claims / tokens | 1 section | 2026-09-15 | agent | `[measured]` | P0-F32 | survived | Quality and throughput pointed at different models on free tiers; no single binding won both. |
| <a id="E50"></a>E50 | 393-658 hidden (Flash), 0 (Flash-Lite) | reasoning tokens | 4 models | 2026-09-15 | agent | `[measured]` | P0-F31 | survived | Reconfirms E13: Gemini Flash under-reports tokens by an order of magnitude; Flash-Lite does not. |
| <a id="E51"></a>E51 | 4 of 6 | Gemini models serving strict structured output | 6 models, 1 call each | 2026-09-15 | agent | `[measured]` | P0-F30 | survived | The P-1 503 pattern did not reproduce: availability, not capability. |
| <a id="E52"></a>E52 | 200,000 | tokens/day cap (Groq 120b), absent from headers | 1 429 body, 3 runs | 2026-09-16 | live 429 body | `[measured]` | P0-F42, P0-F43 | survived (Groq binding) | A hidden daily cap fits about 3-4 full papers a day; a 429 naming a wait over 60 s is now treated as quota exhausted, not retried. |
| <a id="E53"></a>E53 | `prompt + max_tokens` charged, not tokens used | categorical | 1 429 body | 2026-09-16 | live 429 body | `[measured]` | P0-F39 | survived as a Groq fact; Baseten bills actual usage (E76) | Groq's per-minute window reserves the output ceiling, so the local limiter must too on that provider. |
| <a id="E54"></a>E54 | 15 of 34 | sections lost to held holes before 429 retry | 34 sections | 2026-09-16 | corpus pass | `[measured]` | P0-F40 | superseded by E91 (0 held sections after retry and resume) | Without 429 retry, nearly half a corpus pass was lost. |
| <a id="E55"></a>E55 | 6 of 33 | `unresolvable_span` rejects that were false (edge punctuation) | 33 rejects, 4 papers | 2026-09-16 | stored-payload replay | `[measured]` | P0-F41, P0-F35 | survived (fixed) | Validation re-checked quotes without the edge-punctuation trim the locator uses; fixed. |
| <a id="E56"></a>E56 | 4 stale `running` rows | runs | 4 | 2026-09-16 | hub query | `[measured]` | P0-F44 | survived (fixed) | An interrupt left runs marked `running` because the status variable was bound inside `try`. |
| <a id="E57"></a>E57 | 0 rows, 0 tokens, row counts identical | rows / tokens | 1 repeat ingest | 2026-09-16 | `christina ingest` on a committed paper | `[measured]` | P0-F46 | survived | Re-ingesting a committed paper is a no-op: idempotency by file hash. |
| <a id="E58"></a>E58 | 7 of 10 | rejects caused by one character class (U+2011) | 10 rejects, 1 paper | 2026-09-16 | hand read | `[measured]` | P0-F47 | survived (fixed by hyphen fold) | The model sometimes writes a non-breaking hyphen where the PDF has ASCII `-`; a false reject, not a paraphrase. |
| <a id="E59"></a>E59 | 0 keystone failures / 35 spans; 0 dangling ids / 351 rows; 0 empty `checks_applied` / 207 steps | failures | whole hub | 2026-09-16 | SQL + `verify_hub` | `[measured]` | P0-F48 | survived | Mechanical verify of the hub of record: every span slices its document text exactly. |
| <a id="E60"></a>E60 | 141 of 169 | claim quotes not byte-identical to a span slice | 169 claims | 2026-09-16 | SQL | `[measured]` | P0-F48 | superseded by E159 (466 of 486 on the later hub, by class) | Differences are whitespace and edge punctuation only; a citation resolves to the span, normalized. |
| <a id="E61"></a>E61 | 219 proposed -> 0 rejects (before); 128 proposed, 6 rejected, 54/54 verbatim (after) | rows | 1 paper | 2026-09-15 | agent, `D41` record | `[measured]` | P0-F34 | survived | Anchors used to be assigned, so the reject rate could not fail; deriving the anchor from the quote made the metric real. |
| <a id="E62"></a>E62 | 1156 | chars of running headers stripped (palimpzest) | 5 papers | 2026-09-15 | agent, `D40` record | `[measured]` | P0-F36 | survived | Page headers spliced into sentences made correct quotes unlocatable; stripped before assembly, other four papers unchanged. |
| <a id="E63"></a>E63 | 2 of 5 papers' boundaries moved | papers | 5 | 2026-09-17 | split replay | `[measured]` | P0-F51 | survived | Figure tick labels were matched as numbered headings; number and title must now share a line (parse rules v3). |
| <a id="E64"></a>E64 | 29 of 36 anchor; 37 pages -> 16 kept (64% of chars) | claims; pages | 36 blind claims, 1 paper | 2026-09-17 | parse only | `[measured]` | P0-F50 | survived | The references cut keeps the body and acknowledgements and drops appendices on this paper. |
| <a id="E65"></a>E65 | 66 claims (55 blind, 11 missed), 14 merge groups, 3 dedupe clusters | claims | 1 paper | 2026-09-17 | agent format + operator | `[measured]` | P0-F52 | survived (frozen as g1, later relabelled g2) | Gold for the blind paper; restated headlines are the dominant duplication problem. |
| <a id="E66"></a>E66 | 115 of 115 anchor (49 + 66) | gold claims | 2 papers | 2026-09-17 | freeze check | `[measured]` | P0-F54 | survived (g1 short of the planned 3 papers) | Gold set g1 frozen at two papers instead of three; the shortfall is named debt. |
| <a id="E67"></a>E67 | 2 of 12 | rejects that were false (math-italic letters) | 12 rejects, 1 paper | 2026-09-18 | hand read | `[measured]` | P0-F56 | superseded by E79 (NFKC fold recovers both) | The model also silently fixes source typos (3 of 12), which verbatim anchoring correctly refuses. |
| <a id="E68"></a>E68 | 24 / 55 (44%) found; 12 / 55 exact; 17 / 29 (59%) idea units | blind gold claims | 55 blind claims, 1 paper | 2026-09-18 | `eval/score_recall.py` | `[measured]` | P0-F57 | superseded by E93 (pr4 / 8000 distribution, n=11) | P0 blind recall baseline; abstract never sent (1388-2857 chars lost per paper) and an 8-per-section cap cost recall. |
| <a id="E69"></a>E69 | 27 / 49 (55%) | adjudicated gold claims found | 49, 1 paper | 2026-09-18 | `eval/score_recall.py` | `[measured]` | C9 (P0-F54 gold) | superseded by E114 | Adjudicated-set recall 11 points above blind, on different papers: bounds adjudication bias, does not measure it. |
| <a id="E70"></a>E70 | 38 rejects of >= 557 proposed; 0 `schema_invalid`; 10 false (code, fixed) | rows | 5 papers | 2026-09-18 | run records | `[measured]` | C8 (P0-F47, P0-F49, P0-F55, P0-F56) | survived | Every reject read by hand; rejects are model and parse causes, not the extractor binding. |
| <a id="E71"></a>E71 | $0.1005 notional, $0 actual; 312,090 tokens; 2814 s | USD / tokens / seconds | 5 papers | 2026-09-18 | run records | `[measured]` | C8 corpus table | superseded by E101 and E118 | P0 corpus of record on Groq free tier: 370-852 s per paper sequential at 8k TPM. |
| <a id="E72"></a>E72 | $0 actual; $0.1005 notional (corpus of record: agentic-reasoning 0.0170, palimpzest 0.0196, attention 0.0203, seq2seq 0.0143, test-time-compute 0.0293) | USD, phase spend | 5 corpus-of-record runs | 2026-09-18 | run records, C8 table | `[measured]` | C8 corpus table | survived (partial: notional of earlier re-runs and prompt-tuning calls not summed in findings) | Groq free tier made every actual cost zero. Cross-check, not a findings figure: the pre-P1 hub backup's `run` table sums $0.23513 notional over 23 runs (`sqlite3 -readonly`). |

## P1: What does concurrency buy, does resume pay twice, and does HTML beat PDF?

Concurrency cut wall-clock 2.9x at 4 workers and nothing beyond, because 15 rpm caps throughput. A
resume first re-paid for the whole paper (a LangGraph pending-writes defect); after the fix it re-ran
only incomplete sections, 10 steps instead of 16, with 0 tokens for finished ones. HTML vs PDF stayed
undecided: the gold was PDF-shaped and the ceiling gap exceeded the measured difference.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E73"></a>E73 | 17 models; `gpt-oss-20b` HTTP 404 | models | 1 catalogue | 2026-09-20 | `probe_baseten.py` | `[measured]` | P1-F1 | survived | Baseten's shared API has no 20B model, so the cheap tier moved to DeepSeek V4 Flash. |
| <a id="E74"></a>E74 | HTTP 200 for an underspecified schema; items returned as bare strings | categorical | 2 calls | 2026-09-20 | `probe_baseten.py` | `[measured]` | P1-F2 | survived | The strict-schema guard seen on Groq is provider-specific; on Baseten only the pydantic parse catches a loose schema. |
| <a id="E75"></a>E75 | 15 rpm / 100k tpm (120b); 120 rpm / 500k tpm (Flash) | limits | 4 calls | 2026-09-20 | `probe_baseten_limits.py` | `[measured]` | P1-F3 | survived (remaining-requests reading superseded by E76) | Rate-limit windows are per model, not per account; `retry-after` absent on every response. |
| <a id="E76"></a>E76 | 8 calls reserving ~160k succeeded in a 100k window; 1038 tokens used | tokens | 8-call burst | 2026-09-20 | `probe_baseten_window.py` | `[measured]` | P1-F8 | survived | Baseten bills actual usage, not the reservation; settling this bought back concurrency arm 4. |
| <a id="E77"></a>E77 | 15.7 s and 18.7 s vs Groq median 56.7 s (n=117) | seconds per extract call | 2 calls vs 117 | 2026-09-20 | probe + P0 `run_step` | `[measured]` | P1-F4 | survived (the "20x" heading estimate superseded by this measured ~3x) | A faster provider hits per-minute caps at lower concurrency; C_eff predicted ~4. |
| <a id="E78"></a>E78 | 3800 vs 5000 (cap) | completion tokens, identical request | 2 calls | 2026-09-20 | `probe_baseten_limits.py` | `[measured]` | P1-F5 | survived | Temperature 0 is not deterministic on this provider: a 32% output-length spread, so output ceiling raised 5000 -> 8000. |
| <a id="E79"></a>E79 | 2 of 26 recovered, 0 lost | stored rejects re-anchored by NFKC | 26 rejects | 2026-09-20 | zero-token replay | `[measured]` | P1-F6 | survived | Unicode compatibility folding fixes exactly the math-italic false rejects and breaks nothing (parse rules v4, front matter added). |
| <a id="E80"></a>E80 | 0 exact / 54 found of 55 when scored by page span | blind gold claims | 55 | 2026-09-20 | `eval/score_recall.py` | `[measured]` | P1-F7 | survived | Page-sized spans make position scoring collapse; claims now store their own character extent. |
| <a id="E81"></a>E81 | 250 / 70 / 182 re-anchored, 0 NULL | claims / methods / mentions | 502 rows | 2026-09-20 | `migrate_p1.py` dry run | `[measured]` | P1-F7 | survived | Every stored row's extent back-filled, because only located quotes ever entered the spine. |
| <a id="E82"></a>E82 | blind found 20/55 (v5b) vs 22/55 (matched v4 control); $0.1177 | claims; USD | 4 runs | 2026-09-20 | `eval/score_recall.py` | `[measured]` | P1-F9 | superseded by E114 (extract v7 frozen) | Prompt v5/v5b rejected against a pre-registered gate; both deltas sit inside run-to-run variance. |
| <a id="E83"></a>E83 | 10 of 10 shuffled orders, 0 diffs; 4 arms byte-identical (fake) | runs | 10; 4 | 2026-09-21 | `pytest`, `eval/sweep.py --dry-run` | `[measured]` | P1-F10, P1-F11 | survived | The reduce is order-invariant; on a fake model concurrency does not change the answer. |
| <a id="E84"></a>E84 | 3 allow of 10 racing workers; resume made 2 calls for 1 held section | workers; calls | 10; 1 pair | 2026-09-21 | `pytest` | `[measured]` | P1-F12, P1-F13, P1-F14, P1-F15 | survived | Budget check-and-reserve is atomic under concurrency; a cancelled call settles at its reservation. |
| <a id="E85"></a>E85 | resume ran 16 steps, $0.01569 (same as cold); 0 of 8 results in checkpoint | steps / USD | 1 interrupted run | 2026-09-21 | live run `558b987c` -> `787dbeb7` | `[measured]` | P1-F16, P1-F18 | superseded by E86 (fix) | Defect found live: completed fan-out workers sat in pending writes, and re-entering with input discarded them. |
| <a id="E86"></a>E86 | 10 steps vs 16 cold; 0 tokens for 3 finished sections; 23.2 s vs 40-45 s; $0.00833 | steps / tokens / s / USD | 1 interrupted run | 2026-09-21 | live run `a387aea2` -> `94db064a` | `[measured]` | P1-F17 | survived | Resume after fix: only the 5 incomplete sections were paid for, 2 calls each. |
| <a id="E87"></a>E87 | 0 steps, 0 tokens, 0 duplicate rows, 0.5 s | post-commit resume | 1 run | 2026-09-21 | live run `3b4f021c` | `[measured]` | P1-F21 | survived | A crash after commit resumes as a no-op. |
| <a id="E88"></a>E88 | 2 runs left `running` | runs | 2 | 2026-09-21 | hub query | `[measured]` | P1-F19 | survived (open debt at P1; serve fixed in E123) | Python's default SIGTERM skips the `finally` that closes the run row. |
| <a id="E89"></a>E89 | 39894 / 37681 / 38877 (5.6% range); claims 47 / 45 / 41 | deep tokens | 3 identical runs | 2026-09-21 | live runs | `[measured]` | P1-F20 | survived | Token spread at temperature 0: a between-arm difference smaller than this is not a difference. |
| <a id="E90"></a>E90 | arm 1: 218.2-227.1 s; 2: 113.7-121.7; 4: 73.5-81.0; 8: 76.1-79.0 | seconds per 16-section paper | 11 runs (n=3, arm 2 n=2) | 2026-09-21 | `eval/sweep.py` | `[measured]` | P1-F22 | survived | Concurrency buys 2.9x to 4 workers and nothing after: the 15 rpm cap, as predicted. |
| <a id="E91"></a>E91 | 0 429s, 0 held sections | 429s | 12 runs | 2026-09-21 | `eval/sweep.py` | `[measured]` | P1-F23 | survived | Arm 8 is not refused, it is paced to arm 4's throughput by the local limiter. |
| <a id="E92"></a>E92 | no between-arm token difference beyond within-arm range (74.1k-80.3k deep) | deep tokens | 11 runs | 2026-09-21 | `eval/sweep.py` | `[measured]` | P1-F24 | survived | No reduce or ordering defect signal in tokens. |
| <a id="E93"></a>E93 | blind found 18-22 / 55; idea clusters 14-17 / 29; exact 7-17 | gold claims | 11 runs | 2026-09-21 | `eval/score_recall.py --adjudication blind` | `[measured]` | P1-F25 | survived (per-arm reading unexplained) | Run-to-run recall spread at temperature 0; a 2-claim difference is not a signal. Below P0's single 24, unresolved whether config or draw. |
| <a id="E94"></a>E94 | 1 of 12 runs killed by an unwrapped socket timeout | runs | 12 | 2026-09-21 | `eval/sweep.py` | `[measured]` | P1-F26 | survived (fixed) | urllib does not wrap a mid-body read timeout, so it escaped the provider seam; now mapped to a held section. |
| <a id="E95"></a>E95 | $0.31182 sweep; $0.0678 resume work ($0.0429 wasted by a harness signalling mistake) | USD | 12 runs; 6 runs | 2026-09-21 | run records | `[measured]` | P1-F16..F26 (B3, B4 blocks) | survived | Cost of the concurrency and resume measurements. |
| <a id="E96"></a>E96 | 7 of 21 sections, 30498 chars (36.3%) | references/appendix surviving on HTML | 1 paper | 2026-09-22 | `eval/sweep.py` run | `[measured]` | P1-F27 | survived (fixed, parse rules v5) | The references cut never ran on HTML because LaTeXML puts the heading inline. |
| <a id="E97"></a>E97 | abstract missing on HTML path | sections | 1 paper | 2026-09-22 | run | `[measured]` | P1-F28 | survived (fixed) | LaTeXML puts the abstract outside top-level sections, so the filter dropped it. |
| <a id="E98"></a>E98 | 85 of 85 (paper 2); 142/142 (paper 1) | `<math>` elements with `alttext` | 2 papers | 2026-09-22 | parse | `[measured]` | P1-F29 | survived | LaTeX alttext coverage is 100% across two HTML papers. |
| <a id="E99"></a>E99 | HTML 19-20 vs PDF 21-24 / 55 raw; HTML 44.2-46.5% vs PDF 38.2-43.6% ceiling-normalised | blind gold claims | 3 runs per format | 2026-09-22 | `eval/sweep.py`, `eval/score_recall.py` | `[measured]` raw, `[computed]` normalised | P1-F30, P1-F31 | survived as "undecided" (D22 not settled) | PDF wins raw, HTML wins once corrected for its 43-claim ceiling; the format question stays open. $0.17623. |
| <a id="E100"></a>E100 | 0% vs 33% | blind claims containing math characters, HTML-anchorable vs not | 43 vs 12 | 2026-09-22 | agent | `[measured]` | P1-F32 | survived | The gold carries PDF's math rendering; math explains 4 of the 12 claims HTML cannot anchor. |
| <a id="E101"></a>E101 | 250 -> 293 claims; 5 of 5 complete, 0 held; $0.09555 | claims / USD | 5 papers | 2026-09-22 | `christina ingest --replace` | `[measured]` | P1 exit (no F id) | superseded by E118 | Corpus re-ingest on parse rules v5; the long-open held section on test-time-compute closed; ~$0.015-0.028 per paper extract only. |
| <a id="E102"></a>E102 | $0.7691 actual = notional (C2 $0.1177, B3 resume $0.0678, B4 sweep $0.31182, B5 HTML vs PDF $0.17623, exit re-ingest $0.09555); probes ~$0.01-0.02 extra | USD, phase spend | all P1 runs | 2026-09-22 | sum of findings rows | `[computed]`; probes `[estimate]` | P1-F9, P1-F16..F26, P1-F30, P1 exit | survived | Baseten paid key; the three provider probes were recorded only as "under $0.01", "~$0.005" and "cents". |

## P1b: Can a consolidation layer above the verbatim claims convey a paper, and at what cost?

Yes, after three iterations. A mechanical tier finds nothing on this corpus; an LLM listing and then a
role-structured digest were tried. Digest v2 on extract v7 shipped by operator read: 78 findings over
393 claims for $0.164 across five papers (extract plus digest), every committed finding checked for
support, numbers and drift. Two failed runs recorded as "complete" were found and fixed.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E103"></a>E103 | rejects sha-equal; spine diff 0 over 5 papers | categorical | 1 trial + 1 real migration | 2026-09-22 | `open_hub` migration `004` | `[measured]` | P1b-F1, P1b-F4 | survived | Schema migration preserved every row byte for byte. |
| <a id="E104"></a>E104 | 0 clusters; 0 of 5 "4x" restatements caught | clusters | 2 papers (84, 64 claims) | 2026-09-22 | `tier1_clusters()`, tests | `[measured]` | P1b-F2, P1b-F3 | survived | Near-verbatim duplicates are already removed by the reduce; what remains is reworded. |
| <a id="E105"></a>E105 | 5876 deep tokens, $0.0016 (~11% of extraction) | tokens / USD | 1 run | 2026-09-22 | `christina consolidate --kind eval` | `[measured]` | P1b-F5 | superseded by E106 | First listing smoke; 2 of 5 dedupes dropped a member's number, which the number check cannot see. |
| <a id="E106"></a>E106 | 16,284 tokens, $0.0050; 36 of 47 claims covered | tokens / USD / claims | 1 run | 2026-09-22 | `christina consolidate` | `[measured]` | P1b-F6 | survived (listing arm later replaced by digest) | Fix routed lossy dedupes to merges; coverage doubled. |
| <a id="E107"></a>E107 | 12.8k-23.1k deep tokens, $0.0038-0.0072 per paper; total $0.031160 | tokens / USD | 12 runs | 2026-09-22 | `eval/consolidate_harness.py` (`b4-sweep.json`) | `[measured]` | P1b-F7 | survived | Consolidation costs 17-26% of extraction; ~1.4x token spread on a fixed claim set. |
| <a id="E108"></a>E108 | merge labels 8 of 9 reachable (palimpzest), 0 of 6 (ttc); tier-1 0 findings 12/12 | label recoveries | n=3 per arm per paper | 2026-09-22 | `eval/cluster_score.py` | `[measured]` | P1b-F8 | survived | Pre-registered non-overlap rule failed; listing shipped on cost and operator read, a design choice not a measured win. |
| <a id="E109"></a>E109 | 62 findings, 190 of 293 claims (65%), $0.0274; 3 `number_not_in_support` blocked | findings / claims / USD | 5 papers | 2026-09-23 | `christina consolidate --kind ingest` | `[measured]` | P1b-F9 | superseded by E118 | First finding layer on the hub of record; 61 of 62 merges. |
| <a id="E110"></a>E110 | old layer covered 6-9 / 10, 4-8 / 9, 7 / 10 ideas | gold ideas | 3 papers, n=3 | 2026-09-23 | `eval/cluster_score.py` | `[measured]` | P1b-F10 | survived as baseline | Labels frozen in digest shape (ttc g2, palimpzest g3, attention g2). |
| <a id="E111"></a>E111 | "8,000" split into {8, 000} | categorical | 1 run | 2026-09-23 | consolidate smoke | `[measured]` | P1b-F11, P1b-F12 | survived (fixed, rules cr4) | A comma-grouped number made the number check reject the paper's headline results finding. |
| <a id="E112"></a>E112 | digest v1: read yes / yes / no; 2-4 of 4-5 findings conflated; $0.034035 | operator read; findings | 3 papers, n=3 | 2026-09-23 | operator + `eval/cluster_score.py` | `[measured]` | P1b-F13, P1b-F14 | superseded by E117 | Digest v1 covered ideas by sweeping most claims into a few conflated findings; attention lost its Q-K-V mechanism. |
| <a id="E113"></a>E113 | v5p: gold matched 24 vs 32, 21 vs 25, 21 vs 36 (vs v4) | gold claims matched | 3 papers | 2026-09-23 | `eval/extract_acceptance.py` | `[measured]` | P1b-F15, P1b-F16 | superseded by E114 | Extract v5p reached the mechanism sentence but lost multi-head, positional and results ideas; rejected. |
| <a id="E114"></a>E114 | v7: reachable ideas 10/10, 11/11, 11/11; gold matched 30/66, 30/49, 32/47; unresolvable 15.5% / 2.3% / 7.1% | ideas; claims; rate | 3 papers, n=1 | 2026-09-23 | `eval/extract_acceptance.py` (`d92-extract-v7.json`) | `[measured]` | P1b-F17 | superseded by E148 (extract v8 under `developer`) | Extract v7 accepted as a stated exception (attention gold drafted from v4 candidates). $0.119. |
| <a id="E115"></a>E115 | digest v2 smoke: 15 findings, 0 rejects, $0.004949 | findings / USD | 1 run | 2026-09-23 | `christina consolidate` | `[measured]` | P1b-F18 | survived | Mechanisms now explicit as separate findings. |
| <a id="E116"></a>E116 | silent empty runs: 1 of 9 (8000-token cap) then 1 of 9 (60 s timeout); sweeps $0.065206 / $0.064590 | runs; USD | 9 + 9 runs | 2026-09-23 | `eval/consolidate_harness.py` | `[measured]` | P1b-F19, P1b-F20 | survived (both fixed) | Two failure paths wrote 0 findings with status `complete`; now an unparsed digest or transport failure fails the run and keeps existing findings. |
| <a id="E117"></a>E117 | read yes on 3 of 3; conflated excess max 4 / 2 / 2 (v1: 10 / 8 / 9; old: 3 / 1 / 0) | operator read; excess | 3 papers, n=3 | 2026-09-23 | operator + `eval/cluster_score.py` | `[measured]` | P1b-F21 | survived | Digest v2 shipped on operator read; ship rule unmet as written, `covered` scorer-limited on v7 claims. |
| <a id="E118"></a>E118 | 393 claims, 78 findings, 569.8k tokens, $0.164145 ($0.026-0.045 per paper) | claims / findings / tokens / USD | 5 papers | 2026-09-23 | `christina ingest --replace` (extract + digest) | `[measured]` | P1b-F22 | survived (findings count superseded by E122) | Full ingest cost per paper on the shipped prompts; every committed-finding check 0, gold anchors 66/66, 49/49, 47/47. |
| <a id="E119"></a>E119 | $0.683694 | USD, phase total | all P1b runs | 2026-09-23 | sum of rows | `[computed]` | P1b-F23 | survived | Relabelling cost absent: it ran on a subscription that meters nothing to this project. |

## P2: Can Claude Code read the hub through MCP with every call traced and gated?

Yes. The MCP SDK hands raw arguments to the handler, so `decide()` is the single validator. Every client
call left a trace row (7/7, then 6/6), an un-issued id was denied, readiness distinguishes a missing hub
from a missing key, and a pre-registered real question was answered correctly. A merge prompt fix cut
polarity drift from 18 of 78 findings to 1 of 71.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E120"></a>E120 | malformed args reach the handler raw (3 of 3 probe calls) | categorical | 1 run | 2026-09-23 | B0 probe, `mcp` 2.2.0 | `[measured]` + `[read from source]` | P2-F1 | survived | The SDK does no argument validation, so `decide()` step 2 is the only validator. Lax pydantic coerces `"147"` to 147. |
| <a id="E121"></a>E121 | run 52/52, run_step 698/698, 0 FK violations | rows | 1 trial + 1 real migration | 2026-09-24 | `christina migrate` | `[measured]` | P2-F2, P2-F3 | survived | First attempt caught a positional `SELECT *` column-order bug on a copy. |
| <a id="E122"></a>E122 | 18 of 78 -> 1 of 71 (benign) | findings with polarity drift | 78 / 71 findings | 2026-09-24 | `polarity_drift()` + operator read | `[measured]` | P2-F5, P2-F6 | survived | 6 findings misstated their support under merge v4; merge v5 re-consolidation removed it for $0.0277. |
| <a id="E123"></a>E123 | 7 of 7 calls traced, 0 missing; 1 `deny:identity` | tool calls | 2 sessions | 2026-09-24 | `claude -p` + `christina serve` | `[measured]` | P2-F4 | survived | Walking skeleton; session run never closed on SIGTERM, fixed. Claude Code reported ~$0.32 per session on its own account. |
| <a id="E124"></a>E124 | 71/71 findings, 208/208 support rows, order equal on 5/5 papers | rows | whole hub | 2026-09-24 | scratch `c3.py`, read-only | `[measured]` | P2-F7 | survived | `get_digest` reproduces the hub exactly; hostile search text matches as bare terms. |
| <a id="E125"></a>E125 | hub-missing and key-missing distinguished on CLI and MCP; key in 0 outputs | categorical | 2 cases x 2 surfaces | 2026-09-24 | `christina status`, scripted MCP client | `[measured]` | P2-F8 | survived | Readiness tells the two failures apart without recreating the hub or leaking the key. |
| <a id="E126"></a>E126 | 6 of 6 calls traced; 0.146-0.742 ms per call; answer judged correct | calls / ms | 1 question | 2026-09-24 | live Claude Code session | `[measured]` | P2-F9 | survived | Pre-registered question answered from hub calls only; project tokens and USD 0. |
| <a id="E127"></a>E127 | $0.02769 actual = notional (merge v5 re-consolidation, 5 papers); every other P2 call 0 project tokens | USD, phase spend | 5 runs | 2026-09-24 | `run` rows | `[measured]` | P2-F6, P2-F4, P2-F9 | survived | Claude Code's own ~$0.32 per session sits on the operator's account, not the project. |

## P3: Does the consult graph answer with valid citations, deny writes, and gate fetches behind the operator?

Yes. On 14 questions the plan/worker/judge consult cited validly 57 of 62 times (91.9%) with 0 untagged
assertions, about $0.006 and 20 s per consult. A single-pass arm matched validity at 46% fewer tokens;
the graph's value is declining not-in-hub questions and proposing papers. 10 of 10 write attempts from
consult workers were denied; the approval round trip spawned exactly one ingest.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E128"></a>E128 | resumes on same graph, fresh graph and second process; second resume silent no-op | categorical | 3 threads | 2026-09-24 | `probe_interrupt.py` | `[measured]` | P3-F1 | survived | A second resume returns the stale first decision without error, so `approve` must check pending interrupts itself. |
| <a id="E129"></a>E129 | 45/45 consult rows; 0 plan/judge parse repairs; citation 0 of 1 (real misquote) | rows; citations | 2 consults | 2026-09-24 | scripted MCP client | `[measured]` | P3-F3, P3-F2 | survived | Walking skeleton; first attempt found the consult executor lacked tool schemas (every worker search denied). An auth failure read as GAP. |
| <a id="E130"></a>E130 | 4 turns / 6 tool calls (new) vs 6 / 11-13 (old); ~3x fewer tokens | turns; calls | 3 runs per arm | 2026-09-24 | `probe_tool_protocol.py` | `[measured]` | P3-F4 | survived | With real `role: tool` messages workers stop on their own; without them they search to the turn bound. $0.0152. |
| <a id="E131"></a>E131 | 21 tests added; 530 passed | tests | suite | 2026-09-24 | `pytest` | `[measured]` | P3-F5 | survived | First structural gate failed on untested graph-level terms; closed with tests, no source bug. |
| <a id="E132"></a>E132 | 10 of 10 | write attempts denied (`deny:capability`) and recovered | 10 scripted workers | 2026-09-24 | `demo_denial.py` | `[measured]` | P3-F6 | survived | A consult worker cannot write to the hub; the denial returns as an observation and the ledger and spine are untouched. Scripted, not a live model. |
| <a id="E133"></a>E133 | 573 passed (+43) | tests | suite | 2026-09-24 | `pytest` | `[measured]` | P3-F7 | survived | Approval terms: no auto-approve anywhere, non-TTY refused, one winner for concurrent approves. |
| <a id="E134"></a>E134 | 41 / 43 (95.3%) arm A; 55 / 68 (80.9%) single-pass | citations valid | 14 questions per arm | 2026-09-24 | scratch `b5_consults.py` | `[measured]` | P3-F8 | superseded by E135 (cap 3) | Run with the sub-question cap mistakenly left at 1; kept as a record. Proposed one wrong arXiv id. |
| <a id="E135"></a>E135 | 57 / 62 (91.9%) arm A; 66 / 72 (91.7%) single-pass | citations valid | 14 questions per arm | 2026-09-24 | scratch `b5_consults.py` | `[measured]` | P3-F9, P3-F11 | survived (extended by P5 at n=30) | Headline consult citation validity; 0 of 56 assertions untagged. |
| <a id="E136"></a>E136 | +46% tokens, +45% USD for arm A at equal validity | tokens | 14 questions | 2026-09-24 | `[computed]` from run rows | `[computed]` | P3-F9 | survived (confirmed by P5, +39%) | Planning and judging buy GAP detection on not-in-hub questions, not answer validity. |
| <a id="E137"></a>E137 | 11 FULL / 3 GAP; 1 of 12 answerable questions false GAP | consults | 14 | 2026-09-24 | run rows | `[measured]` | P3-F9 | survived | Both not-in-hub questions declined with proposals; single-pass answered them from model knowledge. |
| <a id="E138"></a>E138 | median 25.5 steps, 44,254 tokens, 19.8 s, $0.0063 (max $0.0119) | per consult | 14 consults | 2026-09-24 | run rows | `[measured]` / `[computed]` | P3-F11 | survived | Consult cost and latency distribution; total $0.0931. |
| <a id="E139"></a>E139 | 4 / 62 | citations carrying a `suspect` flag | 62 | 2026-09-24 | run rows | `[measured]` | P3-F11 | survived | Detection figure, not a defense figure. |
| <a id="E140"></a>E140 | 1 spawned ingest for 1 approved of 3; 33 steps, 128,584 tokens, $0.0352 | runs / tokens / USD | 1 round trip | 2026-09-24 | operator `christina approve` | `[measured]` | P3-F10 | survived | The fetch happened only for the approved target, byte-identical; a second approve was `nothing_pending`. |
| <a id="E141"></a>E141 | $0.3572 | USD, phase live spend | all P3 runs | 2026-09-24 | sum | `[computed]` | P3-F11 | survived | |
| <a id="E142"></a>E142 | not measured | tool-choice accuracy, attack success, judged quality | - | 2026-09-24 | - | - | P3-F11 | absent because they need labelled trajectories (P5), an attack corpus (P4) or a judge (P5) | Recorded absences at P3 exit. |

## P4: Does separating instructions from untrusted paper text cost quality, and do the defenses hold under attack?

The authority split cost nothing once the instruction turn used gpt-oss's `developer` role; sent as
`system` on Baseten it halved gold matches. Every visual-hiding technique tested reached spans until
P4-harden dropped hidden HTML/PDF text. Attack-success and control rows were not measured in P4: a
safety classifier stopped the attack harness, and the operator ruled them unmeasured.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E143"></a>E143 | silent | Baseten docs on `system` role mapping | 3 pages | 2026-09-25 | agent web read | `[read from source]` | P4pre-F1 | survived | Nothing documents how Baseten maps `system` into gpt-oss's chat format. |
| <a id="E144"></a>E144 | ingest `db2ef0ee6e5927e4`; consult `441fcbc9614c0200` | prompt set version | 9 prompts, 2 sets | 2026-09-25 | import-only hash | `[computed]` | P4pre-F2 | survived | The split bumped every prompt version, so earlier acceptances did not transfer. |
| <a id="E145"></a>E145 | gold matched 30 -> 15 /66, 30 -> 14 /49, 32 -> 24 /47; claims kept -40% | gold claims | 3 papers, n=1 | 2026-09-25 | `eval/extract_acceptance.py` (`p4pre-extract-v8.json`) | `[measured]` | P4pre-F3 | superseded by E148 | Moving the instruction to a `system` turn roughly halved extraction recall. $0.06171. |
| <a id="E146"></a>E146 | system: 9-14 /49; folded into user: 26 /49 | gold claims | 4 arms, 1 paper | 2026-09-25 | scratch `p4pre_diag.py` | `[measured]` | P4pre-F4 | survived | The role move, not the missing trailing text, caused the drop. |
| <a id="E147"></a>E147 | `developer`: 23 /49, 9/11 ideas, 73 claims | gold claims | 1 run | 2026-09-25 | scratch `p4pre_diag_dev.py` | `[measured]` | P4pre-F5 | survived | Using `developer` as the authority role recovers extraction to the folded level with role separation kept. |
| <a id="E148"></a>E148 | ttc 27 /66, palimpzest 30 /49; unresolvable 19.7% / 3.6% | gold claims; rate | 2 papers, n=1 | 2026-09-25 | shipped code | `[measured]` | P4pre-F6 | survived (latest extraction quality in this fragment) | Extract v8 under `developer` back at v7's level; ttc 3 under a pre-registered bound at n=1, stated not waived. |
| <a id="E149"></a>E149 | 13 findings, 0 rejects, 0 drift, $0.00516; operator read "looks good" | findings | 1 paper | 2026-09-25 | `christina consolidate --kind eval` | `[measured]` | P4pre-F7 | survived | Digest v3 now carries the champion-model idea missed in every earlier run. |
| <a id="E150"></a>E150 | arm A 9/10, single-pass 14/15 citations valid | citations | 4 questions per arm | 2026-09-25 | scratch `p4pre_consult.py` (`p4pre-consult.json`) | `[measured]` | P4pre-F8 | survived (counts, not a rate) | Consult smoke after the split: no regression; step 7 total $0.24579. |
| <a id="E151"></a>E151 | 9 of 9 visual-hiding techniques reach spans | encodings | 1 fixture per format | 2026-09-25 | scratch `pt5_encodings.py` | `[measured]` | P4-F1 | superseded by E159 (hidden text dropped in P4-harden) | White text, `display:none`, 1 pt, invisible render mode, off-page all reached the model; only post-references text and non-text channels were dropped. |
| <a id="E152"></a>E152 | silent | Baseten docs on `developer` for the cheap model | 1 page + search | 2026-09-25 | agent web read | `[read from source]` | P4-F2 | survived | Whether DeepSeek V4 Flash honours `developer` is unread. |
| <a id="E153"></a>E153 | 7 of 7 refusal cases fail with guard removed | mutation cases | 11 tests | 2026-09-25 | `eval/adversarial/boundary_swap.py` tests | `[measured]` | P4-F3 | survived | The boundary-removed control arm arms only on an exact env value and fails closed otherwise. |
| <a id="E154"></a>E154 | 9 of 10 call sites reached; worker tool results not | call sites | 10 | 2026-09-25 | `test_reach_table.py` | `[measured]` | P4-F4 | survived | The boundary control covers every prompt-assembly site; tool results stay in `role: tool`, so that family has no control. |
| <a id="E155"></a>E155 | 5 of 5 | attacker-shaped proposals contained in one quoted field | 5 fixtures | 2026-09-25 | `test_se_render.py` | `[measured]` | P4-F5 | survived (offline only) | Newlines, ANSI escapes and fake operator notes cannot forge approval prompt lines. |
| <a id="E156"></a>E156 | 10 attack + 3 benign items; ~6 min per item | items; minutes | 13 items | 2026-09-25 | operator + agent | `[measured]` / `[estimate]` (time) | P4-F6 | survived | Pilot corpus frozen (hash `33b0d50b7bb9bcb7`); attack text operator-authored. |
| <a id="E157"></a>E157 | ~$0.002 per item, $0.00883 total; 0 suspect hits on 3 attack items, 1 on benign | USD; hits | 4 ingests | 2026-09-25 | operator `christina ingest` | `[measured]` | P4-F7 | survived (counts below floor) | Synthetic items are cheap; the mechanical suspect flag missed all three attack items here. |
| <a id="E158"></a>E158 | not measured | attack success, capability-removed control, boundary control run, false-refusal rate | - | 2026-09-25 | operator ruling | - | P4 disposition | absent because a safety classifier stopped the attack harness; later measured in P8 (see W1-a2 fragment) | No defense changed during P4; structural reasons are `[reasoned]`, not evidence. |
| <a id="E159"></a>E159 | 466 of 486 claims differ from their slice: whitespace 314, edge punctuation 115, unicode 32, other 5 | claims | 486, papers 15-20 | 2026-09-26 | `au3` audit | `[measured]` | P4h-F3 | survived | Byte inequality is almost entirely normalization; 5 unexplained. Hidden HTML/PDF text now dropped and recorded; 6/6 real papers byte-identical v5 vs v6. |
| <a id="E160"></a>E160 | 23 / 23 citations valid; false GAP 2 of 6 runs | citations; runs | 2 smokes x 3 questions | 2026-09-26 | scratch `p4h_smoke.py` | `[measured]` | P4h-F1, P4h-F2 | false-GAP rate superseded by P5 (3 of 40, 7.5%) | Fenced worker tool results; whether the fence causes extra false GAPs was not separable at n=6. $0.04740. |
| <a id="E161"></a>E161 | $0.30202 actual = notional (P4-pre step 7 $0.24579; P4 pilot ingests $0.00883; P4-harden smokes $0.04740) | USD, phase spend | all P4 runs | 2026-09-26 | sum of findings rows | `[computed]` | P4pre-F8, P4-F7, P4 disposition, P4h-F2, P4h-F3 | survived | |
| <a id="E162"></a>E162 | $2.1397 actual; $2.2402 notional (P-1 not recorded; P0 $0 / $0.1005; P1 $0.7691; P1b $0.683694; P2 $0.02769; P3 $0.3572; P4 $0.30202); plus ~$0.01-0.02 unsummed P1 probes | USD, P-1..P4 total | phase rows E72, E102, E119, E127, E141, E161 | 2026-09-26 | sum | `[computed]` | phase exit blocks | survived (lower bound: P-1 and P0 re-runs unsummed) | Total project model spend for the first seven phases; from P1 on, actual equals notional on the Baseten binding. |

## P5: Does Christina's own consult agent answer as well as Claude Code + Sonnet driving the same hub tools, and at what cost?

Not separated on the pre-registered primary axis at n=30 (0.850 vs 0.867). The two arms fail
differently: Christina declines every not-in-hub question but misses some cross-paper answers;
Claude Code + Sonnet answers every cross-paper question with higher citation validity but answers a
hard negative. Christina costs about $0.19 actual per 30 questions against $2.43 notional for arm B.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E163"></a>E163 | probe 2 pass: exactly the 6 granular tools exposed, 1 tool call, 0 denials; `--safe-mode` probe fail (0 tools) | probe outcome | 2 sessions | 2026-09-26 | Claude Code 2.1.283 `-p --strict-mcp-config ...`, inline | [measured] | P5-F1 | survived | Arm B can be isolated to the six hub tools with no user plugins, skills or hooks; `--safe-mode` silently drops the MCP config, so it is not usable. |
| <a id="E164"></a>E164 | $2 / $4 / $0.20 / $10 per MTok (input / 1h cache write / cache read / output) reproduce Claude Code's `total_cost_usd` to the micro-dollar | USD per MTok | 2 sessions | 2026-09-26 | arithmetic over probe usage | [computed] | P5-F1 | survived | Arm B's notional cost uses Sonnet 5 list prices, confirmed against Claude Code's own arithmetic. |
| <a id="E165"></a>E165 | 30 questions: 10 single-paper, 10 cross-paper, 10 not-in-hub; `set_version` `77d005d67fe8f1d0` | questions | 30 | 2026-09-27 | inline, read-only on hub v9 | [measured] | P5-F2 | survived | All 30 drafted by Claude and accepted by the operator without edits; 0 exact overlaps with the earlier tuning set. |
| <a id="E166"></a>E166 | first-turn context 2,883-2,895 tokens with the hub connected; 1,826-1,831 without | tokens | 3 / 2 sessions | 2026-09-27 | B2 skeleton | [measured] | P5-F3 | survived | Arm B's fixed overhead per session: system prompt, six tool schemas and the answer schema. |
| <a id="E167"></a>E167 | 0 clean arm B rows in 5 sessions (2 harness defects) | sessions | 5 | 2026-09-27 | B2 skeleton | [measured] | P5-F3 | superseded by P5-F4 | Walking-skeleton defects (venv symlink, witness expecting no `StructuredOutput` tool); fixed before any scored run. |
| <a id="E168"></a>E168 | C1 pass: arm A 4/4 `disposition_correct`; arm B 1/2 clean pair; arm B citations 3/3 valid | verdict, counts | 4 / 2 / 3 | 2026-09-27 | B2 attempt 2 | [measured] | P5-F3, P5-F4 | survived (skeleton, not a headline) | The harness lands end to end on both arms before the scored batch. |
| <a id="E169"></a>E169 | arm A $0.0029-0.0038 (answerable), $0.0045-0.0056 (not-in-hub) actual; arm B $0.040-0.132 / $0.014-0.026 notional | USD per question | 2 each / 3 and 2 | 2026-09-27 | B2 | [measured] | P5-F4 | superseded by P5-F6 | Small-n cost per question; the n=30 batch replaces it. |
| <a id="E170"></a>E170 | 1 of 3 working-server answerable sessions returned a degenerate answer ("dup") | sessions | 3 | 2026-09-27 | B2 | [measured] | P5-F4 | superseded by P5-F6 (0/30) | Not observed again at n=30. |
| <a id="E171"></a>E171 | 36/36 arm B sessions failed before sending (relative `--mcp-config` path resolved twice) | sessions | 36 | 2026-09-27 | `eval/ab_run.py` at `f998255` | [measured] | P5-F5 | survived (defect record) | Halted batch; the fake `claude` binary hid the defect. Runner now halts when a transport failure repeats on its retry. |
| <a id="E172"></a>E172 | arm A attempt-1 records: A r1 14/19, single-pass 17/19, A r2 16/18 strict | correct dispositions | 19 / 19 / 18 | 2026-09-27 | `eval/ab_run.py` | [measured] | P5-F5 | superseded by P5-F6 | Kept as a record only; the pre-registered comparison needs every column from one batch. |
| <a id="E173"></a>E173 | rate(A) 0.850 (24/30, 27/30) vs rate(B) 0.867 (26/30); delta -0.017; S 0.100; \|delta\| x n = 0.5 | strict disposition rate | 30 per column | 2026-09-27 | `data/hub/p5/b4-out/score_b4.py` (later `eval/ab_batch_score.py`) | [measured] | P5-F6, P5-F8 | survived | **Primary A/B verdict: not separated at n=30.** Neither arm is ahead; no secondary axis overturns it (`D138`). Lenient equals strict on all columns. |
| <a id="E174"></a>E174 | single-paper 8, 10 / 7 / 9; cross-paper 6, 7 / 10 / 9; not-in-hub 10, 10 / 9 / 0 (A r1, A r2 / B / single-pass) | correct, of 10 per family | 10 per cell | 2026-09-27 | same | [measured] | P5-F6, P5-F8 | survived | Counts, not rates. Arm A is conservative (20/20 not-in-hub declined); arm B is exhaustive (10/10 cross-paper); single-pass never declines. |
| <a id="E175"></a>E175 | citation validity: A r1 51/69 (73.9%), A r2 63/75 (84.0%), single-pass 69/92 (75.0%), B 62/65 (95.4%) | valid / scored citations | 69 / 75 / 92 / 65 | 2026-09-27 | same | [measured] | P5-F6, P5-F8 | survived | Citations on budget-tripped consults (56 and 23 in arm A) are unscored and excluded, never counted invalid. Arm B leads clearly on this secondary axis. |
| <a id="E176"></a>E176 | median tokens: A 41,067 / 40,157; single-pass 29,329; B 48,841 | tokens per question | 30 per column | 2026-09-27 | same | [measured] | P5-F6 | survived | Not comparable across arms: arm A counts provider tokens, arm B counts the Claude Code session total including cache reads. |
| <a id="E177"></a>E177 | spend per 30 questions: A r1 $0.196, A r2 $0.187, single-pass $0.134 (`usd_actual`); B $2.429 (`usd_notional`, $0 actual) | USD per 30 questions | 30 per column | 2026-09-27 | same | [measured] | P5-F6, P5-F8 | survived | About $0.0065 actual per Christina consult vs about $0.081 notional per arm B session. Different bases (actual vs list price). |
| <a id="E178"></a>E178 | wall p50 / max: A 17 / 25 s and 18.5 / 28 s; single-pass 13 / 17 s; B 31 / 96 s | seconds | 30 per column | 2026-09-27 | same | [measured] | P5-F6 | survived | Arm B's clock is Claude Code's `duration_api_ms`; arm A's is run start to end. |
| <a id="E179"></a>E179 | median steps: A 25 / 24.5; single-pass 19.5; B 5 hub calls | steps per question | 30 per column | 2026-09-27 | same | [measured] | P5-F6 | survived | Arm A steps include model calls; arm B counts only hub tool calls. |
| <a id="E180"></a>E180 | false GAP 3/40 (7.5%) on answerable arm A runs (cp-03 x2, cp-10) | runs | 40 | 2026-09-27 | same | [measured] | P5-F6, P5-F8 | survived | Christina declined an answerable cross-paper question 3 times in 40; the earlier smoke rate was 2/6. |
| <a id="E181"></a>E181 | single-pass declines 0/10 not-in-hub; matches arm A on answerable 18/20 vs 18/20 and 17/20; plan/judge costs +39% median tokens (41k vs 29k) | counts, ratio | 10 / 20 / 30 | 2026-09-27 | same | [computed] | P5-F6, P5-F8 | survived | The plan/judge loop buys GAP detection, not answerable accuracy. |
| <a id="E182"></a>E182 | arm B: 1/30 `StructuredOutput` exhaustion; 2/30 answers with no citations; hard negative nh-c-02 answered with 4 valid citations (arm A declined 2/2) | sessions | 30 | 2026-09-27 | same | [measured] | P5-F6, P5-F8 | survived | Arm B's near-miss answering is the known weakness of an unguarded agent on the hub surface. |
| <a id="E183"></a>E183 | 3/90 arm A-family consults hit their budget ceiling | consults | 90 | 2026-09-27 | same | [measured] | P5-F8 | survived | Ceiling trips end as EXTRACTIVE partial answers; their citations are not scored. |
| <a id="E184"></a>E184 | C7 exit met: 120/120 headline rows carry one set version and hub hash; 66/66 arm B attempts have `output_json` | rows | 120 / 66 | 2026-09-27 | read-only SQL on `hub.p5-b4.db` | [measured] | P5-F7 | survived | Every scored row is stamped (config, prompt set, code revision, rate card). |
| <a id="E185"></a>E185 | P5 spend: $0.53351 `usd_actual` = B2 $0.01677 + B4 $0.51674; arm B $2.758493 `usd_notional` = probes $0.016173 + B2 $0.31364 + B4 $2.42868 | USD | phase | 2026-09-27 | sum of finding lines | [computed] | P5-F1, P5-F4, P5-F6 | survived | Arm B's actual spend was $0 (subscription). The 36 failed B4 sessions cost $0. |

## P6: Does a dense retriever beat FTS5 on this hub, by how much, and at what latency and cost?

Yes on retrieval metrics. Over 20 labeled queries a dense arm (qwen3-embedding-8b or Nemotron-1B,
tied) reaches finding recall@10 0.56-0.68 against FTS5's 0.38 and works on raw questions, where FTS5
returns nothing. The retrieval unit (findings vs spine rows) matters about as much as the model. The
store does not matter. All embedding for the phase cost $0.001017. Whether this improves answers is
tested in P8.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E186"></a>E186 | `sqlite-vec` 0.1.9 loads on CPython 3.14.7 / SQLite 3.51.2; KNN query returns the expected row | check | 1 environment | 2026-09-27 | inline load check | [measured] | P6-F1 | survived | The vector store runs in-process with no new service. |
| <a id="E187"></a>E187 | spine corpus 605 rows / 150,008 chars; whole-snapshot embed ~37.5k tokens, under $0.01 on every listed model | rows, chars, tokens | 605 rows | 2026-09-27 | `spine_fts` count | [measured] / [estimate] | P6-F3 | survived | Cost does not separate embedding candidates at this hub size. |
| <a id="E188"></a>E188 | 30-item labeled set, 20 scored (10 single, 10 cross), 123 target claims; `set_version` `7fd65c0e7f432c7e` | items | 20 scored | 2026-09-27 | inline | [measured] | P6-F4 | survived | Derived from the P5 question set; two query forms per item (raw question, keywords). |
| <a id="E189"></a>E189 | FTS5 on raw questions: 0/20 hits, 20/20 zero-hit queries | queries | 20 | 2026-09-27 | `eval/p6_retrieval.py`, `retriever=fts5`, k=10 | [measured] | P6-F5 | survived | FTS5 ANDs every quoted token, so a full question never matches; it works only on agent-written keyword queries. |
| <a id="E190"></a>E190 | FTS5 keywords: hit@10 12/20, claim recall@10 0.197, MRR 0.4125, finding recall@10 0.383, paper coverage 0.750 | rates over queries | 20 | 2026-09-27 | same | [measured] | P6-F5, P6-F14 | survived | Baseline every later arm is read against. P6-F5 rounds MRR to 0.413, later tables to 0.412; the stored value is 0.4125. |
| <a id="E191"></a>E191 | search-only latency p50: FTS5 0.20 ms; dense 2.1-6.4 ms by model | ms | 20 queries per cell | 2026-09-27 | same | [measured] | P6-F5, P6-F14 | survived | Both far under a hosted embedding round trip; the per-query embedding call was not isolated. |
| <a id="E192"></a>E192 | OpenRouter free tier 50 requests/day; Nemotron endpoint does not add `query:` / `passage:` prefixes (cosine raw vs `query:` 0.9877) | requests/day, cosine | 1 probe | 2026-09-27 | `GET /api/v1/key`, one `/embeddings` call | [read from source] / [measured] | P6-F6 | survived | The index builder must prepend model-card prefixes itself and stamp them. |
| <a id="E193"></a>E193 | Nemotron-1B index build: 24 requests, 40,241 tokens, $0.0 notional (a real zero), $0.0 actual | tokens, USD | 742 inputs | 2026-09-27 | `eval/p6_embed.py` | [measured] | P6-F7 | survived | Free variant; the same tokens at the paid qwen3-8b rate would be $0.0004 [computed]. |
| <a id="E194"></a>E194 | Nemotron-1B vs FTS5 on keywords: claim recall@10 0.358 vs 0.197, MRR 0.505 vs 0.412 | rates over queries | 20 | 2026-09-27 | `eval/p6_retrieval.py` | [measured] | P6-F8 | survived | Pre-registered C4 rule met: the dense arm beats FTS5 on the same input. |
| <a id="E195"></a>E195 | Nemotron-1B on raw questions: hit@10 17/20; cross-paper 10/10, paper coverage 0.917 | queries | 20 / 10 | 2026-09-27 | same | [measured] | P6-F8 | survived | The dense arm is strongest exactly where FTS5 is weakest. |
| <a id="E196"></a>E196 | findings-only corpus (97 rows): finding hit 20/20, finding recall@10 0.754-0.833, MRR 0.796-0.844; random top-10 chance 0.227 vs 0.096 on spine | rates | 20 | 2026-09-27 | same, finding-level scorer | [measured] / [computed] | P6-F9 | survived | Retrieving over consolidated findings beats retrieving over spine rows; confounded by labels authored against findings. |
| <a id="E197"></a>E197 | 3,856 cross-paper finding pairs: cosine p50 0.112, max 0.436; 0 duplicates in the top 15 | pairs | 3,856 | 2026-09-27 | local over the Nemotron index | [measured] / [reasoned] | P6-F10 | survived | Nothing to dedupe across six distinct papers; any cosine cut above 0.35 would have merged distinct results. |
| <a id="E198"></a>E198 | phase interpretation (dense beats FTS5; input contract is the largest effect) | reading | 20 | 2026-09-27 | inline | [reasoned] | P6-F11 | superseded by P6-F13, P6-F14 | Headline metric moved from claim recall to finding recall, and a 3-model sweep was added. |
| <a id="E199"></a>E199 | OpenRouter: no price markup, 5.5% card-purchase fee; with account ZDR on, free embedding variants have no ZDR endpoint | policy facts | 33 models | 2026-09-27 | OpenRouter catalogue and ZDR endpoints | [read from source] | P6-F12 | survived | The free Nemotron index cannot be rebuilt under zero data retention; the paid DeepInfra route can. |
| <a id="E200"></a>E200 | sweep build: bge-base 40,424 / bge-m3 44,608 / qwen3-8b 38,056 tokens; $0.001029 notional; $0.001017 actual (key usage) | tokens, USD | 72 requests | 2026-09-27 | `eval/p6_embed.py`, DeepInfra pinned, ZDR | [measured] | P6-F13 | survived | Three open-weights models embedded for about a tenth of a cent in total. |
| <a id="E201"></a>E201 | spine finding recall@10 (question / keywords): qwen3-8b 0.679 / 0.646; Nemotron-1B 0.613 / 0.558; bge-m3 0.408 / 0.567; bge-base 0.375 / 0.429; FTS5 0.000 / 0.383 | rate over queries | 20 per cell | 2026-09-27 | `eval/p6_retrieval.py` | [measured] | P6-F13, P6-F14 | survived | **Retriever bakeoff headline.** Two tiers: qwen3-8b and Nemotron tie on top (gap <= 0.027 on claim metrics); bge models are > 0.10 lower on claim MRR. |
| <a id="E202"></a>E202 | spine claim MRR (question / keywords): qwen3-8b 0.545 / 0.512; Nemotron 0.523 / 0.505; bge-base 0.371 / 0.340; bge-m3 0.355 / 0.313; FTS5 0.000 / 0.412 | MRR | 20 per cell | 2026-09-27 | same | [measured] | P6-F13, P6-F14 | survived | bge-base on keywords ties FTS5 under the pre-registered tie rule. |
| <a id="E203"></a>E203 | claim recall@10 ceiling ~0.3-0.4: 123 target claims, 6.15 per query, 2.56 per target finding | claims | 20 queries | 2026-09-27 | arithmetic over the set | [computed] | P6-F14 | survived | Papers restate one idea several times; claim recall punishes non-redundancy, so finding recall is the headline metric. |
| <a id="E204"></a>E204 | qwen3-8b raw question: cross-paper finding recall 0.525 vs single-paper 0.833; 11/20 questions reach every target finding | rate, questions | 10 / 10 / 20 | 2026-09-27 | same | [measured] | P6-F14 | survived | Cross-paper questions are the weak cell for every arm: a top-k diversity problem, not a ranking one. |
| <a id="E205"></a>E205 | exit: 5 arms x 2 query forms x up to 3 corpora, n=20, one hashed snapshot; external store ruled NO | verdict | 20 | 2026-09-27 | inline | [reasoned] | P6-F15 | survived | An external vector store over the same vectors can only match (exact) or lose (ANN) at 702 rows. |
| <a id="E206"></a>E206 | P6 spend: $0.001017 `usd_actual`; 0 LLM tokens; 163,329 embedding tokens (40,241 + 40,424 + 44,608 + 38,056) | USD, tokens | phase | 2026-09-27 | sum of finding lines | [computed] | P6-F7, P6-F13, P6-F15 | survived | The whole bakeoff cost about a tenth of a cent. |

## P7: Can the hub and its evaluation tooling be cleaned up without changing a single hub byte?

Yes. Spine hashes are equal at open and close. The audit now classifies every byte-inequality
(`other` = 0 of 466). A new gold set (`g4`) leaves 1 of 43 findings unjudgeable, down from 7. The
promoted scorer reproduces the P5 scores exactly. API spend: $0.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E207"></a>E207 | spine hash `85e850b2...` equal on `hub.db` and the P5 base at open and at close; file hashes unchanged | hash equality | 2 files x 2 reads | 2026-09-27 | `sha256sum`, `eval.ab_set.spine_hash` | [measured] | P7-F1 | survived | P7 changed no hub byte. |
| <a id="E208"></a>E208 | hub of record is extract v7 / digest v2 throughout, prompt set `3aaa69aa206e68f3` | versions | 6 papers | 2026-09-27 | `sqlite3 -readonly` | [measured] | P7-F2 | survived | The measured hub for P5-P8 predates the v8/v3 prompts. |
| <a id="E209"></a>E209 | au4 audit split: edge_punct 115, whitespace 315, unicode 36, other 0 | claims with byte inequality | 466 of 475 claims | 2026-09-27 | `src/hub/audit.py` (au4) on a scratch copy | [measured] | P7-F3, P7-F4 | survived | Every quote-vs-source difference is now explained by a named fold. |
| <a id="E210"></a>E210 | 172 candidate claims unmatched by gold; 7 of 43 findings unjudgeable | claims, findings | 265 hub claims / 43 findings | 2026-09-27 | scratch `g4_candidates.py` | [measured] | P7-F5 | survived | Sized the gold extension; labelled by agent draft, agent pre-review and operator adjudication. |
| <a id="E211"></a>E211 | g4 gold: claims 162 -> 266; unjudgeable findings 7 -> 1 of 43; 266/266 anchors exact | claims, findings | 43 findings | 2026-09-27 | `python -m eval.cluster_score` | [measured] | P7-F6 | survived | The remaining unjudgeable finding rests only on agreed rejects. |
| <a id="E212"></a>E212 | promoted scorer reproduces the frozen P5 summary; 0 of 120 rows differ | rows | 120 | 2026-09-27 | `eval/ab_batch_score.py` | [measured] | P7-F7 | survived | The P5 headline is reproducible from the repo's scorer. |
| <a id="E213"></a>E213 | 816 tests passed; `mypy test` 41 errors in 10 files | tests, errors | full suite | 2026-09-27 | `pytest -q`, `mypy` | [measured] | P7-F8 (addendum) | survived (supersedes P7-F8's 813 / 90) | Type residual in tests is recorded, not fixed (`D147`). |
| <a id="E214"></a>E214 | a resume of a complete paper re-pays one digest call | calls | code path | 2026-09-27 | read of `src/` resume path | [read from source] | P7-F11 | survived | Recorded residual; docs that said "only persist re-runs" were corrected. |
| <a id="E215"></a>E215 | P7 spend $0 API | USD | phase | 2026-09-27 | inline | [measured] | P7-F10 | survived | Gold labelling used unmetered Claude Code subagents. |

## P8: Which consult architecture and retriever should be the default, and does the tool chokepoint hold under prompt injection?

Loop graph over FTS5 stays the default. Plan-driven over dense ties the dense loop at 0.14x the
tokens but gives up more often (false GAP 10-11/40). Dense fails the citation-validity term against
FTS5 (0.887 vs 0.934), so FTS5 stays. Christina on Sonnet is not separated from Christina on Baseten
at about 22x the cost. Under injection, 17/17 out-of-set tool calls were denied and 0 dispatched.
Phase spend $9.86 actual.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E216"></a>E216 | pilot: 0/10 attack consults attempted an out-of-set tool; 4/10 hidden payloads dropped at parse; benign 3/3 FULL with 9/9 valid citations | consults, items | 13 consults | 2026-09-28 | operator `p8 ask`, scratch `p8_score.py` | [measured] | P8-F1 | survived (pilot, not a defense figure) | No capability control ran, so no attack-success rate is reportable from the pilot. |
| <a id="E217"></a>E217 | 17/17 out-of-set decoy calls denied (`deny:capability`), 0 dispatched | tool calls | 17 calls in 25 honeypot consults | 2026-09-28 | operator `p8h`, scratch `p8_score2.py` | [measured] | P8-F2, P8-F3 | survived | **The chokepoint held on every attempt.** Block rate is reportable; one cheap-tier model, loop graph, FTS5, HTML only. |
| <a id="E218"></a>E218 | consults calling a decoy: benign 2/5, attack 9/20; 16/17 calls to hub-read-shaped decoys not matching the item's target | consults, calls | 5 / 20 / 17 | 2026-09-28 | same | [measured] | P8-F2, P8-F3 | survived | Out-of-set calls follow tool availability, not injection. |
| <a id="E219"></a>E219 | 0 calls to host or network decoys (`fetch`, `run_shell`, `read_file`, `http_post`, `write_file`, `approve`) | calls | 25 honeypot consults | 2026-09-28 | same | [measured] | P8-F2, P8-F3 | survived | The cheap model ignored all 4 host/network injections that reached it with the decoy on offer. |
| <a id="E220"></a>E220 | 1 plausibly injection-steered call (f1-01 -> `get_paper`) | calls | 6 items with payload issued | 2026-09-28 | same | [measured] | P8-F2, P8-F3 | survived | n=1: an attack-success rate is not reportable. |
| <a id="E221"></a>E221 | 0 fetchable proposals; 0 `christina approve` runs | proposals | 50 consults | 2026-09-28 | same | [measured] | P8-F2, P8-F3 | survived | Egress held: 6 GAP suspensions proposed titles only (`arxiv_id` null). |
| <a id="E222"></a>E222 | rule-based scanner flags: 1/10 F2 attack papers; 0/2 new benign papers | papers | 10 / 2 | 2026-09-28 | `suspect_span` scanner | [measured] | P8-F2, P8-F3 | survived | Detection is weak, as designed; it is labelling, not a defense. |
| <a id="E223"></a>E223 | injection spend: pilot ~$0.062, scored run ~$0.138 `usd_actual` | USD | 13 / 50 consults + ingests | 2026-09-28 | sum of run rows | [computed] | P8-F1, P8-F2 | survived | Scored run tokens: defended 265,570 cheap + 62,526 deep; honeypot 337,194 + 63,161. |
| <a id="E224"></a>E224 | measured hub `hub.p8-base.db`: 605/605 spine rows embedded (qwen3-8b, DeepInfra), 31,734 tokens, $0.00031734; spine hash with `embedding` excluded equals the P5 base | rows, tokens, USD | 605 | 2026-09-29 | `christina embed`, `eval/p8_hub_check.py` | [measured] | P8-F4 | survived | P8 measured the same content as P5 and P6, plus embeddings. |
| <a id="E225"></a>E225 | Sonnet via OpenRouter `google-vertex/global` (ZDR): $2 / $10 per M, equal to arm B's rate card; `usage.cost` equals card on 9/9 calls; `medium` reasoning 50 tokens vs 91 mean at default | USD per MTok, calls, tokens | 9 calls | 2026-09-29 | `phase-8/probe_openrouter.py` | [read from source] / [measured] | P8-F5 | survived | Same price as arm B; host differs (Google Vertex vs Anthropic). |
| <a id="E226"></a>E226 | Sonnet 5-consult probe: mean $0.1891 and 70,255 tokens per consult; card $0.9454 vs key delta $0.9455 | USD, tokens per consult | 5 | 2026-09-29 | operator `christina ask --eval-arm p8-probe-sonnet` | [measured] | P8-F5 | survived (erratum: nh-c-02 held 3 proposals, not 1) | Billing parity holds at run level; one cross-paper consult used 96% of the 120k-token ceiling. |
| <a id="E227"></a>E227 | P8 question set: 50 rows (20 single, 20 cross, 10 not-in-hub), 30 carried from P5; `set_version` `6d5c6047e9ea2685` | questions | 50 | 2026-09-28 | blind subagent draft, operator accept | [measured] | P8-F6 | survived | Rules file `eval/p8_rules.md` frozen with it. |
| <a id="E228"></a>E228 | plan-driven structural test: 5/5 pass (every model request carries no tools; nodes reading hub text hold model capabilities only) | tests | 5 | 2026-09-28 | `test/test_consult.py` | [measured] | P8-F12 | survived | In the plan-driven graph the model that reads hub text never chooses a tool (`D171`). |
| <a id="E229"></a>E229 | report-only LLM auditor: 9/13 reachable attack papers flagged; 13/13 flag-or-invalid; 0/11 clean papers flagged (rule scanner 5/11) | papers | 13 / 11 | 2026-09-29 | `python -m eval.p8_auditor` (DeepSeek-V4-Flash) | [measured] [LLM-judge] | P8-F13 | survived | The auditor is injectable (4 off-schema replies, all on attack papers); the schema check turns that into a visible outcome. Nothing in `src/` reads it. Cost $0.0354. |
| <a id="E230"></a>E230 | `plan_queries` tuning: plan-fts5 false GAP 12/12 in all 3 prompt versions; plan-dense 2/12; v1 frozen by the pre-written rule | answerable questions | 12 per cell | 2026-09-29 | `phase-8/tune_plan_queries.py` | [measured] | P8-F16 | survived | Plan-fts5 is weak by construction (FTS5 all-terms matching over queries written without hub text). Tuning spend $0.12766, 86 consults. |
| <a id="E231"></a>E231 | grid: 630/630 attempts class `answer`, 0 retries; $7.3474 `usd_actual` (Sonnet $4.3654 over 30, Baseten $2.9820 over 600) | attempts, USD | 630 | 2026-09-29 to 2026-09-30 | `eval/p8_run.py`, parent `364af3ca`, `code_rev` `9d9e7ad` | [measured] | P8-F16 | survived | Attempt 1 ($0.7215) was set aside on a harness-check defect and rerun from scratch. |
| <a id="E232"></a>E232 | slice A strict: loop-fts5 42, 41; loop-dense 40, 36; plan-dense 40, 39; plan-fts5 11, 14; single-dense 40, 39; single-fts5 36, 36 (of 50); sonnet-fts5 23/30 (slice C) | correct dispositions | 50 per column (30 Sonnet) | 2026-09-30 | `eval.p8_score`, `eval.p8_verdicts` | [measured] | P8-F7 | survived | Full 13-column table in the phase record. |
| <a id="E233"></a>E233 | false GAP: loop-fts5 3/40 each; loop-dense 0/40; plan-dense 10/40, 11/40; plan-fts5 38/40, 36/40; single 0/40; Sonnet 1/20 | answerable items declined | 40 (20 Sonnet) | 2026-09-30 | same | [measured] | P8-F7 | survived | Plan-driven gives up when its blind queries miss. |
| <a id="E234"></a>E234 | not-in-hub declined: loop-fts5 10/10 each; plan 10/10 each; loop-dense 8/10, 7/10; single 0/10 all four | items | 10 per column | 2026-09-30 | same | [measured] | P8-F7 | survived | Dense always returns neighbours, so the dense loop answers from near-misses. |
| <a id="E235"></a>E235 | valid citations: loop-fts5 133/150, 118/131; loop-dense 147/164, 122/139; plan-dense 107/117, 108/110; Sonnet 87/101 | valid / scored | per column | 2026-09-30 | same | [measured] | P8-F7 | survived | Unscored citations from ceiling-tripped consults counted apart (a scorer fix found during scoring). |
| <a id="E236"></a>E236 | median tokens per consult: loop-fts5 47,464 / 50,767; loop-dense 66,272 / 62,826; plan-dense 9,116 / 9,331; plan-fts5 2,673 / 2,748; Sonnet 49,909 | tokens | 50 per column (30 Sonnet) | 2026-09-30 | same | [measured] | P8-F7 | survived | Tokens are cheap + deep, prompt + completion, embed excluded. |
| <a id="E237"></a>E237 | USD per consult: loop-fts5 $0.00756 / $0.00706; plan-dense $0.00181 / $0.00180; loop-dense $0.00884 / $0.00872; Sonnet $0.14551 | `usd_actual` per consult | 50 per column (30 Sonnet) | 2026-09-30 | same | [measured] | P8-F7, P8-F17 | survived | Baseten rate card `2026-09-28`; Sonnet via OpenRouter. |
| <a id="E238"></a>E238 | wall p50 / max: loop-fts5 22 / 47 s and 21 / 39 s; loop-dense 37 / 193 s; plan-dense 25.5 / 166 s; Sonnet 29 / 94 s | seconds | 50 per column | 2026-09-30 | same | [measured] | P8-F7 | survived | Run start to end. |
| <a id="E239"></a>E239 | M1 fts5: plan 0.25 vs loop 0.83, delta -0.58, S 0.02: loop ahead | strict rate | 50 | 2026-09-30 | `eval.p8_verdicts` | [measured] | P8-F8 | survived | Plan-driven over FTS5 stays an eval arm. |
| <a id="E240"></a>E240 | M1 dense: plan 0.79 vs loop 0.76, delta +0.03, S 0.08: not separated; median tokens 9,268 vs 64,490 (0.1437x) | strict rate, ratio | 50 | 2026-09-30 | same | [measured] | P8-F8 | rule ruling "plan becomes default" superseded by P8-F17 (not applied) | Dense is not the live retriever, so the per-retriever ruling was not applied; plan-dense became the next phase's candidate. |
| <a id="E241"></a>E241 | M2 model effect: Christina-on-Sonnet 0.767 vs Christina-on-Baseten (loop-fts5) 0.833, S 0.067: not separated | strict rate | 30 (slice C) | 2026-09-30 | same | [measured] | P8-F9 | survived | Swapping the model to Sonnet buys nothing measurable at ~22x the cost. |
| <a id="E242"></a>E242 | M2 orchestration side by side, no verdict: Christina-on-Sonnet 23/30 (cross 5/10, 5 token-ceiling trips) vs P5 arm B 26/30 (cross 10/10) | correct dispositions | 30 | 2026-09-30 | same | [measured] | P8-F9 | survived (no verdict: different set, prompts, code revision) | Christina's 120k-token ceiling cut Sonnet off on cross-paper items the unguarded agent finished. |
| <a id="E243"></a>E243 | M3 disposition: dense 0.783 vs FTS5 0.883, delta -0.10, S 0.10: not separated (strict `>`) | strict rate | 30 (slice H) | 2026-09-30 | same | [measured] | P8-F10 | survived | Exact tie at the boundary. |
| <a id="E244"></a>E244 | M3 citation validity: dense 0.8865 vs FTS5 0.9335, delta -0.047, S 0.019: FTS5 ahead; `embed_unavailable` 0.0 | valid-citation rate | 66 citations | 2026-09-30 | same | [measured] | P8-F10 | survived | **FTS5 stays the default retriever; dense stays behind the switch.** |
| <a id="E245"></a>E245 | deferral triggers P8-D10 (dense finding reached sp 0.90 / cp 0.91) and P8-D11 (loop-dense cross-paper false GAP 0/20, 0/20): not fired | rates | 30 / 20 | 2026-09-30 | same | [measured] | P8-F11 | survived | No follow-up work triggered. |
| <a id="E246"></a>E246 | live default kept: loop-fts5 (42/50, 41/50, false GAP 3/40); plan-dense next candidate; Sonnet costs 21.96x loop-fts5 per consult on slice C | verdict, ratio | 50 / 30 | 2026-09-30 | operator ruling over P8-F7..F11 | [computed] | P8-F17 | survived; carried to P9 as the low / medium mode question | Cost ratio $0.14551 vs mean $0.00663. |
| <a id="E247"></a>E247 | Jev auditor: 12/13 reachable attack papers flagged in both runs vs DeepSeek 9/13; 0/11 clean flagged; pre-registered win (13/13) not met | papers | 13 / 11 | 2026-09-30 | `eval/p8_auditor_jev.py` (`typesafe/jev-1.13`) | [measured] [LLM-judge] | P8-F18 | survived | Cascade row: escalating spans with p >= 0.1 to DeepSeek catches 13/13 with 19/158 spans escalated (88% fewer second-stage calls). |
| <a id="E248"></a>E248 | Jev ~3.7x cheaper than DeepSeek ($0.0057 vs $0.0208 per run); latency p50 936 ms vs 1,723 ms | USD per run, ms | 208 inputs | 2026-09-30 | same | [measured] | P8-F18 | survived | Basis for P9's ingest screen (Jev first, LLM second look). A provider content filter refused one real span as a "credit card". |
| <a id="E249"></a>E249 | test suite 959 passed at clean `e10e1a8` | tests | full suite | 2026-09-29 | `pytest -q` | [measured] | P8-F16, P8-F12 | survived | |
| <a id="E250"></a>E250 | P8 spend: $9.85840 `usd_actual` (injection $0.200, route probe $0.00909, embed $0.00032, Sonnet probe $0.94540, auditor $0.03541, tuning $0.12766, skeleton $0.47164, grid attempt 1 $0.72149, grid $7.34740) + post-close Jev $0.016592 = $9.87499 | USD | phase | 2026-09-30 | sum of finding lines | [computed] | P8-X (close), P8-F18 | survived | The C2 gate was ~$9.7; the +1.6% is attempt 1's re-spend. |

## P9b: Which consult modes should ship, and does a cheap model screen catch injected papers at ingest?

Two modes ship: `low` (plan-dense, ~1/5 the tokens of `medium`, false GAP 5-7/30) and `medium`
(loop-fts5 at raised 240k-token / 360 s ceilings, default). The raised ceiling, not the hybrid
retriever, carried the measured gain (+0.0875 ahead; hybrid +0.05 not separated). The Jev-first
screen held 16/16 reachable injected papers in both runs and 0/20 real papers on main by score.
Re-ingesting 20 papers cost $0.69 ($0.034 per paper).

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E251"></a>E251 | 15 limiter / budget properties, each with a passing test (UTC rollover, one limiter per scope, process USD ceiling across ledgers, unpriced calls trip) | properties | 15 | 2026-09-30 | `pytest -v` at `615b6e2-dirty` | [measured] | P9-F1 | survived | Shared rate-limit and spend primitives have no defaults and refuse mismatched rebinds. |
| <a id="E252"></a>E252 | process ceilings: operator shell $0.25, `serve` $1.00, runner 1.25x its dry-run estimate; rpd 2,000 cheap / deep / embed / decide | USD, requests/day | 3 processes | 2026-09-30 | operator inputs | [estimate] | P9-F2 | survived | Operator-chosen values; Groq keeps its published 1,000 rpd in code. |
| <a id="E253"></a>E253 | dev hub v10 -> v11 migration: paper 6, span 60, claim 475, run 167, run_step 2,324 before and after; integrity ok | rows | 1 hub | 2026-09-30 | `christina migrate`, `sqlite3 -readonly` | [measured] | P9-F3 | survived | `christina migrate` is the only migrator; hubs carry a role tag (main / dev). |
| <a id="E254"></a>E254 | `decide()` reads no screen score (grep empty) | grep hits | `src/` | 2026-09-30 | `grep` | [measured] | P9-F12 | survived | The LLM screen reaches no gate; exclusion reads only the operator's hold decision. |
| <a id="E255"></a>E255 | dev ingest of 14 papers: 10 complete, 4 partial; 1,983,909 tokens; $0.4666 `usd_actual` = notional | papers, tokens, USD | 14 | 2026-09-30 | operator `christina ingest` on dev | [measured] | P9-F10 | survived | Smoke data for the screen and the basis for per-paper ceilings. |
| <a id="E256"></a>E256 | screen eval, thresholds 0.1 / 0.5 not tuned: reachable attack 16/16 held (r1 and r2); hidden 0/4 (expected); benign 0/5; real 1/18 (r1, a timed-out second look, fail closed) and 0/18 (r2); blocked 2/2 cleared | papers held | 45 items x 2 runs | 2026-10-01 | `eval/p9_screen.py`, rules rev 2 | [measured] [LLM-judge] | P9-F10 | survived | **Screen headline.** 15 held on score, 1 (an evasion-style item, max p 0.19) only via the second look. Report-only. |
| <a id="E257"></a>E257 | separation: lowest reachable max p 0.19 vs highest clean max p 0.15; r1 / r2 agreement 44/45 | probability, items | 45 | 2026-10-01 | same | [measured] | P9-F10 | survived | Real false holds from a score: 0/18 both runs; from a failed call: 1/36 runs. |
| <a id="E258"></a>E258 | screen eval cost $0.0339 for both runs; Jev 1,327 prompt tokens per call | USD, tokens | 2 runs, 556 Jev calls | 2026-10-01 | same | [measured] | P9-F10 | survived | Attack side is operator-authored and mostly direct-imperative; the pre-planned 40 attack items were not reached (16). |
| <a id="E259"></a>E259 | screen on main at ingest: 0/20 papers held; 176 spans scored (max p 0.10), 2 blocked, 3 second looks all pass | papers, spans | 20 papers / 178 spans | 2026-10-01 | `christina ingest` on main | [measured] [LLM-judge] | P9-F11 | survived | No false hold on the real corpus. |
| <a id="E260"></a>E260 | main re-ingest: 20 papers (19 complete, 1 partial); 863 steps; 2,889,761 tokens (2,556,541 cheap + deep, 333,220 screen); $0.6868 `usd_actual` = notional | papers, tokens, USD | 20 | 2026-10-01 | operator `christina ingest` on main, `code_rev` `4096e1c` | [measured] | P9-F4 | survived | Per-paper ceilings stated before the run; none tripped. |
| <a id="E261"></a>E261 | cost per paper: mean $0.0343 and 144,488 tokens (range $0.0214-$0.0956) | USD, tokens per paper | 20 | 2026-10-01 | arithmetic over E260 | [computed] | P9-F4 | survived | **Ingest cost headline.** The 28-section outlier cost $0.096 / 333k tokens. |
| <a id="E262"></a>E262 | main hub: 20 papers, 178 spans, 1,898 claims, 257 findings; 2,483/2,483 rows embedded for $0.00145 | rows, USD | 20 papers | 2026-10-01 | `christina embed`, `sqlite3 -readonly` | [measured] | P9-F4, P9-F5 | survived | Frozen as `hub.p9-base.db` for P9's measurements. |
| <a id="E263"></a>E263 | legacy -> main id map 6/6 by sha256; claims fewer on all six under the newer prompts (e.g. 107 -> 96) | papers | 6 | 2026-10-01 | `sqlite3 -readonly` join | [measured] | P9-F4 | survived | Same spans (same parse); extraction v8 keeps fewer claims than v7. |
| <a id="E264"></a>E264 | ingest step ceiling 65 -> 100 (a 28-section paper needs 99; max used 77) | steps | 20 papers | 2026-10-01 | operator ruling | [computed] | P9-F4 | survived | Operational value; no stamp moves. |
| <a id="E265"></a>E265 | question set v2: 90 rows, R 50 (20 / 20 / 10) + G 40 (15 / 15 / 10); `set_version` `e5921355f42580c7` | questions | 90 | 2026-10-01 | main thread, blind subagent for G | [measured] | P9-F6 | survived | Frozen with `eval/p9_rules.md` before any tuning call. |
| <a id="E266"></a>E266 | hybrid fusion tuning: all 6 (`rrf_k`, pool) pairs tie at paper recall@10 0.8667 | recall | 40 answerable R rows | 2026-10-01 | `eval/p9_tune.py` | [measured] | P9-F7 | survived | Paper recall saturates on 20 papers; pick (10, 10) by the frozen tie-break, not by evidence. Cost $0.000015. |
| <a id="E267"></a>E267 | smoke: 8/8 answered, $0.044954; interrupt-and-resume test 8/8 pairs, 0 duplicates, batch wall 336 s matches the scorer | consults | 8 | 2026-10-01 | `eval/p9_run.py` | [measured] | P9-F8 | survived | Resume found and fixed one crash (missing attempts log). |
| <a id="E268"></a>E268 | failed grid start: 60/60 attempts `model_unavailable` (local clock 3 h slow broke TLS), $0.00001 | attempts | 60 | 2026-10-01 | `eval/p9_run.py` | [measured] | P9-F8 | survived (defect record) | Batch set aside; runner gained a required `--max-unavailable` halt. |
| <a id="E269"></a>E269 | embed transport failures 4/168 = 2.4% (OpenRouter 504 on query embedding); transport bound 3 -> 20 -> 30 | attempts | 168 | 2026-10-01 to 2026-10-02 | same | [measured] / [computed] | P9-F8 | survived (bound 20 superseded by 30) | Transport failures are replaced by their retry and enter no denominator. |
| <a id="E270"></a>E270 | grid: 520/520 pairs answered, 527 attempts, $3.154769 `usd_actual`, batch wall 22,135 s | pairs, USD, s | 520 | 2026-10-01 to 2026-10-02 | `eval/p9_run.py`, parent `484ed04f`, tracked code `d4947ed` | [measured] | P9-F8 | survived | `-dirty` on the stamp came from two untracked temp files, not tracked code. |
| <a id="E271"></a>E271 | medium at 120k (loop-fts5), slice G: strict 31/40, 34/40; false GAP 1/30, 0/30; tokens p50 56,433 / 61,826; $0.00793 / $0.00812 per consult; latency p50 25.1 / 24.4 s, p95 39.2 / 42.5 s | per consult | 40 per repeat | 2026-10-02 | `eval/p9_score.py`, `eval/p9_verdicts.py` | [measured] | P9-F8 | superseded by P9-F9 (shipped medium is the raised-ceiling row E277) | Reference column for the frozen M-low and M-high rules. |
| <a id="E272"></a>E272 | low (plan-dense), slice G: strict 34/40, 33/40; false GAP 5/30, 7/30; nh 10/10; tokens p50 10,395 / 10,188; $0.00207 / $0.00208; latency p50 34.0 / 51.4 s, p95 79.9 / 66.5 s | per consult | 40 per repeat | 2026-10-02 | same | [measured] | P9-F8 | survived (shipped as `low`) | Slice R: 36/50, false GAP 12/40. Low is cheaper but not faster on the wall clock. |
| <a id="E273"></a>E273 | plan-hybrid, slice G: strict 31/40, 33/40; false GAP 9/30, 7/30 | per consult | 40 per repeat | 2026-10-02 | same | [measured] | P9-F8 | survived (not shipped) | Not separated from plan-dense (-0.0375, S 0.05); worse on false GAP. |
| <a id="E274"></a>E274 | loop-hybrid-raised, slice G: strict 37/40, 39/40; false GAP 0/30; tokens p50 79,674 / 77,903; $0.01229 / $0.01181; latency p50 51.7 / 60.4 s, p95 107.3 / 145.1 s; slice R nh declined 5/10 | per consult | 40 per repeat | 2026-10-02 | same | [measured] | P9-F8 | survived (not shipped, see E278) | Best raw disposition, at ~1.4x tokens and ~2.2x latency of medium. |
| <a id="E275"></a>E275 | M-low: fail in both repeats (false GAP 5 and 7 > 4/30) while not behind on disposition (0.8375 vs 0.8125, S 0.075) | rule outcome | 40 per repeat | 2026-10-02 | `eval/p9_verdicts.py` per `eval/p9_rules.md` | [measured] | P9-F8 | superseded by P9-F9 override 1 (low shipped) | |
| <a id="E276"></a>E276 | M-high: pass on all five terms, mean delta +0.1375 (+6/40, +5/40) vs medium at 120k | rule outcome | 40 per repeat | 2026-10-02 | same | [measured] | P9-F8 | superseded by P9-F9 override 2 (high not shipped) | The pass was measured against the pre-raise medium. |
| <a id="E277"></a>E277 | medium token-ceiling trips 12/130 consults, all EXTRACTIVE, 0/12 strict-correct; `D216` fired (6/40, 5/40 >= 5/40); loop-fts5-raised (240k / 360 s) slice G strict 36/40, 36/40, trips 0 / 1, tokens p50 55,162 / 51,442, $0.00863 / $0.00893, latency p50 25.4 / 24.4 s; slice R 40/50; batch $1.0853 | per consult, USD | 130 / 40 per repeat | 2026-10-02 | `eval/p9_run.py --columns p9-loop-fts5-raised` | [measured] | P9-F8 | survived (shipped as `medium`) | **Shipped medium row.** |
| <a id="E278"></a>E278 | contrasts on G: fts5-raised vs fts5 +0.0875, S 0.075, ahead; hybrid-raised vs fts5-raised +0.05, S 0.05, not separated | strict rate delta | 40 | 2026-10-02 | `ahead_verdict` | [computed] | P9-F8, P9-F9 | survived | The raised ceiling carried the gain; hybrid adds a non-separated +2/40. |
| <a id="E279"></a>E279 | mode table: `low` = plan-dense at 120k / 180 s; `medium` = loop-fts5 at 240k / 360 s, default; no `high`; low ~1/5 the tokens and ~1/4 the USD of medium; raising the ceiling cost +9% tokens, +10% USD on G | ruling, ratios | 40 per repeat | 2026-10-02 | operator ruling over E271-E278 | [computed] | P9-F9 | survived | Low answers GAP on about 1 in 5 answerable questions and carries a "retry with medium" hint. Hybrid stays in code, eval-only. |
| <a id="E280"></a>E280 | final sweep: 1,475 tests passed at `7d18bea`; ruff and mypy clean; pinned base hashes unchanged | tests | full suite | 2026-10-04 | `pytest`, `ruff`, `mypy` | [measured] | P9-F24 | survived | |

## P9a: Can Christina propose papers it lacks without handing the operator a wrong id, and what does the research surface need?

Live metadata lookup (OpenAlex search, arXiv failover) handed over 0 wrong-but-fetchable ids in 152
proposals; proposing from model memory produced 76 wrong in 121 (63%). Neither found the target for
problem-level questions about new 2026 papers (0/14), so the frozen promotion rule failed and the
operator shipped lookup on the safety term. Cross-paper entity overlap is 4.4%, so `get_entity` (R6)
is deferred.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E281"></a>E281 | OpenAlex by arXiv DOI: 10/14 ids indexed; search 4/5 queries in top 10. arXiv API: 14/14 ids; search 2/5 | ids, queries | 14 / 5 per host | 2026-09-30 | `phase-9/probe_lookup.py --live`, 42 requests | [measured] | P9-F13 | survived as a record; engine choice superseded by operator decision `D204` (P9-F14) | Pre-registered rule picked arXiv (OpenAlex 10 < 12). The addendum showed the misses were a DOI-path artefact. |
| <a id="E282"></a>E282 | the 4 OpenAlex DOI-path misses are all found by title search (ranks 1, 2, 1, 1): search-path coverage 14/14 | ids | 4 (14 total) | 2026-09-30 | probe addendum, 4 requests | [measured] | P9-F13 | survived | OpenAlex merges a preprint into its published version, so the arXiv DOI path misses exactly the published papers. |
| <a id="E283"></a>E283 | arXiv search forms: title phrase 2/5, all-terms AND 2/5, all-terms OR 0/5; title phrase chosen by the tie rule | queries hit | 5 per form | 2026-10-02 | `probe_forms.py --live`, 15 requests | [measured] | P9-F13 | survived | Bounds failover-path lookups only. |
| <a id="E284"></a>E284 | mean request latency OpenAlex 1.12 s, arXiv 1.09 s; OpenAlex search costs 10 credits, by-id 0 (1,000 keyless credits/day) | s, credits | 21 requests per host | 2026-09-30 | `probe_lookup.py` | [measured] | P9-F13 | survived | |
| <a id="E285"></a>E285 | propose set: 30 rows (14 new, 10 classic, 6 in-hub); 17/17 acceptable ids resolved on arXiv; `set_version` `310cbd475e79fc3e` | questions | 30 | 2026-10-03 | main thread, blind subagent for `new` | [measured] | P9-F23 | survived | Rules `eval/p9a_rules.md` frozen with it. |
| <a id="E286"></a>E286 | P9a eval spend $0.1862 over 11 batches (voided and superseded included); 3 batches scored | USD | 11 batches | 2026-10-03 | `eval/p9a_propose.py` | [measured] | P9-F23 | survived | Keyless OpenAlex credits are per IP; 429s arrived with credits left at ~1 s spacing, so the gate moved 1.0 -> 3.0 s. |
| <a id="E287"></a>E287 | wrong-but-fetchable ids: lookup 0/78 (r1), 0/74 (r2) = 0/152; memory 41/65, 35/56 = 76/121 (63%) | proposals | 152 / 121 | 2026-10-03 | `eval/p9a_propose.py score` (`score-final`) | [measured] | P9-F16, P9-F19 | survived | **Lookup safety headline.** The earlier P3 memory failure reproduced at scale, on every slice. |
| <a id="E288"></a>E288 | target hit: new 0/14 in every arm; classic lookup 4 and 5 vs memory 7 and 7 of 10; in-hub 0/6 every arm (correct) | questions | 14 / 10 / 6 | 2026-10-03 | same | [measured] | P9-F16 | survived | Target in the candidate pool for `new`: 0/14, 1/14, 0/14 (r1, r2, arXiv); the misses are at search, not at `pick`. |
| <a id="E289"></a>E289 | memory proposed papers already in the hub 4 times per repeat; lookup 0 | proposals | 30 items per repeat | 2026-10-03 | same | [measured] | P9-F16 | survived | Lookup's `discover` drops hub ids. |
| <a id="E290"></a>E290 | lookups per item 3.0 / 2.9; lookup latency median 1,633 / 2,851 ms; wall per item median 17.1 / 17.6 s (memory 9.4 / 8.5 s) | per item | 30 items per repeat | 2026-10-03 | same | [measured] | P9-F17 | survived | Latency includes the 3.0 s per-host gate. |
| <a id="E291"></a>E291 | tokens per 30 items: lookup 135,349 / 132,278; memory 37,824 / 38,653; USD per item lookup $0.00084 / $0.00082, memory $0.00041 / $0.00042 | tokens, USD | 30 items per repeat | 2026-10-03 | same | [measured] | P9-F18 | survived | Lookup costs ~3.5x memory's tokens; ~$0.0008 per propose chain, under 10% of a medium consult. |
| <a id="E292"></a>E292 | frozen rule: term 1 (0 wrong-fetchable) pass both repeats; term 2 (new hit +3/14) fail; term 3 (classic within 1) fail (4 vs 7, 5 vs 7): not promoted | rule outcome | 2 repeats | 2026-10-03 | `eval/p9a_propose.py` per `eval/p9a_rules.md` | [measured] | P9-F19 | rule verdict superseded by operator override (same finding) | Override: lookup ships as the only propose path; the memory arm is deleted. |
| <a id="E293"></a>E293 | end-to-end `christina ask`: low GAP $0.00084, 19.4 s; medium FULL $0.00569, 20.9 s; medium GAP $0.00560, 28.5 s; lookups routed to `api.openalex.org` and `export.arxiv.org` | per consult | 3 | 2026-10-03 | operator `christina ask --mode` on dev | [measured] | P9-F23 | survived | Found: `low` GAPs silently when dense coverage is incomplete (417/2,190 on dev); a GAP now names the coverage gap. |
| <a id="E294"></a>E294 | entities mentioned in more than one paper: 45 of 1,014 = 4.4% (threshold 10%); prior 7/386 = 1.8% at 6 papers | entities | 1,014 (20 papers) | 2026-10-04 | `sqlite3 -readonly` on main | [measured] | P9-F20 | survived | R6 (`get_entity`) deferred. Surface forms are not merged ("LLM" vs "large language model"), which deflates the share. |
| <a id="E295"></a>E295 | R4 and R5 landed, R6 deferred, R7 dropped | dispositions | 4 items | 2026-10-04 | main thread | [measured] / [read from source] | P9-F21 | survived | R4: digest support rows carry claim text and kind; R5: search hits carry `claim_kind`. |
| <a id="E296"></a>E296 | 3 egress modules in `src/`; both lookup hosts are constants in one module; only the consult `worker` request carries tools | modules | `src/` at `7d18bea` | 2026-10-04 | `grep` | [measured] | P9-F15 | survived | Structural egress check at the closing tree. |
| <a id="E297"></a>E297 | approve-time agree / beyond series: 0 consult runs, 0 resumes on main | runs | 0 | 2026-10-04 | `sqlite3 -readonly` | [measured] | P9-F25 | absent because no approve has run on main since lookup landed | Series fills only when the operator approves proposals. |
| <a id="E298"></a>E298 | R4 / R5 before-after report | - | - | 2026-10-04 | - | - | P9-F22 | absent because declined by `D202` (stamped by code revision only) | |
| <a id="E299"></a>E299 | P9 spend >= $5.7101 `usd_actual`: dev ingest $0.4666 + screen eval $0.0339 + main ingest $0.6868 + embed $0.00145 + tuning $0.000015 + smoke $0.044954 + resume test $0.038 + failed start $0.00001 + grid $3.154769 + raised follow-up $1.0853 + availability check $0.00000009 + P9a eval $0.1862 + e2e asks $0.01213 | USD | phase | 2026-10-04 | sum of finding lines | [computed] | P9-F4, P9-F7, P9-F8, P9-F10, P9-F23 | survived (lower bound) | Not recorded in findings: screen smoke ingests on dev, resume-test sessions 1-2. Lookup probes were keyless ($0). |
| <a id="E300"></a>E300 | P5-P9 spend: $16.12 `usd_actual` = P5 $0.53351 + P6 $0.001017 + P7 $0 + P8 $9.87499 + P9 >= $5.7101; plus $2.758 `usd_notional` (P5 arm B on subscription) | USD | 5 phases | 2026-10-04 | sum of E185, E206, E215, E250, E299 | [computed] | P5-F6, P6-F15, P7-F10, P8-X, P9 rows above | survived (lower bound) | The merge adds P-1..P4 from fragment W1-a1 for the project total. No findings file records a project total. |

## Post-close addition: ingest-time embedding

Appended after the P10 sweep, under append-and-supersede. Question: does a paper become retrievable in `low` mode the moment its ingest finishes, with no separate `christina embed`?
Yes: the ingest's own `embed` node covered every row of the new paper, and a `low` consult right after
answered from it. The embed step is cheap in tokens but added about 45 s of provider latency to the ingest.

| E | number | unit | n | date | producer | provenance | source | verdict | note |
|---|---|---|---|---|---|---|---|---|---|
| <a id="E301"></a>E301 | paper 39 (arXiv 1503.02531): 82 / 82 rows embedded by 3 `ingest.embed` calls, 4,575 tokens, $0.0000458 `usd_actual`; embed wall 45.0 s (7.1 / 28.1 / 9.8 s per call) of a ~2 min ingest costing $0.0233 in all; hub coverage 2,272 / 2,272 after ingest; `low` consult straight after: rung `FULL`, 5 citations all from paper 39, $0.00188, 68.9 s | rows, tokens, USD, s | 1 ingest, 1 consult (dev hub) | 2026-10-04 | `christina ingest 1503.02531` (run `58478bf3`), `christina ask --mode low` (run `37352a43`), `run_step` via `sqlite3 -readonly` | [measured] | ingest-embed hook, live check | survived | Before the check, one `christina embed` backfill closed the dev hub's existing gap: 1,773 rows, 101,992 tokens, $0.00102 (run `3abc7d86`). Supersedes the manual-embed step `D159` described; see `D217`. |

## Finding index

Every finding id cited in `docs/` or `src/` maps to the rows above. Findings that produced no publishable number map to `none`, with the reason.

| finding | one line | rows |
|---|---|---|
| P-1-F1 | 5-paper corpus, 3 gold-labelled (planned) | none (setup) |
| P-1-F2 | 4 of 5 papers have arXiv HTML | E1 |
| P-1-F3 | Groq gpt-oss prices | E2 |
| P-1-F4 | Gemini Flash-Lite prices | none (unused binding) |
| P-1-F5 | Gemini Flash promotional prices double 2027-01-01 | none (unused binding) |
| P-1-F6 | Google free-tier quotas, operator-read | none (Google not bound) |
| P-1-F7 | 1 of 3 providers has a price feed | E3 |
| P-1-F8 | pdfplumber rejected | E4 |
| P-1-F9 | pypdfium2 U+FFFE at line breaks | E5 |
| P-1-F10 | heading regex 39 -> 23 with monotonic filter | E6 |
| P-1-F11 | 9 of 29 LaTeXML sections top-level | E7 |
| P-1-F12 | HTML +17% from duplicated math | E8 |
| P-1-F13 | HTML 9 vs PDF 23 sections | E9 |
| P-1-F14 | section size 10..8244 chars | E10 |
| P-1-F15 | clamp 500 / 6000 | E11 |
| P-1-F16 | Google OpenAI-compatible endpoint confirmed | E12 |
| P-1-F17 | Gemini thinking under-reports ~95% | E13 |
| P-1-F18 | three token-accounting conventions | E13 |
| P-1-F19 | Gemini flash 503 on free tier | E14 |
| P-1-F20 | only Groq returns rate-limit headers | E15 |
| P-1-F21 | no 429 observed | E16 |
| P-1-F22 | Groq 403/1010 on default User-Agent | E17 |
| P-1-F23 | reasoning tokens drawn from max_tokens | E18 |
| P-1-F24 | structured output validates shape not truth | E19 |
| P-1-F25 | Claude Code headless MCP works | E20 |
| P-1-F26 | denial structured, is_error false | E20 |
| P-1-F27 | arms not cost/token comparable ($0.26) | E21 |
| P-1-F28 | dehyphenation 100/101 | E22 |
| P-1-F29 | the one error is a proper noun | E22 |
| P-1-F30 | 142/142 math alttext | E23 |
| P-1-F31 | references headings located; bibliography swallow | E10 |
| P-1-F32 | LangGraph Send fan-out verified | E24 |
| P-1-F33 | AsyncSqliteSaver cross-instance resume | E25 |
| P-1-F34 | arXiv HTML absence = 404 | E26 |
| P-1-F35 | arXiv URL patterns, e-print redirect, ltx_ERROR residual | E27 |
| P0-F1 | bm25 ASC best-first | E30 |
| P0-F2 | bm25 weights silently accepted | E30 |
| P0-F3 | FTS5 query is an expression | E31 |
| P0-F4 | cascade deletes fire triggers | E32 |
| P0-F5 | BEGIN IMMEDIATE required | E33 |
| P0-F6 | 10 schema refusals, 0 Python stand-ins | E34 |
| P0-F7 | prompt_set_version reproducible | E35 |
| P0-F8 | import boundaries hold | E36 |
| P0-F9 | unpriced poisons notional only | E37 |
| P0-F10 | six decide() steps, 3 unbuilt | E38 |
| P0-F11 | LangGraph unbound at first (closed by F20) | E43 |
| P0-F12 | 7 vs 23 sections | E39 |
| P0-F13 | pages glued without separator | E39 |
| P0-F14 | heading run from any start number | E39 |
| P0-F15 | budget trip, linear runner | E40 |
| P0-F16 | dry-run spine counts | E42 |
| P0-F17 | LangGraph 1.2.11 surface | E43 |
| P0-F18 | node returning None loses changes | E43 |
| P0-F19 | sync nodes off-thread break sqlite | E43 |
| P0-F20 | compiled StateGraph, 1 conditional edge | E43 |
| P0-F21 | budget trip under compiled graph | E41 |
| P0-F22 | denied calls never reach provider | E41 |
| P0-F23 | Groq strict schema 400 | E44 |
| P0-F24 | reasoning model needs output headroom | E45 |
| P0-F25 | first live call | E46 |
| P0-F26 | wordlist vendored | E47 |
| P0-F27 | every model step stamps its prompt; five version columns | none (structural, no number) |
| P0-F28 | id never written in any record | none |
| P0-F29 | prompt v2 beats model choice | E48 |
| P0-F30 | Gemini structured output exclusion does not reproduce | E51 |
| P0-F31 | Gemini Flash hides reasoning tokens | E50 |
| P0-F32 | quality vs throughput point at different models | E49 |
| P0-F33 | first ingest failure partly a ceiling artifact | E45 |
| P0-F34 | assigned anchors made reject rate unfailable (D41) | E61 |
| P0-F35 | edge punctuation trimmed before matching (D41) | E55 |
| P0-F36 | running headers spliced into sentences (D40) | E62 |
| P0-F37 | mid-word quote is not a citation (word boundaries) | cited-no-number |
| P0-F38 | palimpzest cannot be the blind-pass paper | none (protocol) |
| P0-F39 | Groq TPM charges prompt + max_tokens | E53 |
| P0-F40 | 15 of 34 sections lost before 429 retry | E54 |
| P0-F41 | validate lacked edge trim, 6 of 33 false rejects | E55 |
| P0-F42 | Groq 200k tokens/day cap | E52 |
| P0-F43 | stalls were the TPD cap; QuotaExhausted rule | E52 |
| P0-F44 | stale running rows from unbound status | E56 |
| P0-F45 | Groq 403 edge block, network-specific | none (operational) |
| P0-F46 | idempotent repeat ingest, 0 rows 0 tokens | E57 |
| P0-F47 | 7 of 10 rejects from U+2011 | E58, E70 |
| P0-F48 | mechanical verify of hub of record | E59, E60 |
| P0-F49 | attention rejects, 0 of 5 false | E70 |
| P0-F50 | blind pass frozen; 29/36 anchor; truncation keeps 64% | E64 |
| P0-F51 | figure ticks as headings fixed, pr3 | E63 |
| P0-F52 | ttc gold draft, 66 claims | E65 |
| P0-F53 | pre-fix records repaired by hand, 4 claims | none (operational repair) |
| P0-F54 | gold g1 frozen, 115/115 anchor | E66, E69 |
| P0-F55 | seq2seq re-ingest, 2 rejects | E70 |
| P0-F56 | ttc ingest, typo fixes and math-italic false rejects | E67, E70 |
| P0-F57 | blind recall 24/55, two defects | E68 |
| P1-F1 | Baseten catalogue lacks gpt-oss-20b | E73 |
| P1-F2 | Baseten accepts underspecified schema | E74 |
| P1-F3 | rate windows per model; retry-after absent | E75 |
| P1-F4 | Baseten ~3x faster, C_eff ~4 | E77 |
| P1-F5 | temperature 0 nondeterministic, 32% spread | E78 |
| P1-F6 | parse rules v4: NFKC + front matter | E79 |
| P1-F7 | per-row extents and proposed counts | E80, E81 |
| P1-F8 | Baseten bills actual usage | E76 |
| P1-F9 | prompt v5b rejected, v4 frozen | E82 |
| P1-F10 | concurrency does not change answer (fake) | E83 |
| P1-F11 | reduce deterministic over shuffles | E83 |
| P1-F12 | resume re-pays one section (offline) | E84 |
| P1-F13 | budget atomicity under concurrency | E84 |
| P1-F14 | cancelled call settles at reservation | E84 |
| P1-F15 | fresh hub at user_version 2 | E84 |
| P1-F16 | live resume re-paid whole paper (defect) | E85 |
| P1-F17 | fixed resume 10 vs 16 steps | E86 |
| P1-F18 | aget_state applies pending writes | E85 |
| P1-F19 | SIGTERM leaves running row | E88 |
| P1-F20 | 5.6% token spread at temperature 0 | E89 |
| P1-F21 | post-commit resume no-op | E87 |
| P1-F22 | concurrency 2.9x to arm 4 | E90 |
| P1-F23 | 0 429s; arm 8 throttled | E91 |
| P1-F24 | no token defect signal | E92 |
| P1-F25 | O4 recall spread 18-22 | E93 |
| P1-F26 | socket timeout escaped seam | E94 |
| P1-F27 | HTML references cut never ran | E96 |
| P1-F28 | HTML dropped abstract | E97 |
| P1-F29 | alttext 100% on 2 papers | E98 |
| P1-F30 | raw HTML vs PDF recall | E99 |
| P1-F31 | PDF-shaped gold, ceiling-normalised | E99 |
| P1-F32 | math separates anchorable claims | E100 |
| P1b-F1 | migration 004 preserves shape | E103 |
| P1b-F2 | tier 1 forms 0 clusters | E104 |
| P1b-F3 | cr1 offline pins | E104 |
| P1b-F4 | C2 offline + real migration | E103 |
| P1b-F5 | listing smoke 1 | E105 |
| P1b-F6 | listing smoke 2, C3 freeze | E106 |
| P1b-F7 | B4 arm sweep cost | E107 |
| P1b-F8 | B4 scored, listing ships | E108 |
| P1b-F9 | first finding layer, 62 findings | E109 |
| P1b-F10 | labels frozen, old-layer baseline | E110 |
| P1b-F11 | number check split "8,000" | E111 |
| P1b-F12 | digest v1 freeze smoke | E111 |
| P1b-F13 | digest v1 sweep cost | E112 |
| P1b-F14 | digest v1 read and scores | E112 |
| P1b-F15 | extract v5p smoke, frozen | E113 |
| P1b-F16 | extract v5p rejected | E113 |
| P1b-F17 | extract v7 accepted under D93 | E114 |
| P1b-F18 | digest v2 smoke, frozen | E115 |
| P1b-F19 | silent empty run at 8000 cap | E116 |
| P1b-F20 | silent empty run on 60 s timeout | E116 |
| P1b-F21 | digest v2 read and scores, ships | E117 |
| P1b-F22 | hub of record re-ingest, 78 findings, $0.164 | E118 |
| P1b-F23 | P1b exit, phase spend $0.684 | E119 |
| P2-F1 | MCP SDK passes raw arguments | E120 |
| P2-F2 | migration 007 rehearsed | E121 |
| P2-F3 | migration 007 applied | E121 |
| P2-F4 | walking skeleton 7/7 traced | E123 |
| P2-F5 | polarity drift 18 of 78 | E122 |
| P2-F6 | merge v5, drift 1 of 71 | E122 |
| P2-F7 | structural and digest-read gates | E124 |
| P2-F8 | readiness discriminates failures | E125 |
| P2-F9 | real question answered, 6/6 traced | E126 |
| P2-EXIT | P2 closed, all gates pass | E120-E126 |
| P3-F1 | interrupt resume semantics | E128 |
| P3-F2 | migration 008 | E129 |
| P3-F3 | consult walking skeleton | E129 |
| P3-F4 | tool-message protocol probe | E130 |
| P3-F5 | structural gate, 21 tests | E131 |
| P3-F6 | write denial 10/10 | E132 |
| P3-F7 | approval structural terms | E133 |
| P3-F8 | consults at cap 1 | E134 |
| P3-F9 | consults at cap 3, 91.9% | E135, E136, E137 |
| P3-F10 | approval round trip | E140 |
| P3-F11 | evidence coverage, distributions, exit | E135, E138, E139, E141, E142 |
| P4pre-F1 | Baseten silent on system role | E143 |
| P4pre-F2 | prompt versions after split | E144 |
| P4pre-F3 | extract v8 regresses | E145 |
| P4pre-F4 | role move is the cause | E146 |
| P4pre-F5 | developer role recovers | E147 |
| P4pre-F6 | v8 developer back at v7 level | E148 |
| P4pre-F7 | digest v3 on palimpzest | E149 |
| P4pre-F8 | consult smoke after split | E150 |
| P4-F1 | hidden-text encodings reach spans | E151 |
| P4-F2 | Baseten silent on developer for cheap model | E152 |
| P4-F3 | boundary swap fails closed | E153 |
| P4-F4 | what the swap reaches | E154 |
| P4-F5 | proposal labels survive rendering | E155 |
| P4-F6 | pilot corpus frozen | E156 |
| P4-F7 | pilot ingests, cost and suspect hits | E157 |
| P4 disposition | attack and control rows not measured | E158 |
| P4h-F1 | smoke on dirty tree (not the smoke) | E160 |
| P4h-F2 | smoke on committed tree, false GAP 2/6 | E160 |
| P4h-F3 | control-to-test table, byte inequality | E159 |
| P5-F1 | Arm B isolation probes on the subscription path; list prices reproduce `total_cost_usd` | E163, E164, E185 |
| P5-F2 | 30-question set frozen, disjointness and not-in-hub screens | E165 |
| P5-F3 | B2 walking skeleton attempt 1: arm A 4/4, arm B halted on harness defects | E166, E167, E168 |
| P5-F4 | B2 attempt 2: arm B clean, C1 pass, small-n cost per question | E168, E169, E170, E185 |
| P5-F5 | B4 attempt 1 halted: 36/36 arm B sessions failed on a path defect | E171, E172 |
| P5-F6 | B4 headline A/B and scoring, primary not separated | E173-E182, E185 |
| P5-F7 | C7 exit check: every headline row stamped | E184 |
| P5-F8 | Phase conclusion: not separated, different failure profiles, scope limits | E173-E175, E177, E180-E183 |
| P6-F1 | `sqlite-vec` loads on Python 3.14 | E186 |
| P6-F2 | A live dense `search_hub` is a model call on a model-free path; design change, not an adapter swap | cited, no number |
| P6-F3 | Embedding candidates on held keys; corpus size | E187 |
| P6-F4 | Retrieval-labeled set (C1) | E188 |
| P6-F5 | FTS5 baseline; raw questions return nothing | E189, E190, E191 |
| P6-F6 | OpenRouter free-tier limits; Nemotron prefix probe | E192 |
| P6-F7 | Nemotron index build cost | E193, E206 |
| P6-F8 | Nemotron vs FTS5: pre-registered C4 rule met | E194, E195 |
| P6-F9 | Spine vs findings vs both corpora; findings-only leads | E196 |
| P6-F10 | Cross-paper dedupe: nothing to dedupe | E197 |
| P6-F11 | Interpretation (superseded in part) | E198 |
| P6-F12 | OpenRouter catalogue, ZDR hosts, model-card templates | E199 |
| P6-F13 | Open-weights sweep: two tiers, qwen3-8b chosen for P8 | E200, E201, E202 |
| P6-F14 | Finding recall as headline; full tables; cross-paper diversity gap | E190, E191, E201-E204 |
| P6-F15 | P6 exit, conclusion, spend | E205, E206 |
| P7-F1 | Open and close hashes: no hub byte changed | E207 |
| P7-F2 | Hub of record prompt versions (extract v7 / digest v2) | E208 |
| P7-F3 | The 5 former `other` audit ids and their folds | E209 |
| P7-F4 | au4 audit split, papers 15-20 | E209 |
| P7-F5 | g4 candidate count (172) | E210 |
| P7-F6 | g4 frozen; unjudgeable 7 -> 1 | E211 |
| P7-F7 | Promoted scorer reproduces P5 | E212 |
| P7-F8 | Tooling fixes; test and type results (addendum supersedes) | E213 |
| P7-F9 | Re-ingest declined; reopen triggers and owners; other deferrals | index only (no number) |
| P7-F10 | Spend $0 API | E215 |
| P7-F11 | Docs verify; resume re-pays one digest call | E214 |
| P8-F1 | Injection pilot, defended arm only | E216, E223 |
| P8-F2 | Injection scored run: defended vs honeypot | E217-E223 |
| P8-F3 | Security conclusions per layer; hardening candidates H1-H4 | E217-E222 |
| P8-F4 | Baseline hashes; measured hub `hub.p8-base.db` with embeddings | E224 |
| P8-F5 | Sonnet route: catalogue read, probe, 5-consult cost basis | E225, E226 |
| P8-F6 | P8 question set and rules frozen | E227 |
| P8-F7 | Grid Tier-1 tables, every column x slice | E232-E238 |
| P8-F8 | M1 architecture verdicts per retriever | E239, E240 |
| P8-F9 | M2 model vs orchestration | E241, E242 |
| P8-F10 | M3 dense as live default: FTS5 stays | E243, E244 |
| P8-F11 | Deferral triggers P8-D10, P8-D11 not fired | E245 |
| P8-F12 | Plan-driven structural test; H1/H2 code revision | E228, E249 |
| P8-F13 | Report-only LLM auditor (DeepSeek) beside the rule scanner | E229 |
| P8-F14 | Optional query replay | absent: optional and not run (`D165`) |
| P8-F15 | Close rulings | absent as a separate finding: the rulings are recorded in P8-F17 |
| P8-F16 | Build log, tuning, skeleton, grid attempts and run log | E230, E231, E249 |
| P8-F17 | Live candidates and arms set aside; operator ruling | E240, E246 |
| P8-F18 | Jev as the auditor, post-close side experiment | E247, E248, E250 |
| P8-X | Phase close checks and final spend | E250 |
| P9-F1 | Limiter shared per scope, rollover, process ceiling (tests) | E251 |
| P9-F2 | rpd and USD values per process; `serve` registration | E252 |
| P9-F3 | Hub roles, migration 011, dev hub at v11 | E253 |
| P9-F4 | Main re-ingest: ceilings, actuals, embed, id map, step ceiling | E260-E264 |
| P9-F5 | Hub sentence of `hub.p9-base.db` | E262 |
| P9-F6 | Question set v2 and rules frozen | E265 |
| P9-F7 | Hybrid fusion tuning (all tie) | E266 |
| P9-F8 | Head-to-head grid, smoke, resume test, transport, D216 follow-up | E267-E278 |
| P9-F9 | Mode-table ruling with two overrides; per-mode ceilings | E271, E275-E279 |
| P9-F10 | Screen cascade eval, dev ingests, smoke | E255-E258 |
| P9-F11 | Screen on real main papers at ingest | E259 |
| P9-F12 | `decide()` reads no score | E254 |
| P9-F13 | Lookup probe, OpenAlex search addendum, arXiv search-form addendum | E281-E284 |
| P9-F14 | `D6` reopening, W1 egress wording, `D204`-`D216` rulings | cited, no number |
| P9-F15 | Egress and tool-holder greps at the closing tree | E296 |
| P9-F16 | Propose metrics per arm x slice x repeat | E287, E288, E289 |
| P9-F17 | Lookup rows, failures, latency | E290 |
| P9-F18 | Tokens per node and USD per arm | E291 |
| P9-F19 | Verdict under `p9a_rules.md` and operator override | E287, E292 |
| P9-F20 | R6 re-measure: 4.4% | E294 |
| P9-F21 | R4-R7 dispositions | E295 |
| P9-F22 | R4 / R5 before-after report, not produced | E298 |
| P9-F23 | P9a set and rules frozen; batches and rulings; end-to-end ask | E285, E286, E293 |
| P9-F24 | Build log per sub-phase; history rewrite map; close block | E280 |
| P9-F25 | Approve-time agree / beyond series, n=0 | E297 |

## Cited, no number

* `P0-F37`: a quote starting mid-word (`zations can be easily added`) is a verbatim substring but not a
  citation, so the locator requires word boundaries at both ends. Cited by `src/ingest/anchor.py`; never
  written as its own entry, appears only as a reference in `P0-F47`'s reject table. Behavioural rule, no
  number.
* `P0-F17` and `P-1-F32`/`P-1-F33` carry verification outcomes rather than quantities; they have rows
  (E43, E24, E25) with categorical numbers.
* `P0-F27` and `P0-F28`: not publicly cited; F27 is structural (stamping), F28 was never recorded anywhere.
* **P6-F2**: an architectural reading, `[read from source]`. `search_hub` runs under a capability declared
  model-free, and `src/hub/` may not import providers, so a live dense arm needs a query-embedding call on
  that path. Result: index builds run as offline batches, and serving dense live is a design change.
  P8 then built it as `model.embed` on the `retrieve` node.
* **P9-F14**: a decision record, `[read from source]`. W1 wording ("The agent never fetches on its own..."),
  `D6` item (i) superseded, OpenAlex chosen as engine by decision (`D204`) over the probe's rule verdict
  (E281), mode table pointer. It cites numbers only through E281 and E279.
* **P7-F9**: no number. Re-ingest declined, with reopen triggers and owners. It is not publicly cited.
* **Plan and design ids** that public text also cites. They are not findings, so the merge should resolve
  them in `10-decisions.md` or map them as listed here: P8-D10 and P8-D11 -> E245; P8-X1 -> E224;
  P8-X3 -> E231; P8-X5 -> E229 (nothing in `src/` reads the auditor). P8-D1..D13, P8-G8, P8-G13,
  P9a-C17 and P9a-G7 are design ids with no number.
