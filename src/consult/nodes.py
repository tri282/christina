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
from src.prompts.registry import TOOL_RESULT_FENCE
from src.prompts.registry import get as get_prompt
from src.telemetry import scope

logger = logging.getLogger(__name__)

_EVIDENCE_KINDS = ("claim", "method", "entity", "prose")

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
                        "type": "string", "enum": list(_EVIDENCE_KINDS),
                    },
                },
                "required": ["text", "expected_evidence"],
            },
        },
    },
    "required": ["sub_questions"],
}

#: The plan-driven arm's tool set (P8-D2): exactly `search_hub`'s `kind` enum, so a query's
#: `expected_evidence` is passed through only when it names a real filter value.
KINDS = frozenset({"claim", "method", "prose"})

PLAN_QUERIES_SCHEMA = {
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
                        "type": "string", "enum": list(_EVIDENCE_KINDS),
                    },
                    "queries": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "expected_evidence", "queries"],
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


async def plan(
    question: str, executor: Executor, *, cap: int, temperature: float, max_output_tokens: int,
) -> list[SubQuestion]:
    prompt = get_prompt("plan")
    with scope(node="plan"):
        try:
            response = await executor.call(
                "plan", "model.complete:cheap",
                {
                    "messages": prompt.messages({"cap": cap}, {"question": question}),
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
    # `expected_evidence` reaches worker's instruction half (G15), so only a schema value may.
    items = [
        item for item in parsed.get("sub_questions") or []
        if item.get("expected_evidence") in _EVIDENCE_KINDS
    ]
    if not items:
        return [SubQuestion(idx=0, text=question, expected_evidence="claim")]
    #: The cap is a hard truncation in code, not a prompt request (design.md §V.2): a model asked
    #: for "at most N" returns more often enough that the cap must be enforced here.
    truncated = items[:cap]
    return [
        SubQuestion(idx=i, text=item["text"], expected_evidence=item["expected_evidence"])
        for i, item in enumerate(truncated)
    ]


async def plan_queries(
    question: str, executor: Executor, *, cap: int, query_cap: int, temperature: float,
    max_output_tokens: int,
) -> list[SubQuestion]:
    """The plan-driven arm's planner (P8-D2, D129): emits search queries from the question alone -
    it never sees any hub text, so it holds no tool and no hub-reading capability at all
    (`D171`). `query_cap` is rendered into the instruction half only to shape the model's output; the
    hard truncation still happens in code, here and in `retrieve` (design.md §V.2's rule for `plan`,
    carried over)."""
    prompt = get_prompt("plan_queries")
    with scope(node="plan"):
        try:
            response = await executor.call(
                "plan", "model.complete:cheap",
                {
                    "messages": prompt.messages({"cap": cap, "query_cap": query_cap}, {"question": question}),
                    "output_schema": PLAN_QUERIES_SCHEMA,
                    "max_output_tokens": max_output_tokens,
                    "temperature": temperature,
                    "prompt_id": prompt.prompt_id,
                    "prompt_version": prompt.prompt_version,
                },
            )
        except (Denied, CallFailed) as exc:
            if isinstance(exc, CallFailed) and exc.fatal:
                raise
            logger.warning("plan_queries failed, falling back to the raw question: %s", exc)
            return [SubQuestion(idx=0, text=question, expected_evidence="claim", queries=[question])]

    parsed = response.parsed or {}
    items = [
        item for item in parsed.get("sub_questions") or []
        if item.get("expected_evidence") in _EVIDENCE_KINDS
        and [q for q in item.get("queries") or [] if isinstance(q, str) and q]
    ]
    if not items:
        return [SubQuestion(idx=0, text=question, expected_evidence="claim", queries=[question])]
    truncated = items[:cap]
    return [
        SubQuestion(
            idx=i, text=item["text"], expected_evidence=item["expected_evidence"],
            queries=[q for q in item["queries"] if isinstance(q, str) and q],
        )
        for i, item in enumerate(truncated)
    ]


async def retrieve(
    sub_questions: list[SubQuestion], executor: Executor, *, query_cap: int,
) -> list[WorkerResult]:
    """The plan-driven arm's model-free retrieval node (P8-D2, `D171`): issues each sub-question's
    deduped, capped queries through `search_hub` and nothing else - no model call, ever, and no
    `get_claim`/`get_digest` follow-up, no loop memo (the executor's `retrieve` capability holds only
    `search_hub`, and `retrieve` never joins `nodes_with_memo`)."""
    results: list[WorkerResult] = []
    for sq in sub_questions:
        seen: set[str] = set()
        calls: list[ToolCallRecord] = []
        for q in sq.queries[:query_cap]:
            if q in seen:
                continue  # exact duplicates skipped before the call
            seen.add(q)
            args: dict[str, Any] = {"query": q}
            if sq.expected_evidence in KINDS:
                args["kind"] = sq.expected_evidence
            calls.append(await _dispatch(executor, sq.idx, "search_hub", args, node="retrieve"))
        results.append(WorkerResult(idx=sq.idx, sub_question=sq, calls=calls, note=""))
    return results


async def worker(
    sub_question: SubQuestion, executor: Executor, *, temperature: float, max_output_tokens: int,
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
        {"expected_evidence": sub_question.expected_evidence}, {"sub_question": sub_question.text},
    )
    messages: list[tuple[str, str] | dict[str, Any]] = list(rendered.messages)
    nonce = rendered.nonce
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
                observation = _observation(record)
                # D120 (k2): the re-mint rule (nonce must not occur in any data value) extends to a
                # tool result; a collision is a defect worth stopping on, not hiding, so the worker
                # ends rather than re-minting and rewriting every fence already sent.
                if nonce and nonce in observation:
                    result.note = "nonce_collision"
                    return result
                messages.append(
                    {
                        "role": "tool", "tool_call_id": call["id"],
                        "content": TOOL_RESULT_FENCE.format(nonce=nonce, tool_result=observation),
                    }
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


async def _dispatch(
    executor: Executor, worker_idx: int, tool: str, args: dict[str, Any], *, node: str = "worker",
) -> ToolCallRecord:
    try:
        result = await executor.call(node, tool, args, worker_idx=worker_idx)
    except Denied as exc:
        if exc.decision.decision == "deny:loop":
            raise  # D112: a loop denial ends the worker, it is not a recoverable observation
        return ToolCallRecord(tool=tool, args=args, denied=exc.decision.decision)
    except CallFailed as exc:
        if exc.fatal:
            raise
        return ToolCallRecord(tool=tool, args=args, denied=str(exc))  # e.g. embed_unavailable (D155)
    return ToolCallRecord(tool=tool, args=args, result=result)


def _observation(record: ToolCallRecord) -> str:
    """The tool result re-entering the model as data, never as instructions (§VII.3). Both branches
    are fenced by the caller with the worker's nonce (D120); `record.tool` is the model's own choice
    of name, so it is `repr`-quoted rather than interpolated bare."""
    if record.denied is not None:
        return f"tool {record.tool!r} was refused: {record.denied}"
    return f"tool {record.tool!r} returned: {json.dumps(record.result, default=str)}"


async def judge(
    question: str, results: list[WorkerResult], executor: Executor, *,
    temperature: float, max_output_tokens: int,
) -> tuple[str, list[str]]:
    """Three outcomes (D114): `sufficient` | `insufficient` | `failed`. A failed call or an
    unparseable response is `failed`, never folded into `insufficient` (F11) - failing open into
    `sufficient` would synthesize on evidence nobody checked, and folding a failure into
    `insufficient` would route a parse failure to `propose` beside a verdict the model actually
    produced (design.md §V.2)."""
    prompt = get_prompt("judge")
    evidence = "\n\n".join(r.evidence_text() for r in results)
    with scope(node="judge"):
        try:
            response = await executor.call(
                "judge", "model.complete:cheap",
                {
                    "messages": prompt.messages({}, {"question": question, "evidence": evidence}),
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
    question: str, results: list[WorkerResult], executor: Executor, *,
    temperature: float, max_output_tokens: int, tier: str = "deep",
) -> tuple[str, list[Assertion], list[Citation]] | None:
    """One tier's attempt (§V.2 node 4a). Returns None on a non-fatal failure - the graph retries on
    the cheap tier, then degrades the rung further (D113); a fatal `CallFailed` is re-raised, never
    degraded, so the consult can abort instead of reporting `GAP` for a dead key."""
    prompt = get_prompt("synthesize")
    evidence = "\n\n".join(r.evidence_text() for r in results)
    with scope(node="synthesize"):
        try:
            response = await executor.call(
                "synthesize", f"model.complete:{tier}",
                {
                    "messages": prompt.messages({}, {"question": question, "evidence": evidence}),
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
    question: str, gaps: list[str], executor: Executor, *, temperature: float,
    max_output_tokens: int, cap: int,
) -> list[dict[str, Any]]:
    """§V.2 node 4b: `{title, why, arxiv_id | null}` per suggestion, at most `cap` (a hard
    truncation, like `plan`'s). An `arxiv_id` that is not an arXiv id becomes null, so nothing but an
    arXiv id can ever be offered for approval; any failure is `[]`, i.e. `GAP` with no proposals."""
    prompt = get_prompt("propose")
    with scope(node="propose"):
        try:
            response = await executor.call(
                "propose", "model.complete:deep",
                {
                    "messages": prompt.messages(
                        {"cap": cap}, {"question": question, "gaps": "\n".join(f"- {g}" for g in gaps)},
                    ),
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
