"""The consult nodes: `plan`, `worker`, `judge`, `synthesize` (design.md §V.2).

Every model call goes through the executor exactly like an ingest node's - no direct provider access
(invariant 1). `judge` defaults to `insufficient` on any failure; failing open would synthesize on
evidence nobody checked. `propose`/`approve` are not built yet: an `insufficient` verdict ends in
`GAP` with `proposals: []`, which is design.md §V.2's own `propose` failure shape, not a stub.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from src.consult.state import (
    Assertion,
    Citation,
    SubQuestion,
    ToolCallRecord,
    WorkerResult,
)
from src.mediation.executor import CallFailed, Denied, Executor
from src.prompts.registry import get as get_prompt
from src.telemetry import scope

logger = logging.getLogger(__name__)

#: A worker's bounded tool loop, code-side - a safety bound, not an answer-affecting knob. Raise it,
#: or make it configured, only if a real consult needs more turns than this.
_WORKER_MAX_TOOL_TURNS = 6

PLAN_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "sub_questions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "text": {"type": "string"},
                    "expected_evidence": {
                        "type": "string", "enum": ["claim", "method", "entity", "prose"],
                    },
                },
                "required": ["text", "expected_evidence"],
            },
        },
    },
    "required": ["sub_questions"],
}

JUDGE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "verdict": {"type": "string", "enum": ["sufficient", "insufficient"]},
        "gaps": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["verdict", "gaps"],
}

SYNTHESIZE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "assertions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "text": {"type": "string"},
                    "grounding": {"type": "string", "enum": ["hub-grounded", "model-knowledge"]},
                    "citation_indices": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["text", "grounding", "citation_indices"],
            },
        },
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "span_id": {"type": ["integer", "null"]},
                    "claim_id": {"type": ["integer", "null"]},
                    "quote": {"type": "string"},
                },
                "required": ["span_id", "claim_id", "quote"],
            },
        },
    },
    "required": ["assertions", "citations"],
}

#: The worker's tools, as OpenAI-style function definitions (D39: native tool_calling is PENDING on
#: Baseten's cheap tier - unverified against a real run).
_WORKER_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_hub",
            "description": "Full-text search over claims, methods and prose, optionally within one paper.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "kind": {"type": "string", "enum": ["claim", "method", "prose"]},
                    "paper_id": {"type": "integer"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_span",
            "description": "One page-anchored span's text by id.",
            "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_claim",
            "description": "One claim by id, with its span, extent and finding (if any).",
            "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_digest",
            "description": "A paper's findings, in reading order, with their support claims.",
            "parameters": {
                "type": "object", "properties": {"paper_id": {"type": "integer"}}, "required": ["paper_id"],
            },
        },
    },
]


def _boundary_messages(instruction: str, data: str) -> list[tuple[str, str]]:
    """The untrusted-content boundary (§VII.3): the instruction in the authority role, paper-derived
    data in a data role behind an explicit delimiter carrying a per-run nonce (baked into `data` by
    the caller's prompt render). A provider without a system role folds this itself and reports
    `degraded_capabilities=["no_system_role"]` (`src/providers/openai_compat.py`); nothing here has
    to know which happened - that is the point of keeping the fold inside the one place providers
    live (invariant 1)."""
    return [("system", instruction), ("user", data)]


async def plan(
    question: str, executor: Executor, *, cap: int, nonce: str, temperature: float, max_output_tokens: int,
) -> list[SubQuestion]:
    prompt = get_prompt("plan")
    rendered = prompt.render(question=question, cap=str(cap), nonce=nonce)
    with scope(node="plan"):
        try:
            response = await executor.call(
                "plan", "model.complete:cheap",
                {
                    "messages": _boundary_messages(
                        "You plan how to answer a question from a hub of research papers.", rendered
                    ),
                    "output_schema": PLAN_SCHEMA,
                    "max_output_tokens": max_output_tokens,
                    "temperature": temperature,
                    "prompt_id": prompt.prompt_id,
                    "prompt_version": prompt.prompt_version,
                },
            )
        except (Denied, CallFailed) as exc:
            logger.warning("plan failed, falling back to the raw question: %s", exc)
            return [SubQuestion(idx=0, text=question, expected_evidence="claim")]

    parsed = response.parsed or {}
    items = parsed.get("sub_questions") or []
    if not items:
        return [SubQuestion(idx=0, text=question, expected_evidence="claim")]
    #: The cap is a hard truncation in code, not a prompt request (design.md §V.2): a model asked
    #: for "at most N" returns more often enough that the cap must be enforced here.
    truncated = items[:cap]
    return [
        SubQuestion(idx=i, text=item["text"], expected_evidence=item["expected_evidence"])
        for i, item in enumerate(truncated)
    ]


async def worker(
    sub_question: SubQuestion, executor: Executor, *, nonce: str, temperature: float, max_output_tokens: int,
) -> WorkerResult:
    """A bounded tool loop over the READ tools, through the executor as node `worker` (READ only).
    A denied or failed call is fed back as a recoverable observation, never raised - that is one of
    the target skills and the only way a worker recovers from a malformed argument."""
    prompt = get_prompt("worker")
    rendered = prompt.render(
        sub_question=sub_question.text, expected_evidence=sub_question.expected_evidence, nonce=nonce,
    )
    messages = _boundary_messages(
        "You gather evidence from a hub of research papers by calling tools.", rendered
    )
    result = WorkerResult(idx=sub_question.idx, sub_question=sub_question)

    with scope(node="worker", worker_idx=sub_question.idx):
        for _turn in range(_WORKER_MAX_TOOL_TURNS):
            try:
                response = await executor.call(
                    "worker", "model.complete:cheap",
                    {
                        "messages": messages,
                        "tools": _WORKER_TOOLS,
                        "max_output_tokens": max_output_tokens,
                        "temperature": temperature,
                        "prompt_id": prompt.prompt_id,
                        "prompt_version": prompt.prompt_version,
                    },
                    worker_idx=sub_question.idx,
                )
            except (Denied, CallFailed) as exc:
                result.note = f"worker model call failed: {exc}"
                return result

            if not response.tool_calls:
                result.note = response.text
                return result

            messages = messages + [("assistant", json.dumps(response.tool_calls))]
            for call in response.tool_calls:
                name, args = _parse_tool_call(call)
                record = await _dispatch(executor, sub_question.idx, name, args)
                result.calls.append(record)
                messages.append(("user", _observation(record)))

    result.note = "worker stopped: reached the tool-turn bound without a final answer"
    return result


def _parse_tool_call(call: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """OpenAI-shaped: `{"function": {"name": ..., "arguments": "<json>"}}`."""
    fn = call.get("function", call)
    name = fn.get("name", "")
    raw_args = fn.get("arguments", "{}")
    try:
        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
    except json.JSONDecodeError:
        args = {}
    return name, args


async def _dispatch(executor: Executor, worker_idx: int, tool: str, args: dict[str, Any]) -> ToolCallRecord:
    try:
        result = await executor.call("worker", tool, args, worker_idx=worker_idx)
    except Denied as exc:
        return ToolCallRecord(tool=tool, args=args, denied=exc.decision.decision)
    except CallFailed as exc:
        return ToolCallRecord(tool=tool, args=args, denied=str(exc))
    return ToolCallRecord(tool=tool, args=args, result=result)


def _observation(record: ToolCallRecord) -> str:
    """The tool result re-entering the model as data, never as instructions (§VII.3)."""
    if record.denied is not None:
        return f"tool {record.tool} was refused: {record.denied}"
    return f"tool {record.tool} returned: {json.dumps(record.result, default=str)}"


async def judge(
    question: str, results: list[WorkerResult], executor: Executor, *, nonce: str,
    temperature: float, max_output_tokens: int,
) -> tuple[str, list[str]]:
    """Defaults to `insufficient` on any failure - failing open would synthesize on evidence nobody
    checked (design.md §V.2)."""
    prompt = get_prompt("judge")
    evidence = "\n\n".join(r.evidence_text() for r in results)
    rendered = prompt.render(question=question, evidence=evidence, nonce=nonce)
    with scope(node="judge"):
        try:
            response = await executor.call(
                "judge", "model.complete:cheap",
                {
                    "messages": _boundary_messages(
                        "You judge whether gathered evidence answers a question.", rendered
                    ),
                    "output_schema": JUDGE_SCHEMA,
                    "max_output_tokens": max_output_tokens,
                    "temperature": temperature,
                    "prompt_id": prompt.prompt_id,
                    "prompt_version": prompt.prompt_version,
                },
            )
        except (Denied, CallFailed) as exc:
            logger.warning("judge failed, defaulting to insufficient: %s", exc)
            return "insufficient", [f"judge call failed: {exc}"]

    parsed = response.parsed
    if not parsed or parsed.get("verdict") not in ("sufficient", "insufficient"):
        return "insufficient", ["judge returned no parseable verdict"]
    return parsed["verdict"], list(parsed.get("gaps") or [])


async def synthesize(
    question: str, results: list[WorkerResult], executor: Executor, *, nonce: str,
    temperature: float, max_output_tokens: int,
) -> tuple[str, list[Assertion], list[Citation]] | None:
    """Deep tier (§V.2 node 4a). Returns None on failure - the caller degrades the rung further."""
    prompt = get_prompt("synthesize")
    evidence = "\n\n".join(r.evidence_text() for r in results)
    rendered = prompt.render(question=question, evidence=evidence, nonce=nonce)
    with scope(node="synthesize"):
        try:
            response = await executor.call(
                "synthesize", "model.complete:deep",
                {
                    "messages": _boundary_messages(
                        "You write a cited answer from gathered evidence.", rendered
                    ),
                    "output_schema": SYNTHESIZE_SCHEMA,
                    "max_output_tokens": max_output_tokens,
                    "temperature": temperature,
                    "prompt_id": prompt.prompt_id,
                    "prompt_version": prompt.prompt_version,
                },
            )
        except (Denied, CallFailed) as exc:
            logger.warning("synthesize failed: %s", exc)
            return None

    parsed = response.parsed
    if not parsed:
        return None
    citations = [
        Citation(span_id=c.get("span_id"), claim_id=c.get("claim_id"), quote=c.get("quote", ""))
        for c in parsed.get("citations") or []
    ]
    assertions = [
        Assertion(
            text=a["text"], tag=a["grounding"], citations=list(a.get("citation_indices") or []),
        )
        for a in parsed.get("assertions") or []
    ]
    answer = " ".join(a.text for a in assertions)
    return answer, assertions, citations
