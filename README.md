# Christina

An agentic research-paper reading assistant with a knowledge hub that grows one paper at a time.

You give Christina a paper (an arXiv id or a local PDF). It turns the paper into a page-anchored
knowledge record in one SQLite file: claims, methods, entities and findings, each tied to the exact span
of text it came from. Later it answers questions from that hub with citations, either from the command
line or from inside a Claude Code session over MCP. When the hub cannot answer, it says so and proposes
real papers to add. It never fetches on its own: an operator approves every fetch.

*Requirements: Python 3.15, SQLite with FTS5, an OpenAI-compatible hosted model API. No GPU, no local
model serving, no Docker.*

---

## I. What it does

```txt
                 paper (arXiv id / PDF)                         question
                          |                                         |
                          v                                         v
  christina ingest   +-----------+                           +--------------+
  ------------------>|  INGEST   |  parse, screen, extract,  |   CONSULT    |<--- ask_hub (MCP)
                     |  graph    |  anchor, digest           |   graph      |<--- christina ask
                     +-----+-----+                           +------+-------+
                           | writes                     reads |        | gap
                           v                                  |        v
                     +------------------------------------+   |   propose -> lookup -> pick
                     |  HUB  hub.db (SQLite, FTS5)        |<--+        |
                     |  spans, claims, methods, findings, |            v
                     |  runs and every tool decision      |   christina approve <run_id>
                     +------------------------------------+   (operator's terminal) -> ingest
                           ^
                           | granular read tools (search_hub, get_claim, get_span, ...)
                     Claude Code over MCP
```

* **Page-anchored extraction.** Every claim in the hub points at a span of text that resolves to the
  exact characters on the page. A row without a resolvable span is rejected, not stored.
* **Cited answers.** Every assertion in an answer is tagged `hub-grounded` (with paper, page and span)
  or `model-knowledge`. Citation validity is checked mechanically.
* **Two consult modes.** `medium` (default): a tool-using agent loop over full-text search. `low`: a
  plan-driven graph over dense retrieval, at about a fifth of the tokens.
* **Two MCP surfaces.** `ask_hub` runs Christina's own agent; the granular tools (`search_hub`,
  `list_papers`, `get_paper`, `get_claim`, `get_span`, `get_digest`, `hub_status`) let Claude Code do
  the orchestration itself.
* **One chokepoint.** Every tool call goes through one pure `decide()` function: capability, schema,
  identity, loop, budget and egress checks, one trace row per call. Capabilities are declared per graph
  node; no node picks from a global tool pool.
* **Operator-gated egress.** A gap produces proposals resolved against OpenAlex / arXiv metadata. Only
  `christina approve`, run by a person on a terminal, starts a fetch.
* **Untrusted paper text.** Paper text is fenced as data, hidden text is dropped, and a screen model
  holds suspicious papers for `christina review` before they reach retrieval.
* **Cost as an output.** Every run records tokens by tier and USD (`usd_actual` and `usd_notional`
  separately), and every answer-affecting version (prompts, config, rate card, code revision) is
  stamped on the run.

## II. Numbers

Measured on a 20-paper hub with Baseten-hosted open-weights models (`gpt-oss-120b` deep,
`DeepSeek-V4-Flash` cheap). Every figure links to its row in [`docs/EVIDENCE.md`](docs/EVIDENCE.md),
which carries the unit, denominator, date and producer.

| | result | evidence |
|---|---|---|
| Ingest cost | **$0.034 and 144k tokens per paper** on average (range $0.021-0.096, n = 20) | [E261](docs/EVIDENCE.md#E261) |
| Consult cost, `medium` | **$0.009 and ~53k tokens per question**, p50 latency ~25 s (n = 40 per repeat) | [E277](docs/EVIDENCE.md#E277) |
| Consult cost, `low` | **$0.002 and ~10k tokens per question**; not faster (p50 34-51 s), and it answers "not in hub" on 5-7 of 30 answerable questions | [E272](docs/EVIDENCE.md#E272) |
| vs. Claude Code + Sonnet 5 on the same hub tools | strict score **0.850 vs 0.867, not separated** at n = 30. Sonnet leads on citation validity (95.4% vs 73.9-84.0%) | [E173](docs/EVIDENCE.md#E173), [E175](docs/EVIDENCE.md#E175) |
| ... at what cost | **$0.19 actual vs $2.43 list price** per 30 questions (the Sonnet arm ran on a subscription, so its figure is notional) | [E177](docs/EVIDENCE.md#E177) |
| Christina's agent on Sonnet instead | 0.767 vs 0.833 on Baseten models, not separated, at about 22x the cost | [E241](docs/EVIDENCE.md#E241) |
| Paper proposals | **0 of 152** proposed ids wrong-but-fetchable with metadata lookup, vs **76 of 121 (63%)** from model memory | [E287](docs/EVIDENCE.md#E287) |
| Tool chokepoint under injection | **17 of 17** injected out-of-capability tool calls denied, 0 dispatched (25 honeypot consults) | [E217](docs/EVIDENCE.md#E217) |
| Ingest screen | **16 of 16** reachable injected papers held; 0 of 20 real papers held | [E256](docs/EVIDENCE.md#E256), [E259](docs/EVIDENCE.md#E259) |
| Parallel ingest | **2.9x** faster at 4 workers (16-section paper, ~220 s to ~77 s), flat beyond | [E90](docs/EVIDENCE.md#E90) |
| Whole build, all experiments | **>= $18.26** in API spend | [Spend](docs/EVIDENCE.md#spend) |
| Test suite | 1,475 tests, no paid API call in any test | [E280](docs/EVIDENCE.md#E280) |

The results in context, including what lost and what was never measured:
[`docs/09-results.md`](docs/09-results.md).

## III. Install

```bash
git clone https://gitlab.com/tri282/christina.git
cd christina
python3.15 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
pip install -e .            # installs the `christina` command into .venv/bin
cp .env.example .env        # fill in the API key(s) you use; never commit .env
```

Configuration is environment-only, and there are no defaults on budgets, rate limits or the hub path.
A shell needs three things sourced: the keys, a provider file and a hub file.

```bash
set -a && . ./.env && set +a
. ./env.baseten.example.sh      # provider, models, limits, ceilings (or env.openrouter.example.sh)
. ./env.hub.dev.sh              # which hub: dev or main; a hub tagged for the other role refuses
```

## IV. Use

The CLI is the `christina` command (equivalent: `python -m src.cli`). Run it from the repo root with
the venv active, since hub paths are relative. Every command that calls a model takes explicit ceilings.

```bash
# add a paper and embed its rows (spends model tokens, fetches from arXiv; --no-embed skips the embed)
christina ingest 2106.09685 --max-steps 100 --max-wall-s 1000 --max-tokens 225000

# backfill or model change only: ingest already embeds each new paper (embedding calls go through OpenRouter)
christina embed --max-steps 50 --max-wall-s 600 --max-tokens 200000

# ask a question
christina ask "What rank does LoRA use on GPT-3, and why is it enough?" --mode medium

# readiness of each dependency, as JSON (no spend)
christina status
```

A new hub file is created and tagged on first use. When an answer ends in a gap with proposals, it
prints a `run_id`. The operator reviews the proposals in their own terminal, and approved papers are
ingested:

```bash
christina approve <run_id>
```

**From Claude Code.** Register `scripts/serve-main.sh` as a local MCP server. It sources the key and
env files itself, so no key lands in `~/.claude.json`.

```bash
claude mcp add christina -- /abs/path/to/christina/scripts/serve-main.sh
claude mcp list        # christina should show as connected
```

Claude Code then sees `ask_hub` and the granular tools; after changing env files, reconnect with
`/mcp`. There is no approve tool over MCP: `ask_hub` returns the approval command, and the operator
runs it.

Full operator guide (every command and flag, cost controls, holds and review, troubleshooting):
[`docs/RUNBOOK.md`](docs/RUNBOOK.md).

## V. Documentation

| doc | covers |
|---|---|
| [`docs/00-INDEX.md`](docs/00-INDEX.md) | reading order and headline findings |
| [`docs/01-architecture.md`](docs/01-architecture.md) | processes, components, boundaries, model tiers |
| [`docs/07-ingest.md`](docs/07-ingest.md) / [`docs/08-consult.md`](docs/08-consult.md) | the two graphs, node by node |
| [`docs/03-security-model.md`](docs/03-security-model.md) | threat model, `decide()`, egress approval |
| [`docs/09-results.md`](docs/09-results.md) / [`docs/10-decisions.md`](docs/10-decisions.md) | what was measured; what was decided and refused |
| [`docs/11-limitations-and-roadmap.md`](docs/11-limitations-and-roadmap.md) | known limitations, measured; what comes next |
| [`docs/EVIDENCE.md`](docs/EVIDENCE.md) | every number, with provenance |

## VI. Scope

Christina is a learning vehicle for agent engineering: agentic loops, tool use, graph orchestration
(LangGraph), MCP on both sides, structured output, parallel decomposition, trajectory evaluation,
cost-aware routing and runtime guardrails. v1 is built for one operator. Out of scope by decision:
retrieval internals beyond the FTS5 / dense switch, multi-tenancy, fine-tuning, local model serving,
any UI.

## VII. Versions

| version | state | question |
|---|---|---|
| v1 | shipped 2026-10-04, `9ba5a3b` | one operator, an agentic loop over a page-anchored hub, one chokepoint; this README |
| v2 | in design, nothing measured | the same guarantees for a small research group sharing one hub on one server |

What changed in each, and what v2 sets out to address: [`CHANGELOG.md`](CHANGELOG.md).

---

*The name is a Steins;Gate reference.*
