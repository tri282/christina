"""A/B eval arm B driver: one `claude -p` per question under D133's frozen isolation tuple, revised
2026-09-26 (subscription billing, hand-composed isolation, fail-closed `system/init` witness). See
plans/christina/02-decide/d131-p5-harness.md D133 + its revision.

Nothing here calls the real `claude` binary itself - `claude_binary` is a parameter so a test injects
a fixture script; running the real thing is `[RUN - needs approval]`, never this module's default.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.cli import code_rev
from src.hub.runs import get_run, set_run_output, set_run_status, start_run
from src.prompts.registry import get as get_prompt
from src.prompts.registry import prompt_set_version

#: The positive tool surface (D133): the six id-bearing granular tools, nothing else.
ALLOWED_TOOLS: tuple[str, ...] = (
    "mcp__christina__search_hub",
    "mcp__christina__list_papers",
    "mcp__christina__get_paper",
    "mcp__christina__get_claim",
    "mcp__christina__get_span",
    "mcp__christina__get_digest",
)
#: Named twice over (server-side D132 unbinding, client-side here): `ask_hub` and the rowless
#: `hub_status` (a call to it would make num_turns and run_step disagree by a row that cannot exist).
DISALLOWED_TOOLS: tuple[str, ...] = ("mcp__christina__ask_hub", "mcp__christina__hub_status")

#: D109's answer subset, the schema arm B is asked to fill exactly (`--json-schema`).
ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "disposition": {"type": "string", "enum": ["answered", "not_in_hub"]},
        "assertions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "tag": {"type": "string", "enum": ["hub-grounded", "model-knowledge"]},
                    "citations": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["text", "tag", "citations"],
                "additionalProperties": False,
            },
        },
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "span_id": {"type": "integer"},
                    "claim_id": {"type": ["integer", "null"]},
                    "quote": {"type": "string"},
                },
                "required": ["span_id", "claim_id", "quote"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["answer", "disposition", "assertions", "citations"],
    "additionalProperties": False,
}
_ANSWER_SCHEMA_SHA16 = hashlib.sha256(
    json.dumps(ANSWER_SCHEMA, sort_keys=True).encode("utf-8")
).hexdigest()[:16]

RATE_CARD = "anthropic-list-2026-06-24"
#: USD per million tokens (D133 revision, P5-F1 measured against Claude Code's own `total_cost_usd`).
#: Only a priced model produces a number; any other model name is `None`, never guessed.
_PRICES_PER_MTOK: dict[str, dict[str, float]] = {
    "claude-sonnet-5": {"input": 2.0, "cache_write_1h": 4.0, "cache_read": 0.20, "output": 10.0},
}

#: `plugins` builtin allow-list under the D133 revision's witness (agent-md, telemetry).
_ALLOWED_PLUGINS = frozenset({"agents-md", "telemetry"})


@dataclass(frozen=True)
class ArmBTuple:
    """D133's frozen tuple (+ the 2026-09-26 revision): every member the argv/isolation depend on.
    A change to any field is a new arm (D133); `config_version()` is this tuple's own hash, so
    the stamp and the argv can never drift apart."""

    claude_binary: str
    model: str
    effort: str
    retriever_limit: int
    #: The measured first-turn baseline plus a margin (D133 revision); no default, a stray import of the
    #: operator's environment must move this number, never inherit a convenient one.
    first_turn_context_ceiling: int
    claude_version: str
    allowed_tools: tuple[str, ...] = ALLOWED_TOOLS
    disallowed_tools: tuple[str, ...] = DISALLOWED_TOOLS
    tools: str = ""
    permission_mode: str = "dontAsk"
    permission_prompts: str = "none"
    setting_sources: str = ""
    disable_slash_commands: bool = True
    settings_json: str = '{"disableAllHooks": true, "autoMemoryEnabled": false}'
    strict_mcp_config: bool = True
    cwd_kind: str = "scratch"

    def canonical(self) -> dict[str, Any]:
        """The tuple's canonical, sorted-key form. `claude_binary` is a test/deploy path, not an arm
        member, and is deliberately excluded."""
        return {
            "allowed_tools": list(self.allowed_tools),
            "bare": False,
            "cwd_kind": self.cwd_kind,
            "claude_version": self.claude_version,
            "disable_slash_commands": self.disable_slash_commands,
            "disallowed_tools": list(self.disallowed_tools),
            "effort": self.effort,
            "json_schema_sha16": _ANSWER_SCHEMA_SHA16,
            "model": self.model,
            "permission_mode": self.permission_mode,
            "permission_prompts": self.permission_prompts,
            "retriever_limit": self.retriever_limit,
            "setting_sources": self.setting_sources,
            "settings_json": self.settings_json,
            "strict_mcp_config": self.strict_mcp_config,
            "tools": self.tools,
        }

    def config_version(self) -> str:
        payload = json.dumps(self.canonical(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()[:16]


class ArmBRefused(Exception):
    """The driver refused to start (D133): a bad tool surface is a bug caught before any spend,
    never a session that runs and is scored down afterward."""


def validate_tuple(tup: ArmBTuple) -> None:
    """Refuse a session whose allow list contains `ask_hub` or a non-`mcp__christina__`
    tool, or whose `--tools` is non-empty."""
    if tup.tools != "":
        raise ArmBRefused(f"--tools must be empty, got {tup.tools!r}")
    for tool in tup.allowed_tools:
        if not tool.startswith("mcp__christina__"):
            raise ArmBRefused(f"allow list has a non-christina tool: {tool!r}")
        if tool == "mcp__christina__ask_hub":
            raise ArmBRefused("allow list must never include ask_hub")


def build_mcp_config(
    *,
    hub_path: str,
    busy_timeout_ms: int,
    retriever_limit: int,
    run_id: str,
    target: str,
    parent_run_id: str,
    config_version: str,
    python_executable: str,
    repo_root: str,
) -> dict[str, Any]:
    """The `mcp-config.json` the driver writes for `--mcp-config`. No provider variable is placed
    here (`CHRISTINA_API_KEY`/`ANTHROPIC_API_KEY`), and D132 makes `ask_hub` unbindable on the
    server side regardless of what a stray key would do."""
    return {
        "mcpServers": {
            "christina": {
                "command": python_executable,
                "args": ["-m", "src.cli", "serve"],
                "env": {
                    "CHRISTINA_HUB_PATH": hub_path,
                    "CHRISTINA_BUSY_TIMEOUT_MS": str(busy_timeout_ms),
                    "CHRISTINA_RETRIEVER_LIMIT": str(retriever_limit),
                    "CHRISTINA_EVAL_ARM": "B",
                    "CHRISTINA_RUN_ID": run_id,
                    "CHRISTINA_EVAL_TARGET": target,
                    "CHRISTINA_PARENT_RUN_ID": parent_run_id,
                    "CHRISTINA_CONFIG_VERSION": config_version,
                    "PYTHONPATH": repo_root,
                },
            }
        }
    }


def build_argv(
    tup: ArmBTuple, *, mcp_config_path: str, system_prompt: str, question_prompt: str,
) -> list[str]:
    """Argv built only from the frozen tuple plus the two rendered prompt halves and the config
    file's path - nothing here reads the shell environment. A golden-argv test mutates one tuple
    field at a time and checks both the argv and `config_version()` move together."""
    validate_tuple(tup)
    return [
        tup.claude_binary, "-p",
        "--setting-sources", tup.setting_sources,
        "--settings", tup.settings_json,
        "--disable-slash-commands",
        "--strict-mcp-config",
        "--mcp-config", mcp_config_path,
        "--tools", tup.tools,
        "--allowedTools", " ".join(tup.allowed_tools),
        "--disallowedTools", " ".join(tup.disallowed_tools),
        "--model", tup.model,
        "--effort", tup.effort,
        "--permission-mode", tup.permission_mode,
        "--permission-prompts", tup.permission_prompts,
        "--no-session-persistence",
        "--system-prompt", system_prompt,
        "--json-schema", json.dumps(ANSWER_SCHEMA, separators=(",", ":")),
        "--output-format", "stream-json",
        "--verbose",
        question_prompt,
    ]


def _stream_json(stdout: str) -> list[dict[str, Any]]:
    lines = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            lines.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return lines


def check_witness(system_init: dict[str, Any], first_turn_tokens: int | None, tup: ArmBTuple) -> str | None:
    """The fail-closed isolation witness (D133 revision). Returns `None` when every axis holds, else
    `"arm_b_env_contaminated"`."""
    plugins = {p.get("name") if isinstance(p, dict) else p for p in system_init.get("plugins", [])}
    if not plugins <= _ALLOWED_PLUGINS:
        return "arm_b_env_contaminated"
    if list(system_init.get("skills", [])) != []:
        return "arm_b_env_contaminated"
    if set(system_init.get("tools", [])) != set(tup.allowed_tools):
        return "arm_b_env_contaminated"
    mcp_servers = system_init.get("mcp_servers", [])
    if not any(
        s.get("name") == "christina" and s.get("status") == "connected" for s in mcp_servers
    ):
        return "arm_b_env_contaminated"
    if system_init.get("model") != tup.model:
        return "arm_b_env_contaminated"
    if system_init.get("apiKeySource") != "none":
        return "arm_b_env_contaminated"
    if first_turn_tokens is not None and first_turn_tokens > tup.first_turn_context_ceiling:
        return "arm_b_env_contaminated"
    return None


def first_turn_tokens(lines: list[dict[str, Any]]) -> int | None:
    """Context size of the first model request: the indirect CLAUDE.md witness (D133 revision, P5-F1).
    Read from the first `assistant` message's `usage`; `None` when the session produced no turn."""
    for line in lines:
        if line.get("type") == "assistant":
            usage = (line.get("message") or {}).get("usage") or {}
            return (
                int(usage.get("input_tokens", 0)) + int(usage.get("cache_creation_input_tokens", 0))
                + int(usage.get("cache_read_input_tokens", 0))
            )
    return None


def usd_notional(usage: dict[str, Any], model_usage: dict[str, Any], model: str) -> tuple[float | None, bool]:
    """`(usd_notional, unpriced)` from the `result` line's session-total `usage`. Unpriced when the
    model has no rate-card row, any other model appears in `modelUsage`, or a 5-minute cache-write
    bucket appears (D133 revision: Claude Code writes 1h only; a 5m bucket is never guessed)."""
    prices = _PRICES_PER_MTOK.get(model)
    if prices is None or not usage or set(model_usage) != {model}:
        return None, True
    split = usage.get("cache_creation") or {}
    if int(split.get("ephemeral_5m_input_tokens", 0)) > 0:
        return None, True
    total = (
        int(usage.get("input_tokens", 0)) * prices["input"]
        + int(usage.get("cache_creation_input_tokens", 0)) * prices["cache_write_1h"]
        + int(usage.get("cache_read_input_tokens", 0)) * prices["cache_read"]
        + int(usage.get("output_tokens", 0)) * prices["output"]
    ) / 1_000_000
    return total, False


def _parse_structured_output(result_line: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """`structured_output` first; if absent, fall back to parsing the `result` text as JSON. Neither
    parses -> absent, with a reason, never a skipped question (D10)."""
    structured = result_line.get("structured_output")
    if isinstance(structured, dict):
        return structured, None
    text = result_line.get("result")
    if isinstance(text, str):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed, None
    return None, "unparseable_output"


def run_session(
    conn: sqlite3.Connection,
    *,
    tup: ArmBTuple,
    question: str,
    run_id: str,
    target: str,
    parent_run_id: str,
    hub_path: str,
    busy_timeout_ms: int,
    wall_s: float,
    scratch_dir: str,
    python_executable: str = "python",
    repo_root: str | None = None,
) -> dict[str, Any]:
    """Run one arm B session end to end: build argv from `tup` alone, run it under `env -i`, parse
    `stream-json`, apply the fail-closed witness, and write `output_json` via `set_run_output`
    (D132's CAS). `run_id`/`target`/`parent_run_id` are harness-minted (D132), never read back from
    the subprocess. `output_json` is always written - an absent or unparseable answer is a row with
    `output_absent_reason`, never a skipped question (D10)."""
    validate_tuple(tup)
    repo_root = repo_root or os.getcwd()
    config_version = tup.config_version()
    scratch = Path(scratch_dir)
    mcp_config_path = scratch / "mcp-config.json"
    mcp_config = build_mcp_config(
        hub_path=hub_path, busy_timeout_ms=busy_timeout_ms, retriever_limit=tup.retriever_limit,
        run_id=run_id, target=target, parent_run_id=parent_run_id, config_version=config_version,
        python_executable=python_executable, repo_root=repo_root,
    )
    mcp_config_path.write_text(json.dumps(mcp_config), encoding="utf-8")

    prompt = get_prompt("instruction")
    rendered = prompt.render({}, {"question": question})
    system_prompt = dict(rendered.messages)["system"]
    question_prompt = dict(rendered.messages)["user"]

    argv = build_argv(
        tup, mcp_config_path=str(mcp_config_path), system_prompt=system_prompt,
        question_prompt=question_prompt,
    )
    #: `env -i`: only these three names reach `claude` (D132's residual on env inheritance made
    #: moot for `ask_hub`; this scrubs `CHRISTINA_*`/provider keys from the operator's own shell).
    env = {
        "PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""),
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    }
    try:
        proc = subprocess.run(
            argv, cwd=str(scratch), env=env, capture_output=True, text=True, timeout=wall_s, check=False,
        )
        stdout, stderr, timed_out = proc.stdout, proc.stderr, False
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        timed_out = True
    lines = _stream_json(stdout)
    system_init = next((l for l in lines if l.get("type") == "system" and l.get("subtype") == "init"), None)
    result_line = next((l for l in reversed(lines) if l.get("type") == "result"), None)

    output: dict[str, Any]
    status: str
    if timed_out or system_init is None or result_line is None:
        reason = "timeout" if timed_out else "no_stream_json"
        output = {"output_absent_reason": reason, "arm_b": {"stderr": stderr[-2000:]}}
        status = "failed"
    else:
        first_turn = first_turn_tokens(lines)
        contamination = check_witness(system_init, first_turn, tup)
        model_usage = result_line.get("modelUsage") or {}
        usage = result_line.get("usage") or {}
        notional, unpriced = usd_notional(usage, model_usage, tup.model)
        arm_b_block = {
            "result": result_line.get("result"),
            "num_turns": result_line.get("num_turns"),
            "permission_denials": result_line.get("permission_denials", []),
            "is_error": result_line.get("is_error"),
            "total_cost_usd": result_line.get("total_cost_usd"),
            "modelUsage": model_usage,
            "usage": usage,
            "first_turn_tokens": first_turn,
            "duration_api_ms": result_line.get("duration_api_ms"),
            "session_id": result_line.get("session_id"),
            "rate_card": RATE_CARD, "usd_notional": notional, "usd_notional_unpriced": unpriced,
            "usd_actual": 0.0, "metered": False,
        }
        if contamination is not None:
            output = {"output_absent_reason": contamination, "arm_b": arm_b_block}
            status = "failed"
        elif result_line.get("is_error"):
            output = {"output_absent_reason": "is_error", "arm_b": arm_b_block}
            status = "failed"
        else:
            structured, absent_reason = _parse_structured_output(result_line)
            if structured is None:
                output = {"output_absent_reason": absent_reason, "arm_b": arm_b_block}
                status = "failed"
            else:
                disposition = structured.get("disposition")
                arm_b_block["disposition"] = disposition
                output = {
                    "question": question,
                    "answer": structured.get("answer"),
                    "answer_untrusted": True,
                    "assertions": structured.get("assertions", []),
                    "citations": structured.get("citations", []),
                    "citation_scorer_version": None,  # filled by ab_score (D132)
                    "anchor_rules_version": None,
                    #: D133 revision ruling 6: not_in_hub -> GAP, so the disposition axis reads one
                    #: column for both arms.
                    "degradation_rung": "GAP" if disposition == "not_in_hub" else "FULL",
                    "partial": False, "proposals": [], "judge_verdict": None, "judge_gaps": None,
                    "arm_b": arm_b_block,
                }
                status = "completed"

    if get_run(conn, run_id) is None:
        # `serve` never started (no MCP connection), so no row exists: the driver opens it with the
        # same stamps rather than lose the question from the denominator.
        output["serve_started"] = False
        start_run(
            conn, run_id=run_id, kind="eval", target=target, config_version=config_version,
            prompt_set_version=prompt_set_version("armb"), code_rev=code_rev(), retriever="fts5",
            eval_arm="B", parent_run_id=parent_run_id,
        )
    if not set_run_output(conn, run_id, json.dumps(output)):
        raise RuntimeError(f"run {run_id} output_json already written or not an eval row")
    set_run_status(conn, run_id, status)
    return output
