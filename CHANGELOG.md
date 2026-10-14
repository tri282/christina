# Changelog

One entry per version, newest first. Figures carry their evidence anchor: `E<n>` in
`docs/EVIDENCE.md`.

## v2 (unreleased, in design)

The shared-hub question: what does it take to turn a one-operator reading assistant into a tool a small
research group runs on one server, without weakening any of the guarantees v1 was built on. No code yet;
nothing below is measured, and every open choice waits on a number.

- **Target.** A group of 5 to 15 scientists sharing one hub on one server, tested locally in containers
  against simulated users before any real ones. Remote access over MCP for coding agents, plus a minimal
  CLI and UI for everyone else.
- **What it addresses.** Who may read which papers, with permissions enforced inside retrieval rather
  than filtered afterwards; ingest as a queue of jobs, so two people asking for the same paper cause one
  fetch; derived knowledge that can be re-extracted, compared, rolled back and deleted when the prompts
  or models that produced it change; shared rate limits and spend across processes; and prompt injection
  that crosses from one member's paper into another member's answer.
- **Carried unchanged.** One `decide()` chokepoint for every call, no row without a resolvable span, no
  fetch without a human approving it, tokens as the primary cost unit, evidence discipline.
- **One design, two profiles.** A single-user install is a team of one: same schema, same checks, with
  the differences confined to identity, transport, job runner and who approves.
- **Decided by measurement.** The storage backend is chosen by a load test whose pass rule is written
  before the run; approval without a terminal must pass a forgery suite before any job can come from a
  proposal.

## v1 (`9ba5a3b`, 2026-10-04)

The agent-engineering question: can a single operator run an agentic ingest and consult loop over a
page-anchored hub, with one chokepoint bounding every tool call, and how does it compare with a frontier
agent on the same tools. Documentation: `docs/`.

**Added**
- Ingest graph: fetch or read, parse to page-anchored spans, screen, per-section parallel extraction,
  anchoring, consolidation into a findings digest, one persist transaction, embedding of the new paper.
- Consult graph in two modes: `medium`, a tool-using loop over FTS5, and `low`, a plan-driven graph over
  dense retrieval. Every assertion tagged `hub-grounded` or `model-knowledge`.
- Gap handling: proposals resolved against OpenAlex / arXiv metadata, fetched only after
  `christina approve` on the operator's terminal.
- MCP server: `ask_hub` plus seven granular read tools for Claude Code.
- `decide()` chokepoint, per-node capabilities, a screen model that holds suspicious papers for review,
  versioned stamps and token / USD accounting on every run.

**Measured**
- Ingest: $0.0343 and 144,488 tokens per paper, mean over 20 papers [E261].
- Consult `medium`: 36/40 strict, $0.009 and ~53k tokens per question, p50 ~25 s [E277]. `low`: $0.002
  and ~10k tokens, false "not in hub" on 5-7 of 30 answerable questions, not faster [E272].
- Against Claude Code + Sonnet 5 on the same tools: 0.850 vs 0.867 strict, not separated at n = 30
  [E173]; Sonnet leads on citation validity, 95.4% vs 73.9-84.0% [E175]; $0.19 actual vs $2.43 list
  price per 30 questions [E177].
- Paper proposals: 0 of 152 wrong-but-fetchable ids via lookup vs 76 of 121 from model memory [E287].
- Chokepoint under injection: 17 of 17 out-of-capability calls denied, 0 dispatched [E217]. Screen: 16
  of 16 reachable injected papers held, 0 of 20 real papers held [E256, E259].
- Whole build: >= $18.26 API spend; 1,475 tests, none calls a paid API [E280].

**Known open**
- Citation validity trails the frontier agent on cross-paper questions [E175].
- Extraction recall against operator gold is partial, n = 1 per paper [E148].
- Evidence reach: n = 30-40 per comparison, one hub of about 20 papers [E173, E285].
- Built for one operator; multi-user, any UI and container deployment were out of scope.
