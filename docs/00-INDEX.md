# Christina — Documentation Index

Reading order for a reader who has not read `plans/`. Each doc stands alone; cross-references are noted
where one doc leans on another.

## I. Reading order

| # | doc | read for |
|---|---|---|
| 1 | `01-architecture.md` | the two processes, the four components, how a paper and a question flow through them |
| 2 | `02-provider-seam.md` | how model calls are made provider-agnostic, tiers, cost and rate-limit accounting |
| 3 | `03-security-model.md` | the threat model, the mediation chokepoint, the egress approval — read before touching `src/mediation/` or `src/ingest/fetch` |
| 4 | `04-data-model.md` | `hub.db`'s schema, the spine/operational split, versioned artifacts |
| 5 | `05-failure-and-recovery.md` | what happens when a call 429s, a section holds, a process is killed, or a paper's status is `partial` |
| 6 | `06-evaluation.md` | what gets measured, at which tier, and how `docs/EVIDENCE.md` is kept honest |
| — | `EVIDENCE.md` | the running measurement log itself — empty until a phase produces a number |

## II. Where design decisions live

These docs describe the settled shape. The reasoning that produced it — conflicts considered,
alternatives rejected, and why — lives in `plans/christina/`: `01-draft/design.md` (the normative spec)
and `02-decide/decisions.md` (numbered decisions `D1`-`D23`, cited inline in these docs as `D#` where a
specific ruling is being applied rather than merely described). Nothing under `plans/` is required
reading to use or extend the code; it is required reading before *disputing* a shape described here.

## III. What is not yet written

No code exists yet. These docs describe the design the code will implement, phased per
`README.md` §VI. `docs/EVIDENCE.md` has no numbers in it until a phase runs.

**Verify:** every doc in this set names at least one concrete file path or table name a reader can go
check once code exists (`src/mediation/decide.py`, `hub.db`'s `run_step` table, etc.) — if a doc has none,
it is describing something too abstract to be useful and should be tightened.
