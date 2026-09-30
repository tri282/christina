"""A/B eval arm B driver: one `claude -p` per question under D133's frozen isolation tuple, with
D135's per-session bound and D141's non-answer classing. See
plans/christina/02-decide/d131-p5-harness.md D133 + its revision, and d135-p5-set-axis.md D135/D141.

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

#: D141's closed enum for `output_absent_reason`. Nothing outside this set is
#: ever written; a new failure shape gets a new named constant here, never a free-text reason.
NON_ANSWER_CLASSES: frozenset[str] = frozenset({
    "arm_b_env_contaminated", "arm_b_model_mismatch", "transport", "window_stop", "timeout",
    "bound:turns", "is_error", "unparseable_output", "no_stream_json",
})

#: D141's three groups: 0 retries and in every denominator (model), 1 retry replacing the attempt
#: (transport), no retry and the batch halts (harness).
CLASS_GROUP: dict[str, str] = {
    "arm_b_env_contaminated": "harness", "arm_b_model_mismatch": "harness",
    "transport": "transport", "window_stop": "transport", "no_stream_json": "transport",
    "timeout": "model", "bound:turns": "model", "is_error": "model", "unparseable_output": "model",
}

#: Unverified until `B2` attempt 1 (D135/D141 residual): the `result.subtype` a max-turns trip
#: carries on Claude Code 2.1.283. Until read, a max-turns trip is indistinguishable from any other
#: `is_error` and lands in that class instead.
MAX_TURNS_SUBTYPE = "error_max_turns"

#: Unverified until `B2` attempt 1 (D141 residual): `P5-F1` saw a `rate_limit_event`'s utilisation
#: only, never an exhausted one. This is the field this driver would read for it once confirmed.
RATE_LIMIT_EVENT_TYPE = "rate_limit_event"


@dataclass(frozen=True)
class ArmBTuple:
    """D133's frozen tuple: every member the argv/isolation depend on.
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
    #: Arm B's per-session bound (D135): Claude Code's own `--max-turns`, `None`
    #: iff the binary rejects the flag (probed at zero spend, `B2` attempt 1) - a runaway session is
    #: then bounded by `wall_s` alone, stamped as such. No default: a bound this project controls
    #: must be stated, never inherited.
    max_turns: int | None
    #: The driver's subprocess timeout, required, no default (D135): a trip is `output_absent_reason
    #: = 'timeout'`, a model-class outcome, never a retry.
    wall_s: float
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
            "max_turns": self.max_turns,
            "model": self.model,
            "permission_mode": self.permission_mode,
            "permission_prompts": self.permission_prompts,
            "retriever_limit": self.retriever_limit,
            "setting_sources": self.setting_sources,
            "settings_json": self.settings_json,
            "strict_mcp_config": self.strict_mcp_config,
            "tools": self.tools,
            "wall_s": self.wall_s,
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
                    "CHRISTINA_HUB_ROLE": "dev",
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
    argv = [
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
    ]
    if tup.max_turns is not None:
        # D135: absent iff `--max-turns` was probed and rejected by the binary (`B2` attempt 1);
        # then arm B runs under `wall_s` alone, stamped as such via `config_version`.
        argv += ["--max-turns", str(tup.max_turns)]
    argv += [
        "--system-prompt", system_prompt,
        "--json-schema", json.dumps(ANSWER_SCHEMA, separators=(",", ":")),
        "--output-format", "stream-json",
        "--verbose",
        question_prompt,
    ]
    return argv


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


#: `--json-schema` adds this built-in tool: it is how the structured answer is returned, and it has
#: no side effect (P5-F3). The witness expects exactly the six hub tools plus this one.
STRUCTURED_OUTPUT_TOOL = "StructuredOutput"


def witness_axis(system_init: dict[str, Any], first_turn_tokens: int | None, tup: ArmBTuple) -> str | None:
    """The first isolation axis that fails (D133 revision), or `None` when every axis holds."""
    plugins = {p.get("name") if isinstance(p, dict) else p for p in system_init.get("plugins", [])}
    if not plugins <= _ALLOWED_PLUGINS:
        return "plugins"
    if list(system_init.get("skills", [])) != []:
        return "skills"
    if set(system_init.get("tools", [])) != {*tup.allowed_tools, STRUCTURED_OUTPUT_TOOL}:
        return "tools"
    mcp_servers = system_init.get("mcp_servers", [])
    if not any(
        s.get("name") == "christina" and s.get("status") == "connected" for s in mcp_servers
    ):
        return "mcp_servers"
    if system_init.get("model") != tup.model:
        return "model"
    if system_init.get("apiKeySource") != "none":
        return "apiKeySource"
    if first_turn_tokens is not None and first_turn_tokens > tup.first_turn_context_ceiling:
        return "first_turn_tokens"
    return None


def check_witness(system_init: dict[str, Any], first_turn_tokens: int | None, tup: ArmBTuple) -> str | None:
    """The fail-closed isolation witness (D133 revision). Returns `None` when every axis holds, else
    `"arm_b_env_contaminated"`, or `"arm_b_model_mismatch"` for the model axis (D141: its own class,
    so a reader need not guess which axis failed from one label)."""
    axis = witness_axis(system_init, first_turn_tokens, tup)
    if axis is None:
        return None
    return "arm_b_model_mismatch" if axis == "model" else "arm_b_env_contaminated"


def tool_sequence(lines: list[dict[str, Any]]) -> list[str]:
    """Every `tool_use` name in the order the model issued it, `StructuredOutput` included: D139's
    tool-usage counts, and the only trace of what a session did before an odd final answer."""
    names: list[str] = []
    for line in lines:
        if line.get("type") != "assistant":
            continue
        for block in (line.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                names.append(str(block.get("name")))
    return names


def _init_snapshot(system_init: dict[str, Any]) -> dict[str, Any]:
    """The witnessed `system/init` fields, kept on every row so a failed axis can be read back."""
    return {
        "model": system_init.get("model"),
        "tools": system_init.get("tools"),
        "mcp_servers": system_init.get("mcp_servers"),
        "plugins": [p.get("name") if isinstance(p, dict) else p for p in system_init.get("plugins", [])],
        "skills": system_init.get("skills"),
        "apiKeySource": system_init.get("apiKeySource"),
        "claude_code_version": system_init.get("claude_code_version"),
    }


def _window_stop(lines: list[dict[str, Any]], result_line: dict[str, Any]) -> bool:
    """D141's `window_stop` class: a `rate_limit_event` reporting the five-hour window exhausted, or
    an `is_error` whose `result` text names the rate limit. The exhausted-window shape is unverified
    (`RATE_LIMIT_EVENT_TYPE` residual); the text check is the fallback until it is read."""
    for line in lines:
        if line.get("type") == RATE_LIMIT_EVENT_TYPE and line.get("status") == "exhausted":
            return True
    text = str(result_line.get("result") or "").lower()
    return "rate limit" in text or "five-hour" in text or "5-hour" in text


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
    # Absolute: `claude` runs with cwd=scratch, so a relative --mcp-config would resolve twice.
    scratch = Path(scratch_dir).absolute()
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
            argv, cwd=str(scratch), env=env, capture_output=True, text=True, timeout=tup.wall_s,
            check=False,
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
    if timed_out:
        # D141: the wall bound is arm B's own model outcome (a looping session), not a transport
        # failure - 0 retries.
        output = {"output_absent_reason": "timeout", "arm_b": {"stderr": stderr[-2000:]}}
        status = "failed"
    elif system_init is None or result_line is None:
        # D141: no `system/init` ever arrived - the process never started a session, transport class,
        # 1 retry.
        output = {"output_absent_reason": "no_stream_json", "arm_b": {"stderr": stderr[-2000:]}}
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
            "witness_axis": witness_axis(system_init, first_turn, tup),
            "structured_output_present": isinstance(result_line.get("structured_output"), dict),
            "tool_sequence": tool_sequence(lines),
            "system_init": _init_snapshot(system_init),
            "duration_api_ms": result_line.get("duration_api_ms"),
            "session_id": result_line.get("session_id"),
            "rate_card": RATE_CARD, "usd_notional": notional, "usd_notional_unpriced": unpriced,
            "usd_actual": 0.0, "metered": False,
        }
        if contamination is not None:
            output = {"output_absent_reason": contamination, "arm_b": arm_b_block}
            status = "failed"
        elif result_line.get("is_error"):
            # D141's ordered classing: no assistant turn ever happened -> transport (1 retry); an
            # exhausted five-hour window -> window_stop (transport, retried after reset); the
            # max-turns subtype -> bound:turns (model, 0 retries); anything else -> is_error (model).
            if first_turn is None:
                reason = "transport"
            elif _window_stop(lines, result_line):
                reason = "window_stop"
            elif result_line.get("subtype") == MAX_TURNS_SUBTYPE:
                reason = "bound:turns"
            else:
                reason = "is_error"
            output = {"output_absent_reason": reason, "arm_b": arm_b_block}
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
