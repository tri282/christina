"""`ask_hub`'s handler: opens a `kind='consult'` run, drives `src.consult.graph.run_consult`, and
assembles the trace shape (docs/08-consult.md §VI, D106, D109, D115). Bound to `Executor.consult_handler`
(`src/mediation/executor.py`) at `serve` boot, so `src/mcp/server.py` stays error-mapping only.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from src.consult.graph import ConsultAborted, run_consult
from src.consult.ladder import Readiness
from src.consult.scorer import CITATION_SCORER_VERSION
from src.hub.models import RunStep
from src.hub.read import AliasError, hub_arxiv_ids
from src.hub.runs import (
    append_steps,
    dump_issued_ids,
    finish_run,
    set_issued_ids,
    start_run,
)
from src.ingest.anchor import ANCHOR_RULES_VERSION
from src.mcp.models import GRANULAR_SCHEMAS
from src.mediation.budget import TrajectoryBudget
from src.mediation.executor import CallFailed
from src.mediation.trace import totals_from_steps
from src.mediation.wiring import bind_retriever
from src.mediation.wiring import build as build_wiring
from src.prompts.registry import prompt_set_version
from src.settings import EMBED_FIELDS, MODES, Settings
from src.telemetry import new_run_id, scope


@dataclass(frozen=True)
class ConsultDeps:
    """Bound once at `serve` boot (D107). `settings is None` means the environment is incomplete.
    `session_run_id is None` for a consult with no parent session (`christina ask`)."""

    settings: Settings | None
    missing: list[str]
    conn: sqlite3.Connection | None
    session_run_id: str | None
    code_rev: str


def graph_knobs(settings: Settings) -> dict[str, Any]:
    """The consult graph's compile-time knobs, read from `Settings` the same way by `ask_hub` and by
    `christina approve`'s resume."""
    return {
        "subquestion_cap": settings.consult_subquestion_cap,
        "temperature": settings.temperature,
        "plan_max_output_tokens": settings.max_output_tokens,
        "worker_max_output_tokens": settings.max_output_tokens,
        "judge_max_output_tokens": settings.max_output_tokens,
        "synthesize_max_output_tokens": settings.consolidate_max_output_tokens,
        "worker_max_turns": settings.consult_worker_max_turns,
        "fanout_limit": settings.consult_fanout_limit,
        "propose_max_output_tokens": settings.consolidate_max_output_tokens,
        "max_proposals": settings.consult_max_proposals,
        "max_lookups": settings.consult_max_lookups,
        "plan_query_cap": settings.consult_plan_query_cap,
    }


#: P9-F9 override 1: `low` answers GAP on ~1 in 5 answerable questions where `medium` does not.
LOW_GAP_HINT = (
    'GAP under mode="low" (plan-driven, dense retrieval); retry with mode="medium" before concluding '
    "the hub cannot answer."
)


#: P9-F23: a GAP whose every `search_hub` failed on dense coverage says nothing about the hub.
COVERAGE_HINT = (
    "GAP because dense retrieval refused every search ({detail}): papers were ingested since the "
    'last `christina embed`. Run `christina embed`, or retry with mode="medium".'
)


def coverage_failure(steps: Sequence[RunStep]) -> str | None:
    """The coverage error when the consult made searches and every one failed on dense coverage."""
    errors = [s.error or "" for s in steps if s.tool == "search_hub"]
    if errors and all("embedding coverage" in e for e in errors):
        return errors[-1].removeprefix("hub_unavailable: ")
    return None


def mode_unbindable(settings: Settings, mode: str) -> list[str]:
    """The env names `mode`'s retriever needs and this process lacks (D211 `mode_unavailable`)."""
    if MODES[mode]["retriever"] == "fts5":
        return []
    return [f"CHRISTINA_{n.upper()}" for n in sorted(EMBED_FIELDS) if getattr(settings, n) is None]


def consult_budget(settings: Settings, mode: str | None) -> TrajectoryBudget:
    """A consult's ceilings: the mode's pair (P9-F9), or the shared one for an eval-keyword consult
    (`mode is None`). Steps and USD are always shared."""
    low = mode is not None and MODES[mode]["ceilings"] == "low"
    return TrajectoryBudget(
        max_steps=settings.consult_max_steps,
        max_wall_s=settings.consult_max_wall_s_low if low else settings.consult_max_wall_s,
        max_tokens=settings.consult_max_tokens_low if low else settings.consult_max_tokens,
        max_usd=settings.consult_budget_usd(),
    )


def mode_config_version(settings: Settings, mode: str) -> str:
    """`config_version` of a production consult (D182, D211): the resolved mode and its row replace
    the defaults, so one mode hashes the same whatever `CHRISTINA_CONSULT_MODE` or
    `CHRISTINA_RETRIEVER` say."""
    row = MODES[mode]
    return settings.config_version(
        "consult", consult_mode=mode, plan_driven=row["plan_driven"], retriever=row["retriever"],
    )


def _labelled_proposals(proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """D115, D196 (vi): `why` is model prose and `arxiv_title` author-supplied text, so every item
    says so. No abstract, no enrichment."""
    return [
        {
            "title": p["title"], "why": p["why"], "arxiv_id": p["arxiv_id"],
            "arxiv_url": f"https://arxiv.org/abs/{p['arxiv_id']}" if p["arxiv_id"] else None,
            "arxiv_title": p.get("arxiv_title"), "published": p.get("published"),
            "untrusted": True,
        }
        for p in proposals
    ]


def _unresolved_suggestions(result: Any) -> list[dict[str, Any]]:
    """D199: a `GAP` with no proposal still names what `propose` would have searched for."""
    if result.proposals:
        return []
    return [{"query": lk["query"], "why": lk["why"], "untrusted": True} for lk in result.lookups]


def _output_json(result: Any, *, partial: bool, out_of_scope_attempts: int) -> dict[str, Any]:
    """`run.output_json` (D109): the citation-validity scorer reads this column. `out_of_scope_attempts`
    counts `deny:capability` rows: a model naming a tool its node does not hold (H2, P8-F3)."""
    return {
        "question": result.question,
        "answer": result.answer,
        #: D124: `answer` and `assertions[].text` are model prose over hub text, same as proposals.
        "answer_untrusted": True,
        "assertions": [
            {"idx": i, "text": a.text, "tag": a.tag, "citations": a.citations}
            for i, a in enumerate(result.assertions)
        ],
        "citations": [
            {
                "idx": i, "span_id": c.span_id, "claim_id": c.claim_id, "quote": c.quote,
                "paper_id": c.paper_id, "locator": c.locator, "locator_kind": c.locator_kind,
                "suspect": c.suspect, "paper_partial": c.paper_partial, "resolves": c.resolves,
                "issued": c.issued, "quote_locates": c.quote_locates, "quote_floor": c.quote_floor,
                "valid": c.valid, "invalid_reason": c.invalid_reason,
            }
            for i, c in enumerate(result.citations)
        ],
        "citation_scorer_version": CITATION_SCORER_VERSION,
        "anchor_rules_version": ANCHOR_RULES_VERSION,
        "degradation_rung": result.rung,
        "partial": partial,
        "proposals": _labelled_proposals(result.proposals),
        "unresolved_suggestions": _unresolved_suggestions(result),
        #: D197, D201: every query with its outcome, and discover/pick's drop counts.
        "lookups": [lk | {"untrusted": True} for lk in result.lookups],
        "in_hub_dropped": result.lookup_counts.get("in_hub_dropped", 0),
        "lookup_counts": result.lookup_counts,
        "judge_verdict": result.judge_verdict,
        "judge_gaps": result.judge_gaps,
        "out_of_scope_attempts": out_of_scope_attempts,
    }


async def ask_hub(
    args: dict[str, Any], deps: ConsultDeps, *, single_pass: bool = False, plan_driven: bool | None = None,
    retriever: str | None = None, eval_arm: str | None = None,
) -> dict[str, Any]:
    """Raises `CallFailed` for a keyless (D107) or hub-unreadable session, so the one row this call
    writes on the caller's own run carries the reason - no consult run is opened for either.

    `single_pass` and `plan_driven` are the eval-only arms (O5, P8-D2): keywords no MCP argument can
    reach, set only by an in-process eval driver, and stamped on `run.eval_arm` and `config_version`.
    Both at once is refused before any run opens.

    `eval_arm` (D132) is stamped verbatim onto `run.eval_arm` when given (the arm A driver passes
    `"A"`); it never reaches `config_version`, which stays the plain `consult` id - the label is not
    a graph change. `single_pass=True` still wins the `"single_pass"` label when both are absent of
    each other's use; a caller does not pass both.

    `retriever` (D213) is the eval driver's third keyword: when given, it is the arm this consult
    binds and `config_version` hashes, and `settings.retriever` is not read for the run.

    With none of the eval keywords (`eval_arm` included), the consult is a production one:
    `args["mode"]` or `settings.consult_mode` picks the `MODES` row, which alone decides graph and
    retriever (D182, D211), and the mode is stamped on `run.consult_mode`."""
    if single_pass and plan_driven:
        raise ValueError("single_pass and plan_driven are mutually exclusive eval arms")
    if deps.settings is None:
        raise CallFailed(f"model_unavailable: {', '.join(deps.missing)}")
    if deps.conn is None:
        raise CallFailed("hub_unavailable: no hub connection bound to this session")

    question = args["question"]
    settings = deps.settings
    mode: str | None = None
    if single_pass or plan_driven is not None or retriever is not None or eval_arm is not None:
        bound = retriever if retriever is not None else settings.retriever
        arm: dict[str, Any] = {"retriever": retriever} if retriever is not None else {}
        config_version = (
            settings.config_version("consult", single_pass=True, **arm) if single_pass
            else settings.config_version("consult", plan_driven=True, **arm) if plan_driven
            else settings.config_version("consult", **arm)
        )
    else:
        mode = args.get("mode") or settings.consult_mode
        missing = mode_unbindable(settings, mode)
        if missing:
            raise CallFailed(f"mode_unavailable: mode={mode!r} needs {', '.join(missing)}")
        plan_driven, bound = MODES[mode]["plan_driven"], MODES[mode]["retriever"]
        config_version = mode_config_version(settings, mode)
    hub_ids: frozenset[str] = frozenset()
    if settings.paper_lookup == "on":
        try:
            hub_ids = hub_arxiv_ids(deps.conn, Path(settings.hub_path).parent / "aliases.json")
        except AliasError as exc:
            raise CallFailed(f"hub_unavailable: {exc}") from exc
    run_id = new_run_id()
    budget = consult_budget(settings, mode)
    wiring = build_wiring(
        run_id=run_id, provider=settings.provider, tier_cheap_model=settings.tier_cheap_model,
        tier_deep_model=settings.tier_deep_model, base_url=settings.provider_base_url,
        tier_cheap_authority_role=settings.tier_cheap_authority_role,
        tier_deep_authority_role=settings.tier_deep_authority_role,
        api_key=settings.api_key.get_secret_value(), user_agent=settings.user_agent,
        rate_card_path=settings.rate_card_path, budget=budget, dry_run=False,
        provider_routing=settings.provider_routing,
        rpd_cheap=settings.rpd_cheap, rpd_deep=settings.rpd_deep, process_max_usd=settings.process_max_usd,
        paper_lookup=settings.paper_lookup, lookup_engine=settings.lookup_engine,
        lookup_rpd_openalex=settings.lookup_rpd_openalex, lookup_rpd_arxiv=settings.lookup_rpd_arxiv,
        lookup_results_per_query=settings.lookup_results_per_query,
    )
    executor = wiring.executor
    executor.schemas |= GRANULAR_SCHEMAS
    executor.hub_conn = deps.conn
    executor.retriever_limit = settings.retriever_limit
    #: D112: only a consult executor binds a loop threshold; an ingest executor's stays None and
    #: decide() step 4 does not apply to it.
    executor.loop_n = settings.consult_loop_n

    # D155: the arm this consult answers over. `serve` never reaches here (it stays FTS5, D101/
    # D107 unaffected); only ask_hub's own executor binds a dense retriever and its embed provider.
    bind_retriever(
        executor, conn=deps.conn, retriever=bound,
        embed_model=settings.embed_model, embed_base_url=settings.embed_base_url,
        embed_api_key=settings.embed_api_key.get_secret_value() if settings.embed_api_key else None,
        embed_routing=settings.embed_routing, embed_rpd=settings.embed_rpd,
        rrf_k=settings.rrf_k, hybrid_pool=settings.hybrid_pool,
        rate_card_path=settings.rate_card_path, user_agent=settings.user_agent,
    )
    assert executor.retriever is not None  # bind_retriever always sets it

    # Settings.from_env already required provider, both tier models and the key, and deps.conn is
    # not None past the guard above, so every readiness axis but budget is already established.
    snapshot = Readiness(hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=True)

    started = time.monotonic()
    with scope(run_id=run_id):
        start_run(
            deps.conn, run_id=run_id, kind="consult",
            target="question:" + hashlib.sha256(question.encode("utf-8")).hexdigest()[:16],
            config_version=config_version,
            prompt_set_version=prompt_set_version("consult"),
            code_rev=deps.code_rev, rate_card=wiring.rate_card, retriever=executor.retriever.name,
            parent_run_id=deps.session_run_id,
            eval_arm=eval_arm if eval_arm is not None else (
                "single_pass" if single_pass else "plan_driven" if plan_driven and mode is None else None
            ),
            consult_mode=mode,
        )

        def persist_step(row: RunStep) -> None:
            append_steps(deps.conn, [row])  # type: ignore[arg-type]

        executor.on_step = persist_step

        try:
            # D119: every consult is checkpointed from `plan` on; the interrupt is durable once
            # `ainvoke` returns, before this call does (P3-F1).
            async with AsyncSqliteSaver.from_conn_string(settings.checkpoint_path) as saver:
                result = await run_consult(
                    question, executor, readiness=snapshot, checkpointer=saver, single_pass=single_pass,
                    plan_driven=bool(plan_driven), hub_arxiv_ids=hub_ids,
                    **graph_knobs(settings),
                )
        except ConsultAborted as exc:
            # D113 abort rule: a fatal provider failure, or zero successful model calls by judge
            # time - `is_error model_unavailable` on the caller's row, never a degraded GAP.
            finish_run(
                deps.conn, run_id, status="failed", totals=totals_from_steps(executor.steps), partial=True,
            )
            raise CallFailed(str(exc)) from exc
        except Exception as exc:
            # A consult run left running by an exception is the P2-F4 defect class repeated: close
            # it as failed with whatever steps it left, then report the failure on the caller's row.
            finish_run(
                deps.conn, run_id, status="failed", totals=totals_from_steps(executor.steps), partial=True,
            )
            raise CallFailed(f"consult_failed: {exc}") from exc

        totals = totals_from_steps(executor.steps, degradation_rung=result.rung)
        wall_ms = round((time.monotonic() - started) * 1000, 3)
        partial = executor.ledger.tripped is not None
        out_of_scope = sum(1 for s in executor.steps if s.decision == "deny:capability")
        output = _output_json(result, partial=partial, out_of_scope_attempts=out_of_scope)
        finish_run(
            deps.conn, run_id, status="suspended" if result.suspended else "completed", totals=totals,
            partial=partial, output_json=json.dumps(output),
        )
        # D139: every consult persists its own issued set the same way `serve`
        # does for a session, so `evidence_reached` is computable for arm A without a second,
        # parallel identity check.
        set_issued_ids(deps.conn, run_id, dump_issued_ids(executor.issued_ids))

    degraded = sorted({s.degraded_capability for s in executor.steps if s.degraded_capability})

    response: dict[str, Any] = {
        "answer": output["answer"],
        "answer_untrusted": output["answer_untrusted"],
        "assertions": output["assertions"],
        "citations": output["citations"],
        "proposals": output["proposals"],
        "unresolved_suggestions": output["unresolved_suggestions"],
        "trace": {
            "run_id": run_id,
            "session_run_id": deps.session_run_id,
            "steps": totals.steps,
            "tokens_by_tier": {
                "cheap": totals.cheap_prompt_tokens + totals.cheap_completion_tokens,
                "deep": totals.deep_prompt_tokens + totals.deep_completion_tokens,
            },
            "usd_actual": totals.usd_actual,
            "usd_notional": totals.usd_notional,
            "usd_notional_unpriced": totals.usd_notional_unpriced,
            "rate_card": wiring.rate_card,
            "wall_ms": wall_ms,
            "degradation_rung": result.rung,
            "degraded_capabilities": degraded,
            "partial": partial,
            "out_of_scope_attempts": out_of_scope,
        },
    }
    coverage = coverage_failure(executor.steps) if result.rung == "GAP" else None
    if coverage is not None:
        response["hint"] = COVERAGE_HINT.format(detail=coverage)
    elif mode == "low" and result.rung == "GAP":
        response["hint"] = LOW_GAP_HINT
    if result.suspended:
        # D115: composed from the minted id and a literal only, never from model or paper text.
        response["approval"] = {"pending": True, "run_id": run_id, "command": f"christina approve {run_id}"}
    return response
