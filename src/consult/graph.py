"""`run_consult`: plan -> worker(s) -> judge -> synthesize | GAP, and the ladder rung (design.md §V.2).

Read-only against the spine by construction: every model and tool call goes through `executor`, and
`worker`'s capability set (`src.mediation.executor.CAPABILITIES`) holds no write tool at all.
"""

from __future__ import annotations

import logging
import uuid

from src.consult import nodes
from src.consult.ladder import Readiness, rung
from src.consult.scorer import score_citations
from src.consult.state import Citation, ConsultResult, SubQuestion, WorkerResult
from src.mediation.executor import CallFailed, Denied, Executor
from src.telemetry import scope

logger = logging.getLogger(__name__)


def _sorted_reduce(results: list[WorkerResult]) -> list[WorkerResult]:
    """Slot by sub-question index, sorted, never by completion order (§V.2, the ingest `reduce`
    rule carried over) - deterministic under concurrent fan-out."""
    return sorted(results, key=lambda r: r.idx)


async def run_consult(
    question: str,
    executor: Executor,
    *,
    subquestion_cap: int,
    temperature: float,
    plan_max_output_tokens: int,
    worker_max_output_tokens: int,
    judge_max_output_tokens: int,
    synthesize_max_output_tokens: int,
    readiness: Readiness,
) -> ConsultResult:
    nonce = uuid.uuid4().hex[:12]

    if not readiness.hub_readable:
        return ConsultResult(rung="UNAVAILABLE", question=question)

    sub_questions: list[SubQuestion] = await nodes.plan(
        question, executor, cap=subquestion_cap, nonce=nonce,
        temperature=temperature, max_output_tokens=plan_max_output_tokens,
    )

    worker_results: list[WorkerResult] = []
    for sq in sub_questions:
        worker_results.append(
            await nodes.worker(
                sq, executor, nonce=nonce, temperature=temperature, max_output_tokens=worker_max_output_tokens,
            )
        )
    worker_results = _sorted_reduce(worker_results)

    verdict, gaps = await nodes.judge(
        question, worker_results, executor, nonce=nonce,
        temperature=temperature, max_output_tokens=judge_max_output_tokens,
    )

    budget_remaining = executor.ledger.tripped is None
    result = ConsultResult(
        rung="GAP", question=question, sub_questions=sub_questions, worker_results=worker_results,
        judge_verdict=verdict, judge_gaps=gaps,
    )

    if verdict != "sufficient" or not budget_remaining:
        result.rung = rung(
            Readiness(
                hub_readable=readiness.hub_readable, deep_available=readiness.deep_available,
                cheap_available=readiness.cheap_available, budget_remaining=budget_remaining,
            ),
            judge_sufficient=False,
        )
        return result

    with scope(node="synthesize"):
        synthesized = await nodes.synthesize(
            question, worker_results, executor, nonce=nonce,
            temperature=temperature, max_output_tokens=synthesize_max_output_tokens,
        )

    r = rung(
        Readiness(
            hub_readable=readiness.hub_readable, deep_available=readiness.deep_available,
            cheap_available=readiness.cheap_available, budget_remaining=executor.ledger.tripped is None,
        ),
        judge_sufficient=synthesized is not None,
    )
    if synthesized is None:
        result.rung = r if r != "FULL" else "GAP"
        return result

    answer, assertions, raw_citations = synthesized
    citations = await _finalize_citations(executor, raw_citations)

    result.rung = r
    result.answer = answer
    result.assertions = assertions
    result.citations = citations
    return result


async def _finalize_citations(executor: Executor, raw: list[Citation]) -> list[Citation]:
    """Score each model-emitted citation (D109), reusing the span the scorer already fetched rather
    than reading it again; one `get_paper` per distinct paper for `paper_partial` (D110)."""
    scores = await score_citations(
        executor, [{"span_id": c.span_id, "claim_id": c.claim_id, "quote": c.quote} for c in raw]
    )
    proxy = executor.proxy("score")
    partial_by_paper: dict[int, bool] = {}
    out: list[Citation] = []
    for citation, score in zip(raw, scores, strict=True):
        paper_id = locator = locator_kind = None
        suspect = paper_partial = False
        span = score.span
        if span is not None:
            paper_id = span.get("paper_id")
            locator = span.get("locator")
            locator_kind = span.get("locator_kind")
            suspect = bool(span.get("suspect"))
            if paper_id is not None:
                if paper_id not in partial_by_paper:
                    try:
                        paper = await proxy.call("get_paper", id=paper_id)
                        partial_by_paper[paper_id] = paper.get("paper", {}).get("status") == "partial"
                    except (Denied, CallFailed) as exc:
                        logger.warning("paper lookup failed for paper %s: %s", paper_id, exc)
                        partial_by_paper[paper_id] = False
                paper_partial = partial_by_paper[paper_id]
        out.append(
            Citation(
                span_id=citation.span_id, claim_id=citation.claim_id, quote=citation.quote,
                paper_id=paper_id, locator=locator, locator_kind=locator_kind, suspect=suspect,
                paper_partial=paper_partial, resolves=score.resolves, issued=score.issued,
                quote_locates=score.quote_locates, quote_floor=score.quote_floor,
                valid=score.valid, invalid_reason=score.invalid_reason,
            )
        )
    return out
