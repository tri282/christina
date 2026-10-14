# Runbook

Goal: install Christina, run it against a hub, wire it into Claude Code, and recover from the usual failures.  
*Requirements: Python 3.14, a Baseten or OpenRouter key, an OpenRouter key for the screen and embeddings, `git`, `sqlite3` (optional, for read-only inspection).*  

---

## I. Install

### 1. Clone and create the environment

**Install dependencies:**  

```bash
git clone <REPO_URL> christina && cd christina
python3.14 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

`pip install -e .` installs the `christina` command into `.venv/bin`; dependencies stay in `requirements.txt`.

**Verify:**  

```bash
christina --help
```

The subcommand list prints. Run `christina` from the repo root with the venv active (hub paths are relative). `python -m src.cli` is the equivalent without the install.

### 2. Keys in `.env`

**Create `.env` from the template and fill in keys:**  

```bash
cp .env.example .env
```

`.env` holds raw provider keys and is never committed. Only the keys your env files reference are needed:

| key | used by |
|---|---|
| `BASETEN_API_KEY` | `env.baseten.example.sh` maps it to `CHRISTINA_API_KEY` (extract, consolidate, consult) |
| `OPENROUTER_API_KEY` | mapped to `CHRISTINA_SCREEN_API_KEY` (ingest screen) and `CHRISTINA_EMBED_API_KEY` (embeddings); also `CHRISTINA_API_KEY` under `env.openrouter.example.sh` |
| `GOOGLE_API_KEY`, `GROQ_API_KEY` | listed in `.env.example`; not read by the two shipped provider files |

### 3. Provider env file

`Settings.from_env()` (`src/settings.py`) has no defaults for anything answer-affecting, budget-shaped or rate-limit-shaped (`D176`). Every value comes from the environment, so the provider file states all of them. Two ship:

| file | provider | deep and cheap tier | notes |
|---|---|---|---|
| `env.baseten.example.sh` | Baseten Model API | `openai/gpt-oss-120b`, `deepseek-ai/DeepSeek-V4-Flash-0731` | the default column; retriever `fts5`, embed fields set for `low` mode |
| `env.openrouter.example.sh` | OpenRouter | `anthropic/claude-sonnet-5` on both tiers, pinned to `google-vertex/global` | cheap and deep are one quota scope, so `CHRISTINA_RPD_CHEAP` must equal `CHRISTINA_RPD_DEEP` (`D174`) |

Both also bind the ingest screen (`typesafe/jev-1.13` on OpenRouter, `CHRISTINA_SCREEN_*`), the consult and ingest ceilings, the rate limits and `CHRISTINA_PROCESS_MAX_USD`. Edit a copy, not the example.

*Note: `CHRISTINA_CONSOLIDATION_RULES_VERSION` must equal the value in code (`cr5`); `Settings` refuses a mismatch.*

### 4. Hub env file and the no-default-hub rule

A hub is selected by a second env file. Source exactly one:

| file | `CHRISTINA_HUB_PATH` | `CHRISTINA_HUB_ROLE` | `CHRISTINA_CHECKPOINT_PATH` |
|---|---|---|---|
| `env.hub.dev.sh` | `data/hub/dev/hub.db` | `dev` | `data/hub/dev/checkpoints.db` |
| `env.hub.main.sh` | `data/hub/main/hub.db` | `main` | `data/hub/main/checkpoints.db` |

There is no default hub (`D177`). A `christina` command with no hub variables set either exits 2 or fails in `Settings.from_env()`.

The role guard: every hub file carries a role tag in SQLite's `application_id` (`main` or `dev`). `open_hub` (`src/hub/db.py`) refuses a file whose tag differs from `CHRISTINA_HUB_ROLE`, and an untagged non-empty file. An empty or missing file is created at the current schema version and tagged. A dev shell therefore cannot write the main hub by accident.

**Load a shell for the dev hub:**  

```bash
set -a; source .env; set +a
source env.baseten.example.sh
source env.hub.dev.sh
```

**Verify:**  

```bash
christina status
```

JSON readiness per dependency, including any missing env names. `status` creates, writes and migrates nothing.

---

## II. First run

Run these in the dev shell from section I.

### 1. Create the hub

`ingest` creates and tags a missing hub on first open, so a new hub needs no step of its own. `christina migrate` is for an existing hub at an older schema version (it fails with `no hub at <path>` if the file is absent):

**Back up and migrate (existing hub only):**  

```bash
christina migrate data/hub/dev/hub.db.bak
```

It writes a `.backup` copy first, applies pending migrations, tags an untagged file with the shell's role, and prints `user_version` and row counts before and after. A tag that differs from `CHRISTINA_HUB_ROLE` is refused before anything is written.

### 2. Ingest one paper

Ceilings are required flags on `ingest`, `embed` and `consolidate`; there are no defaults. The env files carry per-paper values (`CHRISTINA_INGEST_MAX_*`); reuse them:

**Ingest an arXiv paper (fetches, spends):**  

```bash
christina ingest 2401.12345 \
  --max-steps "$CHRISTINA_INGEST_MAX_STEPS" --max-wall-s "$CHRISTINA_INGEST_MAX_WALL_S" \
  --max-tokens "$CHRISTINA_INGEST_MAX_TOKENS" --max-usd "$CHRISTINA_INGEST_MAX_USD"
```

The target may be an arXiv id or a local file path. Naming it is the egress approval (`D115`). `--dry-run` uses a fake adapter, fake embedding vectors included: no network, no spend. After `persist`, ingest embeds the paper's rows (`D217`), so `low` mode can answer from it at once; `--no-embed` skips that step. The embed step adds about 45 s of provider latency per paper ([E301](EVIDENCE.md#E301)).

**Verify:**  

```bash
sqlite3 -readonly "$CHRISTINA_HUB_PATH" "select id, source_id, status from paper;"
christina audit 1
```

The query lists the papers with their status (no CLI command counts papers; `christina status` reports
readiness only); `audit <paper_id>` prints the mechanical post-ingest audit as JSON. A complete paper has `status` `complete`; see section VII for `partial` and section V for holds. Per-paper cost is in [E261](EVIDENCE.md#E261).

### 3. Embed

`low` mode retrieves densely, which needs an embedding row per span and claim. Ingest embeds each new paper itself. `embed` is the backfill and model-change tool, and the retry after an `EMBED FAILED` ingest: it fills every missing or stale row and is idempotent. It needs only the `CHRISTINA_EMBED_*` values, no retriever binding:

**Embed the hub (reaches OpenRouter, spends):**  

```bash
christina embed \
  --max-steps 200 --max-wall-s 600 --max-tokens 2000000 --max-usd 0.05
```

**Verify:** a second run makes zero embed calls. Cost for a 20-paper hub is in [E262](EVIDENCE.md#E262).

### 4. Ask in both modes

**Ask in the default mode (`medium`, FTS5 loop):**  

```bash
christina ask "What does paper 1 claim about X?"
```

**Ask in `low` mode (plan-driven, dense, about one fifth the tokens):**  

```bash
christina ask --mode low "What does paper 1 claim about X?"
```

Both print one JSON response with citations. Modes and ceilings are in [08-consult.md](08-consult.md); measured cost and quality are in [E271](EVIDENCE.md#E271), [E272](EVIDENCE.md#E272) and [E277](EVIDENCE.md#E277). If the consult proposes papers the hub lacks, the response carries `approval.command`; see section IV.

---

## III. Command reference

All commands read their configuration from the environment. "Network" means beyond the model provider the command already needs; model calls count as network and spend.

| command | what it does | spends | network | TTY / operator-only | key flags |
|---|---|---|---|---|---|
| `ingest <target>` | one paper into the hub: fetch (arXiv) or read (file), parse, screen, extract, consolidate, persist, embed | yes | yes (arXiv fetch, provider, screen) | operator-only: never allow-listed, never over MCP | `--max-steps`, `--max-wall-s`, `--max-tokens` (required), `--max-usd`, `--replace`, `--resume RUN_ID`, `--from-cache`, `--skip-consolidate`, `--no-embed`, `--dry-run` |
| `consolidate <paper_id>` | re-enters the ingest graph at consolidate for a persisted paper | yes | provider | no | `--kind ingest\|eval` (required), ceilings (required), `--dry-run` |
| `embed` | backfill or model change: fills missing or stale embedding rows | yes | OpenRouter | no | ceilings (required); needs `CHRISTINA_EMBED_*` |
| `ask <question>` | one consult, printed as JSON | yes | provider, lookup hosts (OpenAlex, arXiv metadata) | no | `--mode low\|medium` |
| `approve <run_id>` | y/n per proposed paper of a suspended consult; spawns an `ingest` per approved target | yes | yes (fetch, provider) | TTY only, no `--yes`, no target flag; operator-only | none |
| `review [paper_id]` | release or drop each open hold | no | no | TTY only; operator-only | `--context N` |
| `serve` | MCP server over stdio | yes (`ask_hub` only) | provider, lookup hosts (`ask_hub` only) | no | none; env only |
| `status` | per-dependency readiness as JSON | no | no | no | none |
| `audit <paper_id>` | post-ingest audit for one paper, read-only | no | no | no | none |
| `migrate <backup_path>` | backs up the hub, applies migrations, tags an untagged file | no | no | no | none; needs hub role env |

`ask` also accepts `--eval-arm` and `--graph` for the evaluation harness; `--graph` bypasses the mode table and is not a production path. `ingest` accepts `--parent-run` and `--run-id`, set only by `approve`'s spawn. `ask` exits 1 on a failed consult; `approve` and `review` exit 2 without a TTY.

---

## IV. Using it from Claude Code

### 1. Register the server

`scripts/serve-main.sh` launches `christina serve` on the main hub. It sources `.env`, `env.baseten.example.sh` and `env.hub.main.sh`, sets `serve`'s own process ceiling (`CHRISTINA_PROCESS_MAX_USD=1.00`) and OpenAlex rpd (`CHRISTINA_LOOKUP_RPD_OPENALEX=200`), and `exec`s the server. Keys therefore stay in `.env` and never enter `~/.claude.json` (`D177`).

**Register it:**  

```bash
claude mcp add christina -- /abs/path/to/christina/scripts/serve-main.sh
```

**Verify:**  

```bash
claude mcp list
```

`christina` shows as connected. Then call `hub_status` from a session; it reports the hub path, role, schema version and whether `ask_hub` is bound.

`serve` boots without provider keys: it reads only `CHRISTINA_HUB_PATH`, `CHRISTINA_BUSY_TIMEOUT_MS` and `CHRISTINA_RETRIEVER_LIMIT` by name, serves the granular tools, and answers `ask_hub` with the missing variable names if `Settings.from_env()` fails (`D107`). A hub that is absent, at the wrong version or tagged for another role yields `hub_unavailable` from every tool except `hub_status`; `serve` never migrates.

### 2. Tools

| tool | spends | purpose |
|---|---|---|
| `ask_hub` | yes | one consult over the hub with citations; optional `mode` (`low` or `medium`) |
| `search_hub` | no | search spans, claims and findings |
| `list_papers` | no | papers in the hub with status |
| `get_paper`, `get_claim`, `get_span`, `get_digest` | no | fetch one record by id |
| `hub_status` | no | readiness record, same as `christina status` |

There is no ingest tool and no approve tool over MCP (`D115`).

### 3. The approval round trip

```txt
Claude Code            serve (ask_hub)               operator terminal
    |  ask_hub(question)       |                              |
    |------------------------->|  consult runs, proposes      |
    |                          |  papers the hub lacks        |
    |  response + approval:    |  run suspends at an          |
    |  {run_id, command}       |  interrupt                   |
    |<-------------------------|                              |
    |  relay the command text  |                              |
    |--------------------------------------------------------->|
    |                          |        christina approve <run_id>
    |                          |        y/n per target (TTY)  |
    |                          |<-----------------------------|
    |                          |  spawn `ingest` per "y",     |
    |                          |  resume the consult          |
```

1. `ask_hub` returns `approval: {pending: true, run_id, command: "christina approve <run_id>"}` when the consult suspended with proposals.
2. Claude Code shows the command. It does not run it.
3. In your own terminal, with the main hub env sourced, run it:

**Approve proposals:**  

```bash
christina approve <RUN_ID>
```

`approve` needs a TTY, takes no target and has no `--yes`: the approved set is typed by the operator. Each "y" spawns a real `ingest` under the `CHRISTINA_INGEST_MAX_*` ceilings. Approving needs the same shell env as `ingest`, including the screen and provider keys. Spawn logs land in `<hub dir>/spawn-logs/`.

**Verify:** `list_papers` over MCP (or the `sqlite3` query in §II.2) shows the new papers once their ingests finish.

---

## V. Holds and review

At ingest, a screen cascade scores every span for injected instructions. A paper whose score crosses `CHRISTINA_HOLD_AT` (or whose screen call fails closed) is persisted but held: a `paper_hold` row with no decision. Held papers are excluded from every consult (`D187`). `CHRISTINA_LOOK_AT` sets the score above which a span is shown to you as flagged. Thresholds and the screen's measured behaviour are in [E256](EVIDENCE.md#E256) and [E259](EVIDENCE.md#E259).

**Review open holds (TTY only):**  

```bash
christina review
christina review 7 --context 2
```

For each hold it prints the title and flagged spans (untrusted text, control characters escaped), plus `--context N` neighbouring spans each side, then asks `[r]elease / [d]rop / [s]kip`. The decision, who made it and which spans you saw are written to `paper_hold`. `review` builds no provider and has no decision flag. With no open holds it prints `no open holds` and exits 0; a `paper_id` with no open hold exits 2.

**Verify:** rerun `christina review`; the decided hold no longer appears.

---

## VI. Cost and limits

Nothing has a default. Every process states its ceilings, and a tripped ceiling stops the run rather than overspending.

| ceiling | where set | scope | tripped, you see |
|---|---|---|---|
| `--max-steps`, `--max-wall-s`, `--max-tokens`, `--max-usd` | CLI flags on `ingest`, `consolidate`, `embed` | one run | run ends; an ingest that tripped after persisting is `partial` |
| `CHRISTINA_CONSULT_MAX_STEPS`, `_MAX_WALL_S`, `_MAX_TOKENS`, `_MAX_USD` | env, per consult (`medium`) | one consult | consult returns with `partial` set, usually an extractive answer |
| `CHRISTINA_CONSULT_MAX_TOKENS_LOW`, `_MAX_WALL_S_LOW` | env, `low` mode | one consult | same |
| `CHRISTINA_INGEST_MAX_STEPS`, `_WALL_S`, `_TOKENS`, `_USD` | env, ingests spawned by `approve` | one paper | spawned ingest ends `partial` |
| `CHRISTINA_RPD_CHEAP`, `_RPD_DEEP`, `_EMBED_RPD`, `_DECIDE_RPD` | env | requests per UTC day, per quota scope, per process | `QuotaExhausted` from the limiter; the call is refused before it is sent |
| `CHRISTINA_LOOKUP_RPD_OPENALEX`, `_RPD_ARXIV` | env, required when `CHRISTINA_PAPER_LOOKUP=on` | lookup requests per day per host | OpenAlex exhausted fails over to arXiv (section VII) |
| `CHRISTINA_PROCESS_MAX_USD` | env | notional USD for the whole process | `BudgetExceeded` (`process_usd`); an unpriced call (no rate-card row) trips it as `unpriced` |

`CHRISTINA_CONSULT_MAX_USD` and `CHRISTINA_INGEST_MAX_USD` may be empty, meaning no dollar ceiling; steps, wall and tokens still apply. Limiters and the spend ledger are per process; `serve`, your shell and an `approve` spawn do not share them (`D176`).

Process ceilings used by the shipped scripts: operator shell 0.25 USD, `serve` 1.00 USD (`scripts/serve-main.sh`).

Measured cost: ingest per paper in [E261](EVIDENCE.md#E261); embedding a hub in [E262](EVIDENCE.md#E262); consult per mode in [E271](EVIDENCE.md#E271), [E272](EVIDENCE.md#E272) and [E277](EVIDENCE.md#E277); the mode ruling in [E279](EVIDENCE.md#E279). Project spend in the Spend table of [EVIDENCE.md](EVIDENCE.md#spend).

---

## VII. Troubleshooting

| symptom | cause | fix |
|---|---|---|
| `hub is tagged 'main', CHRISTINA_HUB_ROLE is 'dev'` (or the reverse); exit 2 | the sourced hub env file does not match the file's role tag | source the matching `env.hub.*.sh`; never retag by hand |
| `hub is untagged: christina migrate <backup-path> tags it ...` | existing non-empty file with no role tag | `christina migrate <backup>` under the intended role |
| `hub at vN, code expects vM: christina migrate <backup-path>` | schema older than the code | `christina migrate <backup>`; `serve` reports `hub_unavailable` until you do |
| `missing environment variables: ...` | a provider or hub file not sourced, or a required value absent | `christina status` lists the names; source both env files |
| `christina embed requires CHRISTINA_EMBED_...` | the embed settings are unset in this shell | source a provider file that sets them; Baseten and OpenRouter examples both do |
| `EMBED FAILED: ...; the run is partial` at the end of `ingest` | the embed call failed (provider, quota or budget); the paper is committed and `complete`, but not fully covered | run the printed `christina embed --max-steps ...` command; the retry is idempotent |
| `ask --mode low` answers with a GAP that names an embedding gap | spans or claims lack embedding rows (`--no-embed`, unset embed settings, an `EMBED FAILED` ingest, or a paper ingested before the hook) | `christina embed` as in section II; coverage then resolves |
| `mode_unavailable` on `approve`, or `ask_hub` refuses `low` | `low` binds the dense retriever, so the `CHRISTINA_EMBED_*` values are required | source a provider file that sets them; Baseten and OpenRouter examples both do |
| lookup reports `quota` and results come from arXiv | OpenAlex returned 429 or its daily rpd is spent; code fails over to arXiv search (`D204`) | none needed; raise `CHRISTINA_LOOKUP_RPD_OPENALEX` or wait for UTC rollover. `by_id` resolution always uses arXiv |
| 429 from the model provider | provider rate limit, not the local limiter | rerun after a pause. A local `QuotaExhausted` is a different error: raise the `CHRISTINA_RPD_*` value deliberately |
| `BudgetExceeded: would exceed process max_usd` | `CHRISTINA_PROCESS_MAX_USD` reached for this process | restart the process after reviewing spend; do not raise it blindly |
| `BudgetExceeded: unpriced call` | a model has no row in the rate card (`CHRISTINA_RATE_CARD_PATH`) | add the row to the card or point at one that has it |
| consult stuck `suspended` | proposals await your decision | `christina approve <run_id>` on a TTY. `nothing_pending` means it was already taken, rejected, or its checkpoint cannot be restored by this code |
| `approve needs a terminal` / `review needs a terminal` | stdin is not a TTY | run it in your own terminal, not through a pipe or an agent |
| paper `status` `partial` | a section failed extraction or a ceiling tripped mid-ingest; consults mark answers that cite it `paper_partial` | `christina ingest <target> --replace` under adequate ceilings, or `--resume <RUN_ID>` if the run was killed |
| ingest killed or crashed mid-run | process ended before persist | `christina ingest <same target> --resume <RUN_ID>`: the checkpoint is reused, extracted sections are not paid for twice. A different target is refused (`D149`) |
| `run <id> already exists` | reused `--run-id` | omit `--run-id`; it is minted for you |
| paper missing from consults after ingest | the paper is held | `christina review` (section V) |
| `--from-cache: no cached HTML or PDF` | nothing under `data/arxiv/` for that id | drop `--from-cache` to fetch, or place the file there |
| `serve` tools return `hub_unavailable` | hub missing, wrong version, or wrong role for `CHRISTINA_HUB_ROLE` | read `hub_status`; fix by `migrate` or by sourcing the right hub file in `scripts/serve-main.sh` |
