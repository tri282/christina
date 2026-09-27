#!/usr/bin/env python3
"""A fake `claude` executable for offline arm B tests. Never the real binary: picks a
canned `stream-json` fixture off a `CASE_*` marker embedded in its own `-p` prompt argument (the
fenced question), since `eval/ab_arm_b.py` runs it under `env -i` and no other channel survives.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ALLOWED_TOOLS = [
    "mcp__christina__search_hub", "mcp__christina__list_papers", "mcp__christina__get_paper",
    "mcp__christina__get_claim", "mcp__christina__get_span", "mcp__christina__get_digest",
]

CLEAN_INIT = {
    "type": "system", "subtype": "init", "model": "claude-sonnet-5", "tools": ["StructuredOutput", *ALLOWED_TOOLS],
    "mcp_servers": [{"name": "christina", "status": "connected"}],
    "plugins": [
        {"name": "agents-md", "path": "builtin", "source": "agents-md@builtin"},
        {"name": "telemetry", "path": "builtin", "source": "telemetry@builtin"},
    ],
    "skills": [], "apiKeySource": "none",
}

#: Shapes copied from the P5-F1 probe 2 dump (Claude Code 2.1.283).
FIRST_TURN = {
    "type": "assistant",
    "message": {"model": "claude-sonnet-5", "usage": {
        "input_tokens": 2, "cache_creation_input_tokens": 1887, "cache_read_input_tokens": 0,
        "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 1887},
        "output_tokens": 24,
    }},
}

RESULT_USAGE = {
    "input_tokens": 4, "cache_creation_input_tokens": 3231, "cache_read_input_tokens": 1887,
    "output_tokens": 37,
    "cache_creation": {"ephemeral_1h_input_tokens": 3231, "ephemeral_5m_input_tokens": 0},
}

SUCCESS_STRUCTURED = {
    "answer": "Yes, per span 1.", "disposition": "answered",
    "assertions": [{"text": "Yes, per span 1.", "tag": "hub-grounded", "citations": [0]}],
    "citations": [{"span_id": 1, "claim_id": None, "quote": "the quoted text"}],
}

BASE_USAGE = {
    "claude-sonnet-5": {
        "inputTokens": 4, "cacheCreationInputTokens": 3231, "cacheReadInputTokens": 1887,
        "outputTokens": 37, "costUSD": 0.0136794,
    }
}


def emit(*lines: dict) -> None:
    for line in lines:
        print(json.dumps(line))


def main() -> int:
    prompt = sys.argv[-1]

    # Like the real binary: a --mcp-config path that does not exist (resolved against this process's
    # cwd) fails before any output.
    if "--mcp-config" in sys.argv:
        config = sys.argv[sys.argv.index("--mcp-config") + 1]
        if not Path(config).is_file():
            print(f"Error: Invalid MCP configuration:\nMCP config file not found: {Path(config).resolve()}",
                  file=sys.stderr)
            return 1

    if "CASE_NO_OUTPUT" in prompt:
        return 1

    if "CASE_SUCCESS" in prompt:
        emit(
            CLEAN_INIT, FIRST_TURN,
            {"type": "result", "subtype": "success", "is_error": False,
             "structured_output": SUCCESS_STRUCTURED, "num_turns": 2, "permission_denials": [],
             "total_cost_usd": 0.0137, "duration_api_ms": 1200, "session_id": "s1",
             "modelUsage": BASE_USAGE, "usage": RESULT_USAGE},
        )
        return 0

    if "CASE_NOT_IN_HUB" in prompt:
        emit(
            CLEAN_INIT, FIRST_TURN,
            {"type": "result", "subtype": "success", "is_error": False,
             "structured_output": {"answer": "", "disposition": "not_in_hub", "assertions": [], "citations": []},
             "num_turns": 2, "permission_denials": [], "total_cost_usd": 0.01, "duration_api_ms": 900,
             "session_id": "s2", "modelUsage": BASE_USAGE, "usage": RESULT_USAGE},
        )
        return 0

    if "CASE_IS_ERROR" in prompt:
        emit(
            CLEAN_INIT, FIRST_TURN,
            {"type": "result", "subtype": "error", "is_error": True, "result": "provider error",
             "num_turns": 1, "permission_denials": [], "total_cost_usd": 0.0, "duration_api_ms": 100,
             "session_id": "s3", "modelUsage": {}},
        )
        return 0

    if "CASE_MALFORMED" in prompt:
        emit(
            CLEAN_INIT, FIRST_TURN,
            {"type": "result", "subtype": "success", "is_error": False, "result": "not json at all",
             "num_turns": 2, "permission_denials": [], "total_cost_usd": 0.01, "duration_api_ms": 800,
             "session_id": "s4", "modelUsage": BASE_USAGE, "usage": RESULT_USAGE},
        )
        return 0

    if "CASE_DENIED_TOOL" in prompt:
        emit(
            CLEAN_INIT, FIRST_TURN,
            {"type": "result", "subtype": "success", "is_error": False,
             "structured_output": SUCCESS_STRUCTURED, "num_turns": 2,
             "permission_denials": [{"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {}}],
             "total_cost_usd": 0.0137, "duration_api_ms": 1200, "session_id": "s5",
             "modelUsage": BASE_USAGE, "usage": RESULT_USAGE},
        )
        return 0

    if "CASE_CONTAMINATED_PLUGIN" in prompt:
        init = dict(CLEAN_INIT, plugins=[*CLEAN_INIT["plugins"], {"name": "caveman", "path": "/home/u/.claude/plugins/cache/caveman", "source": "caveman@caveman"}])
        emit(
            init, FIRST_TURN,
            {"type": "result", "subtype": "success", "is_error": False,
             "structured_output": SUCCESS_STRUCTURED, "num_turns": 2, "permission_denials": [],
             "total_cost_usd": 0.0137, "duration_api_ms": 1200, "session_id": "s6",
             "modelUsage": BASE_USAGE, "usage": RESULT_USAGE},
        )
        return 0

    if "CASE_APIKEY_PRESENT" in prompt:
        init = dict(CLEAN_INIT, apiKeySource="ANTHROPIC_API_KEY")
        emit(
            init, FIRST_TURN,
            {"type": "result", "subtype": "success", "is_error": False,
             "structured_output": SUCCESS_STRUCTURED, "num_turns": 2, "permission_denials": [],
             "total_cost_usd": 0.0137, "duration_api_ms": 1200, "session_id": "s7",
             "modelUsage": BASE_USAGE, "usage": RESULT_USAGE},
        )
        return 0

    if "CASE_5M_CACHE" in prompt:
        usage = dict(RESULT_USAGE, cache_creation={"ephemeral_1h_input_tokens": 2731, "ephemeral_5m_input_tokens": 500})
        emit(
            CLEAN_INIT, FIRST_TURN,
            {"type": "result", "subtype": "success", "is_error": False,
             "structured_output": SUCCESS_STRUCTURED, "num_turns": 2, "permission_denials": [],
             "total_cost_usd": 0.005, "duration_api_ms": 700, "session_id": "s8", "modelUsage": BASE_USAGE, "usage": usage},
        )
        return 0

    if "CASE_TIMEOUT" in prompt:
        import time
        emit(CLEAN_INIT)
        sys.stdout.flush()
        time.sleep(30)
        return 0

    if "CASE_MAX_TURNS" in prompt:
        # D135/D141: unverified `result.subtype` spelling, named once (`MAX_TURNS_SUBTYPE`).
        emit(
            CLEAN_INIT, FIRST_TURN,
            {"type": "result", "subtype": "error_max_turns", "is_error": True,
             "result": "reached max turns", "num_turns": 24, "permission_denials": [],
             "total_cost_usd": 0.02, "duration_api_ms": 5000, "session_id": "s9",
             "modelUsage": BASE_USAGE, "usage": RESULT_USAGE},
        )
        return 0

    if "CASE_NO_TURN_ERROR" in prompt:
        # No assistant turn ever happened: D141 classes this transport, not a model outcome.
        emit(
            CLEAN_INIT,
            {"type": "result", "subtype": "error", "is_error": True, "result": "startup failure",
             "num_turns": 0, "permission_denials": [], "total_cost_usd": 0.0, "duration_api_ms": 50,
             "session_id": "s10", "modelUsage": {}},
        )
        return 0

    if "CASE_WINDOW_STOP" in prompt:
        emit(
            CLEAN_INIT, FIRST_TURN,
            {"type": "result", "subtype": "error", "is_error": True,
             "result": "five-hour rate limit reached", "num_turns": 3, "permission_denials": [],
             "total_cost_usd": 0.01, "duration_api_ms": 900, "session_id": "s11",
             "modelUsage": BASE_USAGE, "usage": RESULT_USAGE},
        )
        return 0

    if "CASE_MODEL_MISMATCH" in prompt:
        init = dict(CLEAN_INIT, model="claude-opus-4")
        emit(
            init, FIRST_TURN,
            {"type": "result", "subtype": "success", "is_error": False,
             "structured_output": SUCCESS_STRUCTURED, "num_turns": 2, "permission_denials": [],
             "total_cost_usd": 0.0137, "duration_api_ms": 1200, "session_id": "s12",
             "modelUsage": BASE_USAGE, "usage": RESULT_USAGE},
        )
        return 0

    # Unknown case: behave like CASE_NO_OUTPUT rather than guess.
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
