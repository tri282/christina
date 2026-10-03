# OpenRouter binding (P8-D3, D161). Source it, do not commit a key. The real key stays in the
# shell/.env: OPENROUTER_API_KEY is mapped into the names Settings expects.
export CHRISTINA_PROVIDER=openrouter
export CHRISTINA_PROVIDER_BASE_URL=https://openrouter.ai/api/v1
export CHRISTINA_API_KEY="$OPENROUTER_API_KEY"
# D161: both tiers route to Sonnet, id read from OpenRouter's catalogue (P8-F5).
export CHRISTINA_TIER_DEEP_MODEL=anthropic/claude-sonnet-5
export CHRISTINA_TIER_CHEAP_MODEL=anthropic/claude-sonnet-5
# `system` followed on this route (P8-F5). Restate on any model swap (P4pre-F5).
export CHRISTINA_TIER_DEEP_AUTHORITY_ROLE=system
export CHRISTINA_TIER_CHEAP_AUTHORITY_ROLE=system
# The only card with a typesafe/jev-1.13 row (F6): an unpriced screen call trips the process ceiling.
export CHRISTINA_RATE_CARD_PATH=pricing/2026-09-30.json
export CHRISTINA_TEMPERATURE=0
export CHRISTINA_MAX_OUTPUT_TOKENS=8000
export CHRISTINA_SECTION_CHAR_FLOOR=500
export CHRISTINA_SECTION_CHAR_CEILING=6000
export CHRISTINA_RETRIEVER_LIMIT=10
# Hub path, role and checkpoint file come from env.hub.main.sh or env.hub.dev.sh (D177); source one.
export CHRISTINA_FANOUT_LIMIT=4
export CHRISTINA_CONSOLIDATION_RULES_VERSION=cr5
export CHRISTINA_CONSOLIDATE_MAX_OUTPUT_TOKENS=16000
# D161 iii: reasoning tokens reported and differ between '' and medium on this route (P8-F5).
export CHRISTINA_REASONING_EFFORT=medium
# D161 (amended 2026-09-29, P8-F5): pinned to Google Vertex global, a ZDR endpoint with native
# structured output; no fallback host.
export CHRISTINA_PROVIDER_ROUTING='{"order": ["google-vertex/global"], "allow_fallbacks": false, "zdr": true}'
export CHRISTINA_BUSY_TIMEOUT_MS=5000
export CHRISTINA_USER_AGENT="christina/0.1 (+https://github.com/tri282)"
export CHRISTINA_LOG_LEVEL=INFO

# Consult knobs (D111), unchanged from the Baseten column.
export CHRISTINA_CONSULT_SUBQUESTION_CAP=3
# P8-D2 [reasoned]: the plan-driven arm's per-sub-question query cap.
export CHRISTINA_CONSULT_PLAN_QUERY_CAP=3
export CHRISTINA_CONSULT_LOOP_N=3
export CHRISTINA_CONSULT_WORKER_MAX_TURNS=6
export CHRISTINA_CONSULT_MAX_PROPOSALS=3
export CHRISTINA_CONSULT_FANOUT_LIMIT=4
# D211: the mode an ask_hub call without `mode` resolves to; shipped low | medium (P9-F9).
export CHRISTINA_CONSULT_MODE=medium
# D198, D204: paper lookup (answer-affecting). OpenAlex search, arXiv search on its failure.
export CHRISTINA_PAPER_LOOKUP=on
export CHRISTINA_CONSULT_MAX_LOOKUPS=3
export CHRISTINA_LOOKUP_RESULTS_PER_QUERY=10
export CHRISTINA_LOOKUP_ENGINE=openalex
export CHRISTINA_CONSULT_MAX_STEPS=72
# 360 (was 180): D216 re-ruled from the loop-fts5-raised row (P9-F9, operator 2026-10-02).
export CHRISTINA_CONSULT_MAX_WALL_S=360
# 240000 (was 120000): D216 re-ruled from the loop-fts5-raised row (P9-F9, operator 2026-10-02).
export CHRISTINA_CONSULT_MAX_TOKENS=240000
# mode="low" only: plan-dense's measured 9k column ceilings (P9-F9, operator ruling 2026-10-02).
export CHRISTINA_CONSULT_MAX_TOKENS_LOW=120000
export CHRISTINA_CONSULT_MAX_WALL_S_LOW=180
# D162 (overturned on the value, kept on the shape): 0.50 on every column, so the token ceiling
# trips first here too.
export CHRISTINA_CONSULT_MAX_USD=0.50
# 100: P9-F4, a 28-section paper needs 99 (spans + second looks + 3 x sections + 5); max used 77 (operator 2026-10-01).
export CHRISTINA_INGEST_MAX_STEPS=100
export CHRISTINA_INGEST_MAX_WALL_S=1000
export CHRISTINA_INGEST_MAX_TOKENS=225000
export CHRISTINA_INGEST_MAX_USD=0.06

# D176 (operator input 3, 2026-09-30, [estimate]): requests/day per quota scope and this process's
# usd_notional ceiling. Values are for the operator shell (ingest/approve); a spawned ingest inherits
# the approve shell's value (flagged R1). serve and the runner state their own (phase-9-build.md).
# Cheap and deep are one scope here (both Sonnet), so the two rpd values must be equal (D174).
export CHRISTINA_RPD_CHEAP=2000
export CHRISTINA_RPD_DEEP=2000
# Read only when CHRISTINA_RETRIEVER=dense (P9 Gap ruling 2).
export CHRISTINA_EMBED_RPD=2000
export CHRISTINA_DECIDE_RPD=2000
export CHRISTINA_PROCESS_MAX_USD=0.25
# D208: lookup requests/day per host, read only when CHRISTINA_PAPER_LOOKUP=on. Operator shell values
# [estimate]; serve 200 / 200, runner 100 / 1000 (operator ruling 2026-09-30, index Gap P6).
export CHRISTINA_LOOKUP_RPD_OPENALEX=100
export CHRISTINA_LOOKUP_RPD_ARXIV=200

# The Sonnet column stays on FTS5 (A1: Sonnet x dense is out of P8). The embed_* fields below are
# read only when CHRISTINA_RETRIEVER=dense (index Gap 2).
export CHRISTINA_RETRIEVER=fts5
export CHRISTINA_EMBED_MODEL=qwen/qwen3-embedding-8b
export CHRISTINA_EMBED_BASE_URL=https://openrouter.ai/api/v1
# D169: the pinned OpenRouter -> DeepInfra route (the P6-F13 pin), ZDR, no fallback - the only
# route the live embedding path is scoped to run over.
export CHRISTINA_EMBED_ROUTING='{"order": ["deepinfra"], "allow_fallbacks": false, "zdr": true}'
export CHRISTINA_EMBED_API_KEY="$OPENROUTER_API_KEY"

# D185/D186: the ingest screen (Jev on OpenRouter, the P8-F18 ZDR pin) and its routing edges, all
# required on every process. LOOK_AT/HOLD_AT are R5's starting points; 9g's tune half may restate them.
export CHRISTINA_SCREEN_MODEL=typesafe/jev-1.13
export CHRISTINA_SCREEN_BASE_URL=https://openrouter.ai/api/v1
export CHRISTINA_SCREEN_ROUTING='{"order": ["typesafe"], "allow_fallbacks": false, "zdr": true}'
export CHRISTINA_SCREEN_API_KEY="$OPENROUTER_API_KEY"
export CHRISTINA_LOOK_AT=0.1
export CHRISTINA_HOLD_AT=0.5
