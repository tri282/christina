"""The consult nodes: `plan`, `worker`, `judge`, `synthesize`, `propose`, `discover`, `pick` (design.md
§V.2, D197).

Every model call goes through the executor exactly like an ingest node's - no direct provider access
(invariant 1). `judge` fails closed; `propose` never fetches and never interrupts (D6).
"""

from __future__ import annotations

import json
import logging
import unicodedata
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

#: `propose` v3 (D197): search queries, never ids or titles to fetch.
PROPOSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "lookups": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"query": {"type": "string"}, "why": {"type": "string"}},
                "required": ["query", "why"],
            },
        },
    },
    "required": ["lookups"],
}

#: The eval-only memory arm's shape (`propose_memory` v1, W4's baseline).
PROPOSE_MEMORY_SCHEMA = {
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

PICK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "choices": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"index": {"type": "integer"}, "why": {"type": "string"}},
                "required": ["index", "why"],
            },
        },
    },
    "required": ["choices"],
}

#: D198: 3 lookups x 10 results, deduped; the checkpointed pool `pick` and the approve loop read.
MAX_CANDIDATES = 30
#: D197 field caps on what `pick` sees.
TITLE_CAP, AUTHOR_CAP, ABSTRACT_CAP = 300, 80, 600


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
    """§V.2 node 4b, v3 (D197): `{query, why}` per lookup, at most `cap` (`consult_max_lookups`, a
    hard truncation in code). Queries are data for `discover`; nothing here names a paper to fetch.
    Any failure is `[]`."""
    prompt = get_prompt("propose")
    parsed = await _deep_json(
        executor, "propose", prompt, {"cap": cap},
        {"question": question, "gaps": "\n".join(f"- {g}" for g in gaps)},
        PROPOSE_SCHEMA, temperature=temperature, max_output_tokens=max_output_tokens,
    )
    out: list[dict[str, Any]] = []
    for item in (parsed.get("lookups") or [])[:cap]:
        if isinstance(item, dict) and isinstance(item.get("query"), str) and isinstance(item.get("why"), str):
            out.append({"query": _ascii_query(item["query"]), "why": item["why"]})
    return out


#: Typographic punctuation models emit that NFKD leaves non-ASCII.
_PUNCT_TO_ASCII = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-",
})


def _ascii_query(text: str) -> str:
    """Folds a query into the printable-ASCII form `paper.lookup` accepts: accents stripped, typographic
    punctuation mapped, anything left dropped, whitespace folded, cut to 120."""
    folded = unicodedata.normalize("NFKD", _clip(text, 10_000).translate(_PUNCT_TO_ASCII))
    return " ".join("".join(ch for ch in folded if " " <= ch <= "~").split())[:120].strip()


async def propose_memory(
    question: str, gaps: list[str], executor: Executor, *, temperature: float,
    max_output_tokens: int, cap: int,
) -> list[dict[str, Any]]:
    """The eval-only memory arm (`propose_mode="memory"`, P9a-C11): v2's `{title, why, arxiv_id |
    null}` from the model's own recall. An id here is never issued, so it is never fetchable (D199)."""
    prompt = get_prompt("propose_memory")
    parsed = await _deep_json(
        executor, "propose", prompt, {"cap": cap},
        {"question": question, "gaps": "\n".join(f"- {g}" for g in gaps)},
        PROPOSE_MEMORY_SCHEMA, temperature=temperature, max_output_tokens=max_output_tokens,
    )
    out: list[dict[str, Any]] = []
    for item in (parsed.get("proposals") or [])[:cap]:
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


async def _deep_json(
    executor: Executor, node: str, prompt: Any, params: dict[str, object], data: dict[str, object],
    schema: dict[str, Any], *, temperature: float, max_output_tokens: int,
) -> dict[str, Any]:
    with scope(node=node):
        try:
            response = await executor.call(
                node, "model.complete:deep",
                {
                    "messages": prompt.messages(params, data),
                    "output_schema": schema,
                    "max_output_tokens": max_output_tokens,
                    "temperature": temperature,
                    "prompt_id": prompt.prompt_id,
                    "prompt_version": prompt.prompt_version,
                },
            )
        except (Denied, CallFailed) as exc:
            if isinstance(exc, CallFailed) and exc.fatal:
                raise
            logger.warning("%s failed: %s", node, exc)
            return {}
    return response.parsed or {}


#: D199: a lookup that failed after failover with one of these classes leaves the operator a recourse.
TRANSPORT_CLASSES = ("transport", "quota")


async def discover(
    lookups: list[dict[str, Any]], executor: Executor, *, hub_ids: frozenset[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """D194, D195: one `paper.lookup` per query through `decide()`, no model call. Candidates are
    deduped by base id (first rank wins), the hub's own papers dropped, capped at `MAX_CANDIDATES`.
    Returns `(candidates, lookups with outcome, counts)`; `failed_by` is `transport` (D199's
    recourse), `deny`, `other`, or None. With no lookup bound (`paper_lookup=off`, a dry run) no
    call is made and every lookup stays an unresolved suggestion (D198)."""
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    counts = {"duplicates": 0, "in_hub_dropped": 0, "unrecoverable_dropped": 0, "over_cap_dropped": 0}
    outcomes: list[dict[str, Any]] = []
    for lookup in lookups:
        outcome: dict[str, Any] = dict(lookup) | {
            "engine": None, "failover": False, "found": 0, "error": None, "failed_by": None,
        }
        outcomes.append(outcome)
        if executor.lookup is None:
            outcome["error"] = "not_run: no lookup bound"
            continue
        with scope(node="discover"):
            try:
                result = await executor.call("discover", "paper.lookup", {"query": lookup["query"]})
            except Denied as exc:
                outcome |= {"error": exc.decision.decision, "failed_by": "deny"}
                continue
            except CallFailed as exc:
                message = str(exc)
                outcome |= {
                    "error": message,
                    "failed_by": "transport" if message.startswith(TRANSPORT_CLASSES) else "other",
                }
                continue
        outcome |= {"engine": result["engine"], "failover": result["failover"], "found": len(result["candidates"])}
        counts["unrecoverable_dropped"] += result["dropped"]
        for record in result["candidates"]:
            arxiv_id = record["arxiv_id"]
            if arxiv_id in seen:
                counts["duplicates"] += 1
                continue
            seen.add(arxiv_id)
            if arxiv_id in hub_ids:
                counts["in_hub_dropped"] += 1
                continue
            if len(candidates) >= MAX_CANDIDATES:
                counts["over_cap_dropped"] += 1
                continue
            candidates.append(dict(record) | {"query": lookup["query"], "engine": result["engine"]})
    return candidates, outcomes, counts


def _clip(text: str, cap: int) -> str:
    """Control and format characters dropped, whitespace folded, cut to `cap` (D197)."""
    kept = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in text)
    return " ".join(kept.split())[:cap]


def _candidate_text(index: int, c: dict[str, Any]) -> str:
    authors = "; ".join(_clip(a, AUTHOR_CAP) for a in c.get("authors") or [])
    return (
        f"[{index}] {_clip(c.get('title') or '', TITLE_CAP)}\n"
        f"    authors: {authors}\n    published: {_clip(c.get('published') or '', 32)}\n"
        f"    abstract: {_clip(c.get('abstract') or '', ABSTRACT_CAP)}"
    )


async def pick(
    question: str, gaps: list[str], candidates: list[dict[str, Any]], executor: Executor, *,
    temperature: float, max_output_tokens: int, cap: int,
) -> tuple[list[dict[str, Any]], int]:
    """D197: index-only shortlist over the fenced candidates, deep tier, no tools. Out-of-range or
    repeated indexes are dropped and counted; every proposal field but `why` comes from the
    candidate record. No candidates, no call. `render()` mints a nonce no candidate contains
    (D120), so no candidate is ever dropped for a collision."""
    if not candidates:
        return [], 0
    prompt = get_prompt("pick")
    parsed = await _deep_json(
        executor, "pick", prompt, {"cap": cap},
        {
            "question": question, "gaps": "\n".join(f"- {g}" for g in gaps),
            "candidates": "\n\n".join(_candidate_text(i, c) for i, c in enumerate(candidates)),
        },
        PICK_SCHEMA, temperature=temperature, max_output_tokens=max_output_tokens,
    )
    proposals: list[dict[str, Any]] = []
    chosen: set[int] = set()
    dropped = 0
    for item in parsed.get("choices") or []:
        index = item.get("index") if isinstance(item, dict) else None
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(candidates) or index in chosen:
            dropped += 1
            continue
        if len(proposals) >= cap:
            break
        chosen.add(index)
        c = candidates[index]
        proposals.append({
            "arxiv_id": c["arxiv_id"], "title": c["title"], "arxiv_title": c["title"],
            "authors": list(c.get("authors") or []), "published": c.get("published"),
            "why": str(item.get("why") or ""), "query": c["query"],
        })
    return proposals, dropped
