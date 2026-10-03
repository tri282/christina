# P1 binding: Baseten Model API (C0 (b), operator 2026-09-20). Source it, do not commit a key.
# The real key stays in the shell/.env: BASETEN_API_KEY is mapped into the name Settings expects.
export CHRISTINA_PROVIDER=baseten
export CHRISTINA_PROVIDER_BASE_URL=https://inference.baseten.co/v1
export CHRISTINA_API_KEY="$BASETEN_API_KEY"
export CHRISTINA_TIER_DEEP_MODEL=openai/gpt-oss-120b
# gpt-oss-20b is not on the shared Model API at all (P1-F1, HTTP 404), so P0's cheap model cannot
# be carried over. summarize sends no schema, so a different cheap model touches prose only.
export CHRISTINA_TIER_CHEAP_MODEL=deepseek-ai/DeepSeek-V4-Flash-0731
# The wire role each tier's instruction turn is sent in: system | developer | user (folded, stamped
# no_system_role). gpt-oss on Baseten follows `developer` and not `system` (P4pre-F3..F5). The cheap
# tier's `system` is unmeasured. Restate both on any model swap.
export CHRISTINA_TIER_DEEP_AUTHORITY_ROLE=developer
export CHRISTINA_TIER_CHEAP_AUTHORITY_ROLE=system
# The only card with a typesafe/jev-1.13 row (F6): an unpriced screen call trips the process ceiling.
export CHRISTINA_RATE_CARD_PATH=pricing/2026-09-30.json
export CHRISTINA_TEMPERATURE=0
# 5000 truncated an extract response on identical input (P1-F5). 8000 is under the model ceiling and
# raises the reservation, which lowers C_eff: see P1-F4's table.
export CHRISTINA_MAX_OUTPUT_TOKENS=8000
export CHRISTINA_SECTION_CHAR_FLOOR=500
export CHRISTINA_SECTION_CHAR_CEILING=6000
export CHRISTINA_RETRIEVER_LIMIT=10
# Hub path, role and checkpoint file come from env.hub.main.sh or env.hub.dev.sh (D177); source one.
export CHRISTINA_FANOUT_LIMIT=4
# Consolidation (D46-D63). The rules version must match the code's; one arm exists (D60), so there
# is no arm to select. gpt-oss-120b spends completion tokens on reasoning (P1-F5), and a digest v2
# listing ran 4.4k-6.3k with one cut off at 8000 (P1b-F19), hence 16000.
export CHRISTINA_CONSOLIDATION_RULES_VERSION=cr5
export CHRISTINA_CONSOLIDATE_MAX_OUTPUT_TOKENS=16000
# D75 fallback lever, unbuilt as an arm: empty means the request payload is byte-identical to today.
# Set low|medium|high only as a measured arm if D77 fails on gpt-oss-120b at unset.
export CHRISTINA_REASONING_EFFORT=
# D161: '' sends no `provider` routing object, byte-identical to the pre-D161 request. Baseten is
# not routed.
export CHRISTINA_PROVIDER_ROUTING=
# D155: this column stays FTS5; `serve` never reads this field, and the embed_* fields below are
# not required at fts5 (index Gap 2).
export CHRISTINA_RETRIEVER=fts5
# Dense retrieval (P8-D4, D155, D169): read when CHRISTINA_RETRIEVER=dense (the grid's dense
# Baseten columns set it per column) and by every mode="low" consult (D211). The query embedding goes to OpenRouter, pinned to DeepInfra,
# ZDR, no fallback; OPENROUTER_API_KEY stays in the shell/.env.
export CHRISTINA_EMBED_MODEL=qwen/qwen3-embedding-8b
export CHRISTINA_EMBED_BASE_URL=https://openrouter.ai/api/v1
export CHRISTINA_EMBED_ROUTING='{"order": ["deepinfra"], "allow_fallbacks": false, "zdr": true}'
export CHRISTINA_EMBED_API_KEY="$OPENROUTER_API_KEY"
export CHRISTINA_BUSY_TIMEOUT_MS=5000
export CHRISTINA_USER_AGENT="christina/0.1 (+https://github.com/tri282)"
export CHRISTINA_LOG_LEVEL=INFO

# Consult knobs (D111). loop_n and max_proposals (propose's hard cap per consult, D6) are the
# operator's provisional values.
export CHRISTINA_CONSULT_SUBQUESTION_CAP=3
# P8-D2 [reasoned]: the plan-driven arm's per-sub-question query cap.
export CHRISTINA_CONSULT_PLAN_QUERY_CAP=3
export CHRISTINA_CONSULT_LOOP_N=3
# D114 (operator 2026-09-24): both measured workers used all 6 of 6 turns and never returned a
# final note (P3-F3), so the bound stays at the measured value pending the tool-message protocol fix.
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
# The four consult ceilings, operator-ruled (D108, 2026-09-24), per consult run.
export CHRISTINA_CONSULT_MAX_STEPS=72
# 360 (was 180): D216 re-ruled from the loop-fts5-raised row (P9-F9, operator 2026-10-02).
export CHRISTINA_CONSULT_MAX_WALL_S=360
# 240000 (was 120000): D216 re-ruled from the loop-fts5-raised row (P9-F9, operator 2026-10-02).
export CHRISTINA_CONSULT_MAX_TOKENS=240000
# mode="low" only: plan-dense's measured 9k column ceilings (P9-F9, operator ruling 2026-10-02).
export CHRISTINA_CONSULT_MAX_TOKENS_LOW=120000
export CHRISTINA_CONSULT_MAX_WALL_S_LOW=180
export CHRISTINA_CONSULT_MAX_USD=0.05
# The spawned ingest's ceilings, per paper (D108, operator 2026-09-24).
# 100: P9-F4, a 28-section paper needs 99 (spans + second looks + 3 x sections + 5); max used 77 (operator 2026-10-01).
export CHRISTINA_INGEST_MAX_STEPS=100
export CHRISTINA_INGEST_MAX_WALL_S=1000
export CHRISTINA_INGEST_MAX_TOKENS=225000
export CHRISTINA_INGEST_MAX_USD=0.06

# D176 (operator input 3, 2026-09-30, [estimate]): requests/day per quota scope and this process's
# usd_notional ceiling. Values are for the operator shell (ingest/approve); a spawned ingest inherits
# the approve shell's value (flagged R1). serve and the runner state their own (phase-9-build.md).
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

# D185/D186: the ingest screen (Jev on OpenRouter, the P8-F18 ZDR pin) and its routing edges, all
# required on every process. LOOK_AT/HOLD_AT are R5's starting points; 9g's tune half may restate them.
export CHRISTINA_SCREEN_MODEL=typesafe/jev-1.13
export CHRISTINA_SCREEN_BASE_URL=https://openrouter.ai/api/v1
export CHRISTINA_SCREEN_ROUTING='{"order": ["typesafe"], "allow_fallbacks": false, "zdr": true}'
export CHRISTINA_SCREEN_API_KEY="$OPENROUTER_API_KEY"
export CHRISTINA_LOOK_AT=0.1
export CHRISTINA_HOLD_AT=0.5
