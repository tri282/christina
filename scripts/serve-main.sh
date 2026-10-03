#!/usr/bin/env bash
# MCP launcher for `christina serve` on the main hub: keys stay in .env, not in the client config (D177).
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; source .env; set +a
source env.baseten.example.sh
source env.hub.main.sh
export CHRISTINA_PROCESS_MAX_USD=1.00   # serve's process ceiling (operator input 3, P9-F2)
export CHRISTINA_LOOKUP_RPD_OPENALEX=200   # serve's OpenAlex lookup rpd (D208, index Gap P6)
exec .venv/bin/python -m src.cli serve
