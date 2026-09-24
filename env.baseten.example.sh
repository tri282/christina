# P1 binding: Baseten Model API (C0 (b), operator 2026-09-20). Source it, do not commit a key.
# The real key stays in the shell/.env: BASETEN_API_KEY is mapped into the name Settings expects.
export CHRISTINA_PROVIDER=baseten
export CHRISTINA_PROVIDER_BASE_URL=https://inference.baseten.co/v1
export CHRISTINA_API_KEY="$BASETEN_API_KEY"
export CHRISTINA_TIER_DEEP_MODEL=openai/gpt-oss-120b
# gpt-oss-20b is not on the shared Model API at all (P1-F1, HTTP 404), so P0's cheap model cannot
# be carried over. summarize sends no schema, so a different cheap model touches prose only.
export CHRISTINA_TIER_CHEAP_MODEL=deepseek-ai/DeepSeek-V4-Flash-0731
export CHRISTINA_RATE_CARD_PATH=pricing/2026-09-20.json
export CHRISTINA_TEMPERATURE=0
# 5000 truncated an extract response on identical input (P1-F5). 8000 is under the model ceiling and
# raises the reservation, which lowers C_eff: see P1-F4's table.
export CHRISTINA_MAX_OUTPUT_TOKENS=8000
export CHRISTINA_SECTION_CHAR_FLOOR=500
export CHRISTINA_SECTION_CHAR_CEILING=6000
export CHRISTINA_RETRIEVER_LIMIT=10
export CHRISTINA_HUB_PATH=data/hub/hub.db
export CHRISTINA_CHECKPOINT_PATH=data/hub/checkpoints.db
export CHRISTINA_FANOUT_LIMIT=4
# Consolidation (D46-D63). The rules version must match the code's; one arm exists (D60), so there
# is no arm to select. gpt-oss-120b spends completion tokens on reasoning (P1-F5), and a digest v2
# listing ran 4.4k-6.3k with one cut off at 8000 (P1b-F19), hence 16000.
export CHRISTINA_CONSOLIDATION_RULES_VERSION=cr5
export CHRISTINA_CONSOLIDATE_MAX_OUTPUT_TOKENS=16000
# D75 fallback lever, unbuilt as an arm: empty means the request payload is byte-identical to today.
# Set low|medium|high only as a measured arm if D77 fails on gpt-oss-120b at unset.
export CHRISTINA_REASONING_EFFORT=
export CHRISTINA_BUSY_TIMEOUT_MS=5000
export CHRISTINA_USER_AGENT="christina/0.1 (+https://github.com/tri282)"
export CHRISTINA_LOG_LEVEL=INFO

# Consult knobs (D111). loop_n/max_proposals/fanout_limit are placeholders: nothing reads them yet
# (decide() step 4 and propose are unbuilt), but Settings.from_env requires every field.
export CHRISTINA_CONSULT_SUBQUESTION_CAP=1
export CHRISTINA_CONSULT_LOOP_N=3
# D114 (operator 2026-09-24): both measured workers used all 6 of 6 turns and never returned a
# final note (P3-F3), so the bound stays at the measured value pending the tool-message protocol fix.
export CHRISTINA_CONSULT_WORKER_MAX_TURNS=6
export CHRISTINA_CONSULT_MAX_PROPOSALS=3
export CHRISTINA_CONSULT_FANOUT_LIMIT=4
# The four consult ceilings, operator-ruled (D108, 2026-09-24), per consult run.
export CHRISTINA_CONSULT_MAX_STEPS=40
export CHRISTINA_CONSULT_MAX_WALL_S=600
export CHRISTINA_CONSULT_MAX_TOKENS=150000
export CHRISTINA_CONSULT_MAX_USD=0.05
# The spawned ingest's ceilings (D108): usd is operator-stated ("0.05 per paper"); steps/wall/tokens
# are open per D108's ruling note (hub-of-record max over 31 ingests: 43 steps, 158109 tokens) and
# placeholders here pending that ruling.
export CHRISTINA_INGEST_MAX_STEPS=60
export CHRISTINA_INGEST_MAX_WALL_S=600
export CHRISTINA_INGEST_MAX_TOKENS=200000
export CHRISTINA_INGEST_MAX_USD=0.05
