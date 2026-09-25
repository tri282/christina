"""The consult nodes: `plan`, `worker`, `judge`, `synthesize`, `propose` (design.md §V.2).

Every model call goes through the executor exactly like an ingest node's - no direct provider access
(invariant 1). `judge` fails closed; `propose` never fetches and never interrupts (D6).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import BaseModel, ValidationError

from src.consult.state import (
    Assertion,
    Citation,
    SubQuestion,
    ToolCallRecord,
    WorkerResult,
)
from src.mediation.executor import CallFailed, Denied, Executor
from src.mediation.wiring import is_arxiv_target, parse_target
from src.prompts.registry import get as get_prompt
from src.telemetry import scope

logger = logging.getLogger(__name__)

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

PROPOSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "proposals": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "title": {"type": "string"},
                    "why": {"type": "string"},
                    "arxiv_id": {"type": ["string", "null"]},
                },
                "required": ["title", "why", "arxiv_id"],
            },
        },
    },
    "required": ["proposals"],
}


class Proposal(BaseModel):
    """One `propose` item as the model returned it; `title`/`why` are untrusted prose (D115)."""

    title: str
    why: str
    arxiv_id: str | None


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
            if isinstance(exc, CallFailed) and exc.fatal:
                raise  # D113 abort rule: a 401/403/quota failure ends the whole consult, not this node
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
    max_turns: int,
) -> WorkerResult:
    """A bounded tool loop over the READ tools, through the executor as node `worker` (READ only).
    A denied or failed call is fed back as a recoverable observation, never raised - that is one of
    the target skills and the only way a worker recovers from a malformed argument.

    Tool calls round-trip in the OpenAI chat shape (D112 worker protocol): the assistant turn
    carries structured `tool_calls`, and each result comes back as its own `role: tool` message
    addressed by `tool_call_id` - not a call echoed as a JSON string with results folded into user
    turns, which is the shape `P3-F3` measured never terminating in a final note.
    """
    prompt = get_prompt("worker")
    rendered = prompt.render(
        sub_question=sub_question.text, expected_evidence=sub_question.expected_evidence, nonce=nonce,
    )
    messages: list[tuple[str, str] | dict[str, Any]] = list(
        _boundary_messages("You gather evidence from a hub of research papers by calling tools.", rendered)
    )
    result = WorkerResult(idx=sub_question.idx, sub_question=sub_question)

    with scope(node="worker", worker_idx=sub_question.idx):
        for _turn in range(max_turns):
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
                if isinstance(exc, CallFailed) and exc.fatal:
                    raise
                if isinstance(exc, Denied) and exc.decision.decision == "deny:loop":
                    result.note = "loop_detected"  # D112: the memo hit its threshold; worker ends
                    return result
                result.note = f"worker model call failed: {exc}"
                return result

            if not response.tool_calls:
                result.note = response.text
                return result

            tool_calls = _numbered_tool_calls(response.tool_calls)
            messages = messages + [
                {"role": "assistant", "content": response.text or None, "tool_calls": tool_calls}
            ]
            for call in tool_calls:
                name, args = _parse_tool_call(call)
                try:
                    record = await _dispatch(executor, sub_question.idx, name, args)
                except Denied:
                    result.note = "loop_detected"  # only a deny:loop reaches here (see _dispatch)
                    return result
                result.calls.append(record)
                messages.append(
                    {"role": "tool", "tool_call_id": call["id"], "content": _observation(record)}
                )

    result.note = "worker stopped: reached the tool-turn bound without a final answer"
    return result


def _numbered_tool_calls(tool_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every call needs an `id` to address its `role: tool` result by (D112); a provider that omits
    one (untested surface, D39) gets one assigned here rather than dropping the turn."""
    return [
        call if call.get("id") else {**call, "id": f"tc{i}"}
        for i, call in enumerate(tool_calls)
    ]


def _parse_tool_call(call: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """OpenAI-shaped: `{"id": ..., "function": {"name": ..., "arguments": "<json>"}}`."""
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
        if exc.decision.decision == "deny:loop":
            raise  # D112: a loop denial ends the worker, it is not a recoverable observation
        return ToolCallRecord(tool=tool, args=args, denied=exc.decision.decision)
    except CallFailed as exc:
        if exc.fatal:
            raise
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
    """Three outcomes (D114): `sufficient` | `insufficient` | `failed`. A failed call or an
    unparseable response is `failed`, never folded into `insufficient` (F11) - failing open into
    `sufficient` would synthesize on evidence nobody checked, and folding a failure into
    `insufficient` would route a parse failure to `propose` beside a verdict the model actually
    produced (design.md §V.2)."""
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
            if isinstance(exc, CallFailed) and exc.fatal:
                raise
            logger.warning("judge failed: %s", exc)
            return "failed", [f"judge call failed: {exc}"]

    parsed = response.parsed
    if not parsed or parsed.get("verdict") not in ("sufficient", "insufficient"):
        return "failed", ["judge returned no parseable verdict"]
    return parsed["verdict"], list(parsed.get("gaps") or [])


async def synthesize(
    question: str, results: list[WorkerResult], executor: Executor, *, nonce: str,
    temperature: float, max_output_tokens: int, tier: str = "deep",
) -> tuple[str, list[Assertion], list[Citation]] | None:
    """One tier's attempt (§V.2 node 4a). Returns None on a non-fatal failure - the graph retries on
    the cheap tier, then degrades the rung further (D113); a fatal `CallFailed` is re-raised, never
    degraded, so the consult can abort instead of reporting `GAP` for a dead key."""
    prompt = get_prompt("synthesize")
    evidence = "\n\n".join(r.evidence_text() for r in results)
    rendered = prompt.render(question=question, evidence=evidence, nonce=nonce)
    with scope(node="synthesize"):
        try:
            response = await executor.call(
                "synthesize", f"model.complete:{tier}",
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
            if isinstance(exc, CallFailed) and exc.fatal:
                raise
            logger.warning("synthesize (%s) failed: %s", tier, exc)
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


async def propose(
    question: str, gaps: list[str], executor: Executor, *, nonce: str, temperature: float,
    max_output_tokens: int, cap: int,
) -> list[dict[str, Any]]:
    """§V.2 node 4b: `{title, why, arxiv_id | null}` per suggestion, at most `cap` (a hard
    truncation, like `plan`'s). An `arxiv_id` that is not an arXiv id becomes null, so nothing but an
    arXiv id can ever be offered for approval; any failure is `[]`, i.e. `GAP` with no proposals."""
    prompt = get_prompt("propose")
    rendered = prompt.render(
        question=question, gaps="\n".join(f"- {g}" for g in gaps), cap=str(cap), nonce=nonce,
    )
    with scope(node="propose"):
        try:
            response = await executor.call(
                "propose", "model.complete:deep",
                {
                    "messages": _boundary_messages("You suggest papers that would fill a hub's gaps.", rendered),
                    "output_schema": PROPOSE_SCHEMA,
                    "max_output_tokens": max_output_tokens,
                    "temperature": temperature,
                    "prompt_id": prompt.prompt_id,
                    "prompt_version": prompt.prompt_version,
                },
            )
        except (Denied, CallFailed) as exc:
            if isinstance(exc, CallFailed) and exc.fatal:
                raise
            logger.warning("propose failed: %s", exc)
            return []

    out: list[dict[str, Any]] = []
    for item in ((response.parsed or {}).get("proposals") or [])[:cap]:
        try:
            proposal = Proposal.model_validate(item)
        except ValidationError as exc:
            logger.warning("dropping a malformed proposal: %s", exc)
            continue
        raw = proposal.arxiv_id
        arxiv_id = parse_target(raw) if raw is not None and is_arxiv_target(raw) else None
        if arxiv_id is not None and any(p["arxiv_id"] == arxiv_id for p in out):
            continue  # one target, one approval, one spawn
        out.append({"title": proposal.title, "why": proposal.why, "arxiv_id": arxiv_id})
    return out
