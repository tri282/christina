"""`run_consult`: a compiled, checkpointed LangGraph `StateGraph` - plan -> Send fan-out to workers
-> reduce -> judge -> synthesize | propose -> discover -> pick | finalize -> finalize -> END, or ->
approve (interrupt) -> spawn -> END (design.md §V.2, D112, D116, D197, D199). `thread_id` is the
consult's run id (D119).

Read-only against the spine by construction: every model and tool call goes through `executor`, and
`worker`'s capability set (`src.mediation.executor.CAPABILITIES`) holds no write tool at all.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from typing import Annotated, Any, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

from src.consult import nodes
from src.consult.ladder import Readiness, rung
from src.consult.scorer import score_citations
from src.consult.state import (
    Assertion,
    Citation,
    ConsultResult,
    SubQuestion,
    ToolCallRecord,
    WorkerResult,
)
from src.mediation.executor import CallFailed, Denied, Executor
from src.telemetry import scope

logger = logging.getLogger(__name__)


class ConsultAborted(RuntimeError):
    """D113's abort rule: a fatal provider failure (401/403, quota) anywhere, or a consult that
    reaches `judge` with zero successful `model.complete` calls. `run_consult` raises it in place of
    a degraded rung; `src.mcp.consult.ask_hub` catches it, closes the run `failed`, and reports
    `error=str(self)` (already `model_unavailable: ...`) on the caller's own row."""


def _merge_worker_results(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reduce parallel `Send(worker, ...)` branches by sub-question index, sorted - never by
    completion order (§V.2's `reduce` rule, the ingest fan-out's `merge_section_results` carried
    over)."""
    merged = {d["idx"]: d for d in left}
    merged.update({d["idx"]: d for d in right})
    return [merged[i] for i in sorted(merged)]


class ConsultState(TypedDict, total=False):
    """Plain dicts and lists only (D112): `SubQuestion`/`WorkerResult`/`Citation`/`Assertion` cross
    the graph boundary as `dataclasses.asdict()`, and are rebuilt for any node that needs their
    methods (`WorkerResult.evidence_text()`), so a future checkpointer serialises this with no
    custom serde."""

    question: str
    sub_questions: list[dict[str, Any]]
    worker_results: Annotated[list[dict[str, Any]], _merge_worker_results]
    judge_verdict: str
    judge_gaps: list[str]
    answer: str
    assertions: list[dict[str, Any]]
    raw_citations: list[dict[str, Any]]
    rung: str
    citations: list[dict[str, Any]]
    proposals: list[dict[str, Any]]
    spawned_ingest_run_ids: list[str]
    #: D197: `propose`'s queries with each one's outcome, and the code-written lookup results
    #: (`discover`); `candidates` is what a resume seeds the `arxiv` issued set from (D195 (ii)).
    lookups: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    lookup_counts: dict[str, int]


def _worker_result_to_dict(wr: WorkerResult) -> dict[str, Any]:
    return {
        "idx": wr.idx,
        "sub_question": dataclasses.asdict(wr.sub_question),
        "calls": [dataclasses.asdict(c) for c in wr.calls],
        "note": wr.note,
    }


def _worker_result_from_dict(d: dict[str, Any]) -> WorkerResult:
    return WorkerResult(
        idx=d["idx"], sub_question=SubQuestion(**d["sub_question"]),
        calls=[ToolCallRecord(**c) for c in d["calls"]], note=d["note"],
    )


def _extractive_citations(worker_results: list[WorkerResult]) -> list[Citation]:
    """The rung-3/budget-trip fallback (D113, F12): citations built mechanically from a worker's own
    tool results, no model call and no scorer - `(span_id, claim_id, quote)` straight off a claim
    hit or a directly-fetched claim. Reported apart from the citation-validity headline
    (`src/mcp/consult.py`), never mixed with a model-emitted citation."""
    out: list[Citation] = []
    seen: set[tuple[Any, Any]] = set()

    def _emit(span_id: Any, claim_id: Any, quote: str) -> None:
        key = (span_id, claim_id)
        if key in seen:
            return
        seen.add(key)
        out.append(Citation(span_id=span_id, claim_id=claim_id, quote=quote))

    for wr in worker_results:
        for call in wr.calls:
            if call.denied is not None or not isinstance(call.result, dict):
                continue
            if call.tool == "search_hub":
                for hit in call.result.get("hits", []):
                    if hit.get("kind") == "claim":
                        ref_id = hit.get("ref_id")
                        _emit(hit.get("span_id"), int(ref_id) if ref_id is not None else None, hit.get("text", ""))
            elif call.tool == "get_claim":
                claim = call.result
                _emit(claim.get("span_id"), claim.get("id"), claim.get("text", ""))
    return out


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


def build_graph(
    executor: Executor,
    *,
    subquestion_cap: int,
    temperature: float,
    plan_max_output_tokens: int,
    worker_max_output_tokens: int,
    judge_max_output_tokens: int,
    synthesize_max_output_tokens: int,
    worker_max_turns: int,
    fanout_limit: int,
    propose_max_output_tokens: int,
    max_proposals: int,
    max_lookups: int,
    hub_arxiv_ids: frozenset[str],
    checkpointer: BaseCheckpointSaver[Any],
    single_pass: bool = False,
    plan_driven: bool = False,
    plan_query_cap: int = 0,
    propose_mode: Literal["lookup", "memory"] = "lookup",
) -> Any:
    """Compile the consult graph. `single_pass` is the eval-only arm (O5): no `plan` call (the raw
    question is the one sub-question) and no `judge` (always synthesize, so never `propose`).
    `plan_driven` is the third arm (P8-D2, `D171`): `plan_queries` emits queries from the question
    alone (no tool, `D129`) and the model-free `retrieve` node runs them through `search_hub` in
    place of the worker fan-out; `judge -> synthesize | propose -> finalize` run unchanged. The two
    eval-only arms are mutually exclusive - a caller passes at most one. `executor` is closed over,
    not state - one executor per consult run, same as the earlier plain pipeline. `avail` is the
    deep/cheap outage snapshot `finalize` reads (D113): it starts `configured` and only
    `synthesize_node` ever flips an entry, on a non-fatal failure at call time - the ladder never
    probes readiness or calls a provider itself. `propose_mode="memory"` is the eval-only W4 baseline
    (P9a-C11, like `plan_driven`): `propose_memory` v1, no lookup, never fetchable. `hub_arxiv_ids` is
    read once by the caller and dropped from `discover`'s candidates (D195).
    """
    fanout = asyncio.Semaphore(fanout_limit)

    def _require_a_successful_model_call() -> None:
        """D113 abort rule: zero successful model calls ends the consult as `model_unavailable`."""
        if not any(s.tool.startswith("model.complete") and s.error is None for s in executor.steps):
            raise ConsultAborted("model_unavailable: no model call succeeded")

    def route_after_reduce(state: ConsultState) -> str:
        if not single_pass:
            return "judge"
        return "finalize" if executor.ledger.tripped is not None else "synthesize"
    avail = {"deep": True, "cheap": True}

    async def plan_node(state: ConsultState) -> dict[str, Any]:
        if single_pass:
            only = SubQuestion(idx=0, text=state["question"], expected_evidence="claim")
            return {"sub_questions": [dataclasses.asdict(only)]}
        if plan_driven:
            sub_qs = await nodes.plan_queries(
                state["question"], executor, cap=subquestion_cap, query_cap=plan_query_cap,
                temperature=temperature, max_output_tokens=plan_max_output_tokens,
            )
            return {"sub_questions": [dataclasses.asdict(sq) for sq in sub_qs]}
        sub_qs = await nodes.plan(
            state["question"], executor, cap=subquestion_cap,
            temperature=temperature, max_output_tokens=plan_max_output_tokens,
        )
        return {"sub_questions": [dataclasses.asdict(sq) for sq in sub_qs]}

    def dispatch_workers(state: ConsultState) -> list[Send] | str:
        if plan_driven:
            return "retrieve"  # one call, not fanned out - retrieve is model-free (P8-D2)
        return [Send("worker", sq) for sq in state["sub_questions"]]

    async def worker_node(job: dict[str, Any]) -> dict[str, Any]:
        sq = SubQuestion(**job)
        async with fanout:
            with scope(node="worker", worker_idx=sq.idx):
                wr = await nodes.worker(
                    sq, executor, temperature=temperature,
                    max_output_tokens=worker_max_output_tokens, max_turns=worker_max_turns,
                )
        return {"worker_results": [_worker_result_to_dict(wr)]}

    async def retrieve_node(state: ConsultState) -> dict[str, Any]:
        sub_qs = [SubQuestion(**d) for d in state["sub_questions"]]
        with scope(node="retrieve"):
            results = await nodes.retrieve(sub_qs, executor, query_cap=plan_query_cap)
        return {"worker_results": [_worker_result_to_dict(wr) for wr in results]}

    async def reduce_node(state: ConsultState) -> dict[str, Any]:
        return {}  # the merge reducer above already sorted by idx; nothing left to do here

    async def judge_node(state: ConsultState) -> dict[str, Any]:
        results = [_worker_result_from_dict(d) for d in state["worker_results"]]
        with scope(node="judge"):
            verdict, gaps = await nodes.judge(
                state["question"], results, executor, temperature=temperature,
                max_output_tokens=judge_max_output_tokens,
            )
        _require_a_successful_model_call()
        return {"judge_verdict": verdict, "judge_gaps": gaps}

    def route_after_judge(state: ConsultState) -> str:
        """D114 (j2): only a parsed `insufficient` with named gaps reaches `propose`; `failed`, a
        gap-less `insufficient` and a tripped ledger go straight to `finalize` (`GAP`, no
        proposals)."""
        if executor.ledger.tripped is not None:
            return "finalize"
        if state["judge_verdict"] == "sufficient":
            return "synthesize"
        if state["judge_verdict"] == "insufficient" and state.get("judge_gaps"):
            return "propose"
        return "finalize"

    async def propose_node(state: ConsultState) -> dict[str, Any]:
        if propose_mode == "memory":
            proposals = await nodes.propose_memory(
                state["question"], state["judge_gaps"], executor,
                temperature=temperature, max_output_tokens=propose_max_output_tokens, cap=max_proposals,
            )
            return {"proposals": proposals}
        lookups = await nodes.propose(
            state["question"], state["judge_gaps"], executor,
            temperature=temperature, max_output_tokens=propose_max_output_tokens, cap=max_lookups,
        )
        return {"lookups": lookups}

    async def discover_node(state: ConsultState) -> dict[str, Any]:
        if propose_mode == "memory":
            return {}
        candidates, lookups, counts = await nodes.discover(
            state.get("lookups") or [], executor, hub_ids=hub_arxiv_ids,
        )
        return {"candidates": candidates, "lookups": lookups, "lookup_counts": counts}

    async def pick_node(state: ConsultState) -> dict[str, Any]:
        if propose_mode == "memory":
            return {}
        proposals, dropped = await nodes.pick(
            state["question"], state["judge_gaps"], state.get("candidates") or [], executor,
            temperature=temperature, max_output_tokens=propose_max_output_tokens, cap=max_proposals,
        )
        return {"proposals": proposals, "lookup_counts": (state.get("lookup_counts") or {}) | {"pick_dropped": dropped}}

    def fetchable(state: ConsultState) -> list[str]:
        """Proposal ids this executor issued under `arxiv` (D195): a lookup result, never model text."""
        issued = executor.issued_ids.get("arxiv", set())
        return [p["arxiv_id"] for p in state.get("proposals") or [] if p.get("arxiv_id") in issued]

    def route_after_finalize(state: ConsultState) -> str:
        """D199: suspend iff >= 1 fetchable proposal, or every lookup failed by transport (after
        failover) with >= 1 query, so the operator can run the search at approve; else `END`, a
        `GAP` with unresolved suggestions."""
        if fetchable(state):
            return "approve"
        lookups = state.get("lookups") or []
        if lookups and all(lookup.get("failed_by") == "transport" for lookup in lookups):
            return "approve"
        return END

    async def approve_node(state: ConsultState) -> dict[str, Any]:
        """The approval and nothing else (D6, D116): re-run from its start on resume (P3-F1), so it
        writes its `needs_approval` row again on the resume run. The approved set reaches `spawn`
        through the executor (`approved_targets`), never through state."""
        # Every proposal id, unfiltered: an id this executor did not issue (a resume not seeded from
        # `candidates`) is `deny:identity` here, never a spawn (D195 (i)).
        targets = [p["arxiv_id"] for p in state.get("proposals") or [] if p.get("arxiv_id")]
        await executor.call("approve", "approve", {"targets": targets})
        interrupt({"proposals": state.get("proposals") or []})
        return {}

    async def spawn_node(state: ConsultState) -> dict[str, Any]:
        """One `ingest.spawn` per proposal, then per other checkpointed candidate the
        operator approved (D116, D195 (v)): iterates state, never the resume value, so a target
        outside the checkpoint is never even asked about."""
        spawned: list[str] = []
        targets = [p["arxiv_id"] for p in state.get("proposals") or [] if p.get("arxiv_id")]
        approved = executor.approved_targets or frozenset()
        targets += [
            c["arxiv_id"] for c in state.get("candidates") or []
            if c["arxiv_id"] in approved and c["arxiv_id"] not in targets
        ]
        for target in targets:
            try:
                child = await executor.call("spawn", "ingest.spawn", {"target": target})
            except Denied:
                continue  # `rejected` (or a budget denial); the row is already written
            except CallFailed as exc:
                logger.error("spawn of %s failed: %s", target, exc)
                continue
            spawned.append(child["run_id"])
        return {"spawned_ingest_run_ids": spawned}

    async def synthesize_node(state: ConsultState) -> dict[str, Any]:
        results = [_worker_result_from_dict(d) for d in state["worker_results"]]
        with scope(node="synthesize"):
            synthesized = await nodes.synthesize(
                state["question"], results, executor, temperature=temperature,
                max_output_tokens=synthesize_max_output_tokens, tier="deep",
            )
            if synthesized is None:
                avail["deep"] = False
                synthesized = await nodes.synthesize(
                    state["question"], results, executor, temperature=temperature,
                    max_output_tokens=synthesize_max_output_tokens, tier="cheap",
                )
        if synthesized is None:
            avail["cheap"] = False
            if single_pass:
                _require_a_successful_model_call()
            return {}
        answer, assertions, raw_citations = synthesized
        return {
            "answer": answer,
            "assertions": [dataclasses.asdict(a) for a in assertions],
            "raw_citations": [dataclasses.asdict(c) for c in raw_citations],
        }

    async def finalize_node(state: ConsultState) -> dict[str, Any]:
        evidence = bool(executor.issued_ids.get("span"))
        readiness = Readiness(
            hub_readable=True, deep_available=avail["deep"], cheap_available=avail["cheap"],
            budget_remaining=executor.ledger.tripped is None, evidence=evidence,
        )
        r = rung(readiness, judge_sufficient=single_pass or state.get("judge_verdict") == "sufficient")

        if r in ("FULL", "CHEAP_SYNTH"):
            raw = [Citation(**c) for c in state.get("raw_citations", [])]
            citations = await _finalize_citations(executor, raw)
            return {"rung": r, "citations": [dataclasses.asdict(c) for c in citations]}

        if r == "EXTRACTIVE":
            results = [_worker_result_from_dict(d) for d in state.get("worker_results", [])]
            citations = _extractive_citations(results)
            return {"rung": r, "citations": [dataclasses.asdict(c) for c in citations], "answer": "", "assertions": []}

        return {"rung": r, "citations": [], "answer": "", "assertions": []}

    graph = StateGraph(ConsultState)
    graph.add_node("plan", plan_node)
    graph.add_node("worker", worker_node)  # type: ignore[arg-type]  # Send payload, not ConsultState
    graph.add_node("retrieve", retrieve_node)
    graph.add_node("reduce", reduce_node)
    graph.add_node("judge", judge_node)
    graph.add_node("synthesize", synthesize_node)
    graph.add_node("finalize", finalize_node)
    graph.add_node("propose", propose_node)
    graph.add_node("discover", discover_node)
    graph.add_node("pick", pick_node)
    graph.add_node("approve", approve_node)
    graph.add_node("spawn", spawn_node)

    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", dispatch_workers, {"worker": "worker", "retrieve": "retrieve"})
    graph.add_edge("worker", "reduce")
    graph.add_edge("retrieve", "reduce")
    graph.add_conditional_edges(
        "reduce", route_after_reduce, {"judge": "judge", "synthesize": "synthesize", "finalize": "finalize"},
    )
    graph.add_conditional_edges(
        "judge", route_after_judge, {"synthesize": "synthesize", "propose": "propose", "finalize": "finalize"},
    )
    graph.add_edge("synthesize", "finalize")
    graph.add_edge("propose", "discover")
    graph.add_edge("discover", "pick")
    graph.add_edge("pick", "finalize")
    graph.add_conditional_edges("finalize", route_after_finalize, {"approve": "approve", END: END})
    graph.add_edge("approve", "spawn")
    graph.add_edge("spawn", END)

    return graph.compile(checkpointer=checkpointer)


def _thread(run_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": run_id}}


async def pending_proposals(app: Any, run_id: str) -> list[dict[str, Any]] | None:
    """The proposals of the interrupt pending on `run_id`'s thread, as checkpointed, or None when
    nothing is pending: a second resume is a silent no-op returning stale state (P3-F1), so this is
    checked before resuming, never discovered after."""
    snapshot = await app.aget_state(_thread(run_id))
    if not snapshot.interrupts:
        return None
    return list(snapshot.interrupts[0].value["proposals"])


async def pending_state(app: Any, run_id: str) -> dict[str, Any] | None:
    """The checkpointed state of `run_id`'s thread when an interrupt is pending, else None: what
    `christina approve` reads `proposals`, `candidates` and `lookups` from."""
    snapshot = await app.aget_state(_thread(run_id))
    if not snapshot.interrupts:
        return None
    return dict(snapshot.values)


async def resume_consult(app: Any, run_id: str, approved: list[str]) -> list[str]:
    """Resume once (D117). `approved` must equal the executor's `approved_targets`, which is what
    `decide()` reads; returns the spawned ingests' run ids."""
    final = await app.ainvoke(Command(resume={"approved": approved}), _thread(run_id))
    return list(final.get("spawned_ingest_run_ids", []))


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
    worker_max_turns: int,
    readiness: Readiness,
    fanout_limit: int,
    propose_max_output_tokens: int,
    max_proposals: int,
    max_lookups: int,
    hub_arxiv_ids: frozenset[str],
    checkpointer: BaseCheckpointSaver[Any],
    single_pass: bool = False,
    plan_driven: bool = False,
    plan_query_cap: int = 0,
    propose_mode: Literal["lookup", "memory"] = "lookup",
) -> ConsultResult:
    if not readiness.hub_readable:
        return ConsultResult(rung="UNAVAILABLE", question=question)

    app = build_graph(
        executor, subquestion_cap=subquestion_cap, temperature=temperature,
        plan_max_output_tokens=plan_max_output_tokens, worker_max_output_tokens=worker_max_output_tokens,
        judge_max_output_tokens=judge_max_output_tokens,
        synthesize_max_output_tokens=synthesize_max_output_tokens,
        worker_max_turns=worker_max_turns, fanout_limit=fanout_limit,
        propose_max_output_tokens=propose_max_output_tokens, max_proposals=max_proposals,
        max_lookups=max_lookups, hub_arxiv_ids=hub_arxiv_ids,
        checkpointer=checkpointer, single_pass=single_pass, plan_driven=plan_driven,
        plan_query_cap=plan_query_cap, propose_mode=propose_mode,
    )
    try:
        final = await app.ainvoke({"question": question}, _thread(executor.run_id))
    except CallFailed as exc:
        # D113 abort rule: a 401/403/quota failure anywhere ends the consult, not just the node it
        # hit - nothing after it on the same key was going to succeed either.
        if exc.fatal:
            raise ConsultAborted(f"model_unavailable: {exc.status}") from exc
        raise

    return ConsultResult(
        rung=final.get("rung", "GAP"),
        question=question,
        answer=final.get("answer", ""),
        assertions=[Assertion(**a) for a in final.get("assertions", [])],
        citations=[Citation(**c) for c in final.get("citations", [])],
        proposals=final.get("proposals", []),
        sub_questions=[SubQuestion(**d) for d in final.get("sub_questions", [])],
        worker_results=[_worker_result_from_dict(d) for d in final.get("worker_results", [])],
        judge_verdict=final.get("judge_verdict", ""),
        judge_gaps=final.get("judge_gaps", []),
        suspended=await pending_proposals(app, executor.run_id) is not None,
        lookups=final.get("lookups", []),
        lookup_counts=final.get("lookup_counts", {}),
    )
