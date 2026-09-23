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
