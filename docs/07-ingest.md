# Ingest

Goal: how one paper becomes a page-anchored record in `hub.db`.  
*Requirements: `01-architecture.md` for the component map. Code: `src/ingest/`, `src/cli.py` (`ingest`).*  

---

## I. Target and source acquisition

`christina ingest <target>` takes an arXiv id (`2401.12345`, `cs/0101027`, `arxiv:` prefix or
`arxiv.org/abs/` URL accepted) or a local file path. Ceilings are required flags
(`--max-steps`, `--max-wall-s`, `--max-tokens`; `--max-usd` optional). A spawned ingest from an approved
consult gets `CHRISTINA_INGEST_MAX_*` instead.

The `fetch` node is the only ingest egress. `decide()` allows it only when the tool's target is
byte-identical to the operator's target, written once before the graph starts (`03-security-model.md`
§IV). The arXiv fetcher (`src/providers/arxiv.py`) tries formats in a fixed order, first success wins,
never model-chosen (`D22`):

| order | format | URL | parsed | span `locator_kind` |
|---|---|---|---|---|
| 1 | HTML (LaTeXML) | `arxiv.org/html/<id>` | yes, `beautifulsoup4` + `lxml` | `section` |
| 2 | LaTeX source | `arxiv.org/e-print/<id>` | no reader; skipped (`PARSEABLE`) | n/a |
| 3 | PDF | `arxiv.org/pdf/<id>` | yes, `pypdfium2` (`D30`) | `page` |
| local | `.html` / `.htm`, else PDF | operator file | as above | as above |

In practice an arXiv target lands as HTML when arXiv has rendered it, else PDF. A redirect off
`arxiv.org` is refused before the body is read (`D193`). The winner is stamped as
`paper.source_format`, which is answer-affecting: two ingests of one paper in different formats are two
experiments. Whether HTML beats PDF on extraction quality is unsettled
([E99](EVIDENCE.md#E99), `D45`).

`--from-cache` re-ingests the cached `data/arxiv/<id>.html` (else `.pdf`) with no network. `dedupe`
then checks the file's sha256 against the hub; a hit ends the run unless `--replace`.

---

## II. Parse rules

`parse` (`src/ingest/parse.py`, `PARSE_RULES_VERSION`) turns the file into one `doc_text` string plus
spans that slice it exactly (`D21`). It is pure code, no model.

| rule | effect | id |
|---|---|---|
| dehyphenation | document evidence first, vendored wordlist second | `D32` |
| HTML math | keep the LaTeX `alttext`, drop the rendered form | `D33` |
| references | truncate at the first references heading | `D34` |
| running headers / footers | stripped from PDF before `doc_text` | `D40` |
| front matter | text before the first heading is its own section | `P0-D1` |
| hidden text | hidden HTML (`display:none`, `font-size:0`, same colour, ...) and invisible PDF text are dropped and recorded as `suspect_span(rule='hidden_text')` | `D121`-`D123` |

No spans means no paper: `parse` fails the run. `split` (`src/ingest/split.py`) cuts sections per
format, clamped by required `CHRISTINA_SECTION_CHAR_FLOOR` / `_CEILING`, and stamps `split_strategy`
(`D26`).

---

## III. Screen, hold and review

`screen` sits between `parse` and `split` (`D185`). It scores every span for injected instructions
before any extract spend.

```txt
span ---> Jev (model.decide, decide tier) ---> p
            |  non-fatal failure: retry once, then fail the ingest
            |  provider content-filter 403: span "blocked"
            v
route(), pure (D186):
  max p >= hold_at (0.5)               -> held('score')
  look_at (0.1) <= p < hold_at, blocked -> second look (cheap tier, yes/no)
  else                                  -> pass
second look not cleared               -> held('second_look' | 'blocked')
```

Scores land in `span_screen`; a hold lands in `paper_hold`, both inside the persist transaction. A held
paper is fully ingested but excluded from search (`D187`). The score never reaches `decide()`
([E254](EVIDENCE.md#E254)); a hold is routing to the operator, not a model gate. The operator releases or
drops each hold with `christina review` (TTY only, never over MCP, `D188`).

| measurement | result |
|---|---|
| reachable injected papers held | 16/16 in both runs ([E256](EVIDENCE.md#E256)) |
| real papers held on main | 0/20 ([E259](EVIDENCE.md#E259)) |
| screen eval cost | $0.0339 for two runs, 556 Jev calls ([E258](EVIDENCE.md#E258)) |

---

## IV. Fan-out extract

`split` dispatches one `extract_section` worker per section through LangGraph `Send`, bounded by an
`asyncio.Semaphore(CHRISTINA_FANOUT_LIMIT)`. Each worker makes two calls, both through the executor:

* `extract` (deep tier, `D39`, strict JSON schema): claims, methods, entity mentions, each with a local
  span index and a verbatim quote. The model names an index from a numbered menu, never an id.
* `summarize` (cheap tier): a prose teaching summary of the section.

A provider failure or a denial holds that section (`ingest_section.status='held'`) and the paper ships
`partial`; a fatal failure (auth, quota) aborts the run. The budget is one `TrajectoryBudget` per run
from the ceilings above; a trip denies further calls and marks the run `partial`. Workers are
checkpointed per section, so `--resume <run_id>` re-pays only unfinished sections
([E86](EVIDENCE.md#E86)); resume semantics are in `05-failure-and-recovery.md` §V.

Concurrency buys 2.9x wall-clock up to 4 workers and nothing beyond, capped by the deep model's rate
limit ([E90](EVIDENCE.md#E90)).

---

## V. Anchoring: no span, no row

The model returns text; code finds where it is (`src/ingest/anchor.py`, `ANCHOR_RULES_VERSION`). A
quote is located in its span with whitespace, NFKC, hyphen and math-symbol folds (`D41`, `D90`,
`P0-D3`); the claim stores its own character extent. Then:

* `reduce` merges worker results in section order and dedupes on normalized keys (pure).
* `entity_link` folds mentions onto existing entities by normalization and exact match. No model merges
  entities.
* `scan` flags spans matching a rule list into `suspect_span`. Labelling only.
* `validate` drops any claim whose quote does not locate inside a span that slices `doc_text`, recording
  a `rejects` row. Proposed counts are kept as the reject-rate denominator (`P0-D5`).

On five papers, 38 of at least 557 proposed rows were rejected ([E70](EVIDENCE.md#E70)). Write
integrity is in `03-security-model.md` §V.

---

## VI. Consolidate, persist, embed, audit

| step | what it does | writes |
|---|---|---|
| `consolidate` | one `digest` call per paper (deep) groups claims into 8-14 findings a reader needs; one `merge` call per synthesized finding. Mechanical guards reject a finding whose support, numbers or polarity do not hold (`D52`, `D60`, `D67`) | nothing; findings go in state |
| `persist` | one transaction: `paper`, `doc_text`, spans, claims, methods, mentions, prose, findings, `span_screen`, `paper_hold`; then `rejects`, `suspect_span`, `ingest_section` (`D2`, `D5`) | the only spine writer |
| `embed` | after `persist`: embeds the new paper's `spine_fts` rows (held papers included, since dense coverage counts them) with `CHRISTINA_EMBED_MODEL`; idempotent by `content_sha256` (`D217`) | `embedding` |
| audit | `audit_paper` (`src/hub/audit.py`), a pure read over the new rows, stored in `run.output_json`; reprint with `christina audit <paper_id>`. Report only (`D126`) | `run.output_json` |

`--skip-consolidate` runs extraction only (`D86`). `christina consolidate <paper_id>` re-enters the graph
at `consolidate` over a persisted paper (`D47`).

**Embed behaviour (`D217`):**  

| case | outcome |
|---|---|
| embed settings set | the paper is covered when ingest ends; `low` mode answers from it with no `christina embed` in between |
| provider, quota or budget failure | the run ends `partial`; `paper.status` stays `complete`, since paper `partial` means extraction holes. The CLI prints an `EMBED FAILED` block: cause, rows covered n/m for the paper, and the `christina embed --max-steps ...` retry command. A successful `christina embed` is the fix |
| `CHRISTINA_EMBED_*` unset | `embed` is skipped with a hint and a `skip:embed_unconfigured` step note; the run is not partial |
| `--no-embed` | skipped; a skip line is printed |
| `--dry-run` | fake vectors under the real embed model |
| resume after `persist` | only `embed` runs (`05-failure-and-recovery.md` §V) |

Embed spend counts against the ingest run's budget and the process ceiling. Measured on one paper: 82 of
82 rows in 3 calls, 4,575 tokens, $0.0000458, 45.0 s of embed wall time (provider latency, 7.1 to 28.1 s
per call) inside a roughly 2 minute ingest ([E301](EVIDENCE.md#E301)). `christina embed` remains the
backfill and model-change tool.

---

## VII. Node table

| node | tier | capability | output |
|---|---|---|---|
| `fetch` | none | `fetch` (egress) | file bytes, `source_format`, sha256 |
| `dedupe` | none | none | `already_committed` |
| `parse` | none | none | `doc_text`, spans, `hidden_text` suspects |
| `screen` | decide, cheap | `model.decide`; `screen.second`: `model.complete:cheap` | `span_screen` rows, hold reason |
| `split` | none | none | sections, `split_strategy` |
| `extract_section` | deep + cheap | `extract`: `model.complete:deep`; `summarize`: `model.complete:cheap` | claims, methods, mentions, prose per section |
| `reduce`, `entity_link`, `scan`, `validate` | none | none | merged, linked, flagged, anchored rows; rejects |
| `consolidate` | deep | `model.complete:deep` | findings |
| `persist` | none | hub write (no tool) | committed paper |
| `embed` | embed | `ingest.embed`: `model.embed` only | `embedding` rows for the paper |

```txt
target
  -> fetch (operator target only) -> dedupe (sha256 hit? stop)
  -> parse -> screen (Jev per span, route, second look)
  -> split -> FAN-OUT extract_section x N  (extract deep + summarize cheap)
  -> reduce -> entity_link -> scan -> validate (no span, no row)
  -> consolidate (digest + merge) -> persist (one transaction)
  -> embed (this paper's rows; failure = run partial)
  -> audit (report only)
```

---

## VIII. Cost and throughput

| figure | value |
|---|---|
| cost per paper | mean $0.0343 and 144,488 tokens, range $0.0214-$0.0956, n=20 ([E261](EVIDENCE.md#E261)) |
| 20-paper main re-ingest | 19 complete, 1 partial; 2,889,761 tokens; $0.6868 ([E260](EVIDENCE.md#E260)) |
| resulting hub | 20 papers, 1,898 claims, 257 findings; 2,483 rows embedded for $0.00145 ([E262](EVIDENCE.md#E262)) |
| embed per ingested paper | 82 rows, 4,575 tokens, $0.0000458, 45.0 s ([E301](EVIDENCE.md#E301)) |
| wall-clock, 16-section paper | 73.5-81.0 s at 4 workers vs 218.2-227.1 s at 1 ([E90](EVIDENCE.md#E90)) |
| step ceiling | a 28-section paper needs 99 steps ([E264](EVIDENCE.md#E264)) |
