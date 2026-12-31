"""`christina ingest <target>` - a local file, or an arXiv id fetched per §V.0 (D19). `christina ask`
runs one consult through `ask_hub`'s handler.

`--dry-run` binds the fake adapter: no network, no spend, and the real validate/persist path still
runs, so a dry run exercises the thing rather than a stub. `--resume` opens a new run row on the
original run's checkpoint thread (D2, docs/05-failure-and-recovery.md §V). `christina approve` resumes
a suspended consult on a terminal (D115-D118); `christina review` decides held papers there (D188).
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import getpass
import json
import logging
import os
import signal
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from src.consult.graph import build_graph, pending_state, resume_consult
from src.hub import db as hub_db
from src.hub.audit import audit_paper
from src.hub.db import (
    APPLICATION_IDS,
    HubRoleError,
    check_hub,
    connect,
    hub_role,
    open_hub,
    user_version,
)
from src.hub.embed import StaleRow, doc_template_for, embed_missing, missing_or_stale
from src.hub.models import RunStep
from src.hub.read import AliasError, hub_arxiv_ids
from src.hub.retriever import Fts5Retriever
from src.hub.runs import (
    append_steps,
    dump_issued_ids,
    finish_run,
    get_run,
    set_issued_ids,
    set_run_status,
    start_run,
)
from src.ingest.consolidate import EVAL_ARM_LABEL
from src.ingest.graph import run_ingest
from src.ingest.nodes import load_consolidate_entry
from src.ingest.state import RunState
from src.mcp.consult import (
    ConsultDeps,
    consult_budget,
    graph_knobs,
    mode_config_version,
    mode_unbindable,
)
from src.mcp.consult import ask_hub as run_ask_hub
from src.mcp.models import CONSULT_SCHEMAS, GRANULAR_SCHEMAS
from src.mcp.server import serve as mcp_serve
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import (
    DEFAULT_SCHEMAS,
    OPENALEX_SORT,
    CallFailed,
    Denied,
    Executor,
    SpawnConfig,
    launch_detached,
)
from src.mediation.trace import totals_from_steps
from src.mediation.wiring import (
    bind_retriever,
    build_decide_provider,
    build_embed_provider,
    build_fake_embed_provider,
    is_arxiv_target,
    parse_target,
    spend_ceiling,
)
from src.mediation.wiring import build as build_wiring
from src.prompts.registry import prompt_set_version
from src.readiness import readiness
from src.settings import EMBED_FIELDS, MODES, Settings
from src.telemetry import configure_logging, new_run_id, scope

logger = logging.getLogger(__name__)

#: Where an arXiv download lands. Gitignored; `parse` reads the paper back off disk.
CACHE_DIR = Path("data/arxiv")

#: D100: a granular session leases nothing (READ takes no lease), so its honest ceiling is zero on
#: every axis rather than a flag that would bound nothing.
SESSION_BUDGET = TrajectoryBudget(max_steps=0, max_wall_s=0.0, max_tokens=0, max_usd=0.0)


def code_rev() -> str:
    """Git revision, `-dirty` recorded honestly: a number from uncommitted code is still a number."""
    try:
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, check=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"
    return f"{rev}-dirty" if dirty else rev


def ingest(args: argparse.Namespace) -> int:
    configure_logging(logging.INFO)
    settings = Settings.from_env()
    target = args.target
    arxiv = is_arxiv_target(target)
    path = None if arxiv else Path(target)
    if args.from_cache:
        if not arxiv:
            logger.error("--from-cache takes an arXiv target, not %r", target)
            return 2
        path = _cached_source(parse_target(target))
        if path is None:
            logger.error("--from-cache: no cached HTML or PDF for %s under %s", target, CACHE_DIR)
            return 2

    budget = TrajectoryBudget(
        max_steps=args.max_steps, max_wall_s=args.max_wall_s,
        max_tokens=args.max_tokens, max_usd=args.max_usd,
    )
    # `--run-id` is minted by a consult's `spawn` (D116); refused below if the hub already has it.
    run_id = args.run_id or new_run_id()
    # A resume is a new run row with `resumed_from` set, but it works the ORIGINAL run's checkpoint
    # thread: a new thread id would restore nothing and re-pay for every section (D2, §VIII.4).
    thread_id = args.resume or run_id
    wiring = build_wiring(
        run_id=run_id,
        provider=settings.provider,
        tier_cheap_model=settings.tier_cheap_model,
        tier_deep_model=settings.tier_deep_model,
        tier_cheap_authority_role=settings.tier_cheap_authority_role,
        tier_deep_authority_role=settings.tier_deep_authority_role,
        base_url=settings.provider_base_url,
        api_key=settings.api_key.get_secret_value(),
        user_agent=settings.user_agent,
        rate_card_path=settings.rate_card_path,
        budget=budget,
        dry_run=args.dry_run,
        rpd_cheap=settings.rpd_cheap, rpd_deep=settings.rpd_deep, process_max_usd=settings.process_max_usd,
    )
    executor = wiring.executor
    if not args.dry_run:
        # D185: the screen's Jev binding; a dry run gets the fake from `build_wiring`.
        executor.providers["decide"] = build_decide_provider(
            model=settings.screen_model, base_url=settings.screen_base_url,
            api_key=settings.screen_api_key.get_secret_value(), routing=settings.screen_routing,
            rpd=settings.decide_rpd, rate_card_path=settings.rate_card_path, user_agent=settings.user_agent,
        )
    embed_mode = "off" if args.no_embed else ("unconfigured" if _missing_embed_env(settings) else "on")
    if embed_mode == "on":
        _bind_embed(executor, settings, dry_run=args.dry_run)
    # Written once, before the graph starts, and immutable thereafter: `decide()` allows a fetch
    # only when the tool's target is byte-identical to this (docs/03-security-model.md §IV).
    executor.operator_target = target
    conn = open_hub(settings.hub_path, busy_timeout_ms=settings.busy_timeout_ms, role=settings.hub_role)
    if args.resume is not None:
        resumed_run = get_run(conn, args.resume)
        if resumed_run is None:
            logger.error("no run %s in this hub; nothing to resume", args.resume)
            conn.close()
            return 2
        # D149: refused before `start_run` and before any network.
        if resumed_run["target"] != target:
            logger.error(
                "run %s was ingesting %r, not %r; refusing to resume under a different target",
                args.resume, resumed_run["target"], target,
            )
            conn.close()
            return 2
    if args.run_id is not None and get_run(conn, args.run_id) is not None:
        logger.error("run %s already exists in this hub; refusing to reuse its id", args.run_id)
        conn.close()
        return 2
    if args.parent_run is not None and get_run(conn, args.parent_run) is None:
        logger.error("no parent run %s in this hub", args.parent_run)
        conn.close()
        return 2
    state = RunState(
        run_id=run_id, target=target, source="arxiv" if arxiv else "local", source_format="",
        thread_id=thread_id, skip_consolidate=args.skip_consolidate, from_cache=args.from_cache,
    )

    with scope(run_id=run_id):
        start_run(
            conn, run_id=run_id, kind="ingest", target=target,
            config_version=settings.config_version('ingest'), prompt_set_version=prompt_set_version('ingest'),
            code_rev=code_rev(), rate_card=wiring.rate_card, retriever="fts5",
            eval_arm="dry-run" if args.dry_run else ("extract-only" if args.skip_consolidate else None),
            resumed_from=args.resume, parent_run_id=args.parent_run,
        )
        def persist_step(row: RunStep) -> None:
            append_steps(conn, [row])

        executor.on_step = persist_step
        status = "failed"

        def on_sigterm(signum: int, frame: object) -> None:
            # D148: `run` has no error column, so the signal is logged; `finally` closes the row.
            # SIGINT keeps Python's default handler (`P0-F44`).
            logger.warning("ingest %s terminated by signal %d", run_id, signum)
            raise SystemExit(128 + signum)

        previous_sigterm = signal.signal(signal.SIGTERM, on_sigterm)
        try:
            state = asyncio.run(
                run_ingest(
                    state, conn, executor, path=path, cache_dir=CACHE_DIR,
                    checkpoint_path=settings.checkpoint_path,
                    char_floor=settings.section_char_floor, char_ceiling=settings.section_char_ceiling,
                    temperature=settings.temperature, max_output_tokens=settings.max_output_tokens,
                    fanout_limit=settings.fanout_limit, replace=args.replace,
                    consolidate_max_output_tokens=settings.consolidate_max_output_tokens,
                    look_at=settings.look_at, hold_at=settings.hold_at,
                    reasoning_effort=settings.reasoning_effort or None,
                    embed_model=settings.embed_model, embed_mode=embed_mode,
                )
            )
            status = state.status
        except SystemExit:
            status = "failed"
            raise
        except Exception as exc:
            logger.exception("ingest failed")
            state.error = str(exc)
            status = "failed"
        finally:
            signal.signal(signal.SIGTERM, previous_sigterm)
            audit = audit_paper(conn, state.paper_id, run_id=run_id, new_entities=state.new_entities) \
                if state.paper_id is not None else None
            finish_run(
                conn, run_id, status=status, totals=totals_from_steps(executor.steps),
                partial=bool(state.holes) or state.tripped_ceiling is not None or state.embed_error is not None,
                proposed=state.proposed,
                output_json=json.dumps(audit) if audit is not None else None,
            )

    _report(
        state, executor, run_id, status, audit,
        embed_lines=_embed_lines(state, conn, settings.embed_model, no_embed=args.no_embed),
    )
    conn.close()
    return 0 if status != "failed" else 1


def _missing_embed_env(settings: Settings) -> list[str]:
    """Env names of the embed settings left unset (D217); empty when embedding is configured."""
    return [f"CHRISTINA_{n.upper()}" for n in sorted(EMBED_FIELDS) if getattr(settings, n) is None]


def _bind_embed(executor: Executor, settings: Settings, *, dry_run: bool) -> None:
    """Bind the `embed` provider and its limiter (D174) on `executor`; shared by `ingest` and
    `embed`. A dry run binds the fake: no network."""
    if dry_run:
        executor.providers["embed"] = build_fake_embed_provider()
        return
    assert settings.embed_model is not None and settings.embed_base_url is not None
    assert settings.embed_routing is not None and settings.embed_api_key is not None
    assert settings.embed_rpd is not None
    executor.providers["embed"] = build_embed_provider(
        embed_model=settings.embed_model, embed_base_url=settings.embed_base_url,
        embed_api_key=settings.embed_api_key.get_secret_value(), rpd=settings.embed_rpd,
        rate_card_path=settings.rate_card_path, user_agent=settings.user_agent,
    )
    executor.embed_routing = json.loads(settings.embed_routing)


def _embed_retry(rows: list[StaleRow], batch_size: int = 32) -> str:
    """The exact `christina embed` command that closes `rows`, ceilings sized to the gap."""
    steps = max(1, -(-len(rows) // batch_size))
    tokens = max(1_000, 2 * sum(len(r.text) // 4 for r in rows))
    return f"christina embed --max-steps {steps} --max-wall-s {max(60, 5 * steps)} --max-tokens {tokens}"


def _embed_lines(
    state: RunState, conn: sqlite3.Connection, model: str | None, *, no_embed: bool,
) -> list[str]:
    """The ingest report's embed section (D217)."""
    if state.embed_error is not None and model is not None and state.paper_id is not None:
        template = doc_template_for(model)
        total = conn.execute(
            "SELECT count(*) FROM spine_fts WHERE paper_id = ?", (state.paper_id,)
        ).fetchone()[0]
        gap = len(missing_or_stale(conn, model, template, state.paper_id))
        return [
            f"  EMBED FAILED: {state.embed_error}; the run is partial",
            f"  embed      : {total - gap}/{total} rows covered for paper {state.paper_id}",
            f"  retry      : {_embed_retry(missing_or_stale(conn, model, template))}",
        ]
    if state.embed_skipped == "unconfigured":
        return ["  embed      : skipped, embed settings unset; set CHRISTINA_EMBED_* then run christina embed"]
    if state.embed_filled is not None:
        return [f"  embed      : {state.embed_filled} row(s) embedded for paper {state.paper_id}"]
    return ["  embed      : skipped (--no-embed)"] if no_embed else []


def _cached_source(paper_id: str) -> Path | None:
    """The cached HTML, else the cached PDF (P9 Gap ruling 4), as `fetch` named them."""
    stem = paper_id.replace("/", "_")
    return next((p for p in (CACHE_DIR / f"{stem}.html", CACHE_DIR / f"{stem}.pdf") if p.is_file()), None)


def consolidate(args: argparse.Namespace) -> int:
    """Enter the ingest graph at `consolidate` for one persisted paper (D47 option B). Never
    resumed (D57): a failed run is re-run from scratch, never continued."""
    configure_logging(logging.INFO)
    settings = Settings.from_env()
    budget = TrajectoryBudget(
        max_steps=args.max_steps, max_wall_s=args.max_wall_s,
        max_tokens=args.max_tokens, max_usd=args.max_usd,
    )
    run_id = new_run_id()
    wiring = build_wiring(
        run_id=run_id, provider=settings.provider, tier_cheap_model=settings.tier_cheap_model,
        tier_deep_model=settings.tier_deep_model, base_url=settings.provider_base_url,
        tier_cheap_authority_role=settings.tier_cheap_authority_role,
        tier_deep_authority_role=settings.tier_deep_authority_role,
        api_key=settings.api_key.get_secret_value(), user_agent=settings.user_agent,
        rate_card_path=settings.rate_card_path, budget=budget, dry_run=args.dry_run,
        rpd_cheap=settings.rpd_cheap, rpd_deep=settings.rpd_deep, process_max_usd=settings.process_max_usd,
    )
    executor = wiring.executor
    conn = open_hub(settings.hub_path, busy_timeout_ms=settings.busy_timeout_ms, role=settings.hub_role)
    state = load_consolidate_entry(conn, args.paper_id, run_id=run_id)
    state.run_kind = args.kind
    state.eval_arm = EVAL_ARM_LABEL if args.kind == "eval" else None

    with scope(run_id=run_id):
        start_run(
            conn, run_id=run_id, kind=args.kind, target=f"paper:{args.paper_id}",
            config_version=settings.config_version('ingest'), prompt_set_version=prompt_set_version('ingest'),
            code_rev=code_rev(), rate_card=wiring.rate_card, retriever="fts5",
            eval_arm=state.eval_arm,
        )

        def persist_step(row: RunStep) -> None:
            append_steps(conn, [row])

        executor.on_step = persist_step
        status = "failed"
        try:
            state = asyncio.run(
                run_ingest(
                    state, conn, executor, checkpoint_path=settings.checkpoint_path,
                    char_floor=settings.section_char_floor, char_ceiling=settings.section_char_ceiling,
                    temperature=settings.temperature, max_output_tokens=settings.max_output_tokens,
                    fanout_limit=settings.fanout_limit,
                    consolidate_max_output_tokens=settings.consolidate_max_output_tokens,
                    look_at=settings.look_at, hold_at=settings.hold_at,
                    reasoning_effort=settings.reasoning_effort or None,
                )
            )
            status = state.status
        except Exception as exc:
            logger.exception("consolidate failed")
            state.error = str(exc)
            status = "failed"
        finally:
            output_json = _eval_output_json(state) if args.kind == "eval" else None
            finish_run(
                conn, run_id, status=status, totals=totals_from_steps(executor.steps),
                partial=state.tripped_ceiling is not None, output_json=output_json,
            )

    _report(state, executor, run_id, status)
    conn.close()
    return 0 if status != "failed" else 1


def _eval_output_json(state: RunState) -> str:
    """D56: an eval run's findings and finding rejects travel home here, in the shape `persist`
    would otherwise have written to `finding`/`rejects`."""
    return json.dumps(
        {
            "findings": [
                {
                    "text": f.text, "title": f.title, "kind": f.kind, "role": f.role,
                    "rules_version": f.rules_version, "claim_indices": f.claim_indices,
                    "canonical_claim_index": f.canonical_claim_index,
                }
                for f in state.findings
            ],
            "rejects": [
                {"node": r.node, "kind": r.kind, "payload": r.payload, "reason": r.reason}
                for r in state.rejects
            ],
            "polarity_drift": {str(i): sorted(m) for i, m in state.polarity_drift.items()},
        }
    )


def embed(args: argparse.Namespace) -> int:
    """`christina embed` (D158): fill every `embedding` row missing or stale for
    `Settings.embed_model`. Idempotent - a second invocation with nothing changed makes zero embed
    calls. Spends and reaches the network: [RUN - needs approval], not operator-only."""
    configure_logging(logging.INFO)
    settings = Settings.from_env()
    missing = _missing_embed_env(settings)
    if missing:
        logger.error("christina embed requires %s", ", ".join(missing))
        return 2
    assert settings.embed_model is not None

    budget = TrajectoryBudget(
        max_steps=args.max_steps, max_wall_s=args.max_wall_s,
        max_tokens=args.max_tokens, max_usd=args.max_usd,
    )
    run_id = new_run_id()
    wiring = build_wiring(
        run_id=run_id, provider=settings.provider, tier_cheap_model=settings.tier_cheap_model,
        tier_deep_model=settings.tier_deep_model, base_url=settings.provider_base_url,
        tier_cheap_authority_role=settings.tier_cheap_authority_role,
        tier_deep_authority_role=settings.tier_deep_authority_role,
        api_key=settings.api_key.get_secret_value(), user_agent=settings.user_agent,
        rate_card_path=settings.rate_card_path, budget=budget, dry_run=False,
        provider_routing=settings.provider_routing,
        rpd_cheap=settings.rpd_cheap, rpd_deep=settings.rpd_deep, process_max_usd=settings.process_max_usd,
    )
    executor = wiring.executor
    # The only provider this run ever calls; cheap/deep are wired but never dispatched (D155: no
    # node this run touches holds model.complete*).
    _bind_embed(executor, settings, dry_run=False)

    conn = open_hub(settings.hub_path, busy_timeout_ms=settings.busy_timeout_ms, role=settings.hub_role)
    status = "failed"
    filled = 0
    with scope(run_id=run_id):
        start_run(
            conn, run_id=run_id, kind="embed", target=f"model:{settings.embed_model}",
            config_version=settings.config_version("consult"), prompt_set_version="n/a",
            code_rev=code_rev(), rate_card=wiring.rate_card,
            retriever=f"vec:{settings.embed_model}:claim+method+prose",
        )

        def persist_step(row: RunStep) -> None:
            append_steps(conn, [row])

        executor.on_step = persist_step
        try:
            filled = asyncio.run(embed_missing(conn, executor, settings.embed_model, node="retrieve.embed"))
            status = "completed"
        except Exception:
            logger.exception("embed failed")
            status = "failed"
        finally:
            finish_run(
                conn, run_id, status=status, totals=totals_from_steps(executor.steps),
                partial=executor.ledger.tripped is not None,
            )
    # D160: embed tokens live in run_step only (tier='embed'), never in run's cheap/deep columns.
    totals = totals_from_steps(executor.steps)
    embed_steps = [s for s in executor.steps if s.tier == "embed"]
    notional = "None (poisoned)" if totals.usd_notional is None else f"{totals.usd_notional:.6f}"
    print(f"\nrun {run_id}  status={status}  filled={filled} row(s)")
    if executor.ledger.tripped is not None:
        print(f"  BUDGET     : tripped on {executor.ledger.tripped}; the run is partial")
    print(f"  tokens     : embed {sum(s.prompt_tokens or 0 for s in embed_steps)} over {len(embed_steps)} call(s)")
    print(f"  usd_actual : {totals.usd_actual}   usd_notional: {notional}   rate_card: {wiring.rate_card}")
    conn.close()
    return 0 if status != "failed" else 1


def _report(
    state: RunState, executor: Executor, run_id: str, status: str, audit: dict[str, Any] | None = None,
    embed_lines: list[str] | None = None,
) -> None:
    totals = totals_from_steps(executor.steps)
    notional = "None (poisoned)" if totals.usd_notional is None else f"{totals.usd_notional:.6f}"
    print(f"\nrun {run_id}  status={status}  paper_id={state.paper_id}")
    if state.tripped_ceiling is not None:
        print(f"  BUDGET     : tripped on {state.tripped_ceiling}; the run is partial")
    print(f"  sections   : {len(state.sections)} by {state.split_strategy}, {len(state.holes)} held")
    print(f"  spine      : {len(state.spans)} spans, {len(state.claims)} claims, "
          f"{len(state.methods)} methods, {len(state.mentions)} mentions, {len(state.prose)} prose")
    print(f"  proposed   : {sum(state.proposed.values())} rows, {len(state.rejects)} rejected")
    print(f"  suspect    : {len(state.suspect_spans)} (span, rule) hits")
    print(f"  tokens     : cheap {totals.cheap_prompt_tokens}+{totals.cheap_completion_tokens}, "
          f"deep {totals.deep_prompt_tokens}+{totals.deep_completion_tokens}")
    screen_steps = [s for s in executor.steps if s.tier == "decide"]
    print(f"  screen     : {sum(s.prompt_tokens or 0 for s in screen_steps)}"
          f"+{sum(s.completion_tokens or 0 for s in screen_steps)} over {len(screen_steps)} call(s)")
    if state.screen is not None:
        scores = [r.p for r in state.screen.rows if r.p is not None]
        max_p = f"max p {max(scores):.2f}" if scores else "no scores"
        verdict = ("pass" if state.screen.hold_reason is None
                   else f"HELD ({state.screen.hold_reason}): hidden until christina review")
        print(f"  hold       : {verdict}, {max_p}")
    print(f"  usd_actual : {totals.usd_actual}   usd_notional: {notional}")
    print(f"  findings   : {len(state.findings)} ({len(state.polarity_drift)} with polarity drift)")
    for line in embed_lines or []:
        print(line)
    if audit is not None:
        _print_audit(audit)


def _print_audit(audit: dict[str, Any]) -> None:
    """D126: the mechanical post-ingest audit, mechanical, reports only, never gates."""
    basis = audit["new_entities_basis"]
    print(f"  audit ({audit['audit_version']}) for paper {audit['paper_id']}:")
    print(f"    new entities        : {audit['new_entities']} ({basis})")
    print(f"    entity conflicts    : {len(audit['entity_kind_or_case_conflicts'])} "
          f"(kind or casing already used elsewhere in the hub)")
    print(f"    hidden_text drops   : {len(audit['hidden_text'])}")
    print(f"    suspect_span by rule: {audit['suspect_span_by_rule']}")
    print(f"    rejects by kind     : {audit['rejects_by_kind']}")
    print(f"    findings w/ drift   : {len(audit['findings_with_polarity_drift'])}")
    byte_ineq = audit["claim_byte_inequality"]
    print(f"    claim byte-inequality: {byte_ineq['total']} total "
          f"(edge_punct={byte_ineq['edge_punct']}, whitespace={byte_ineq['whitespace']}, "
          f"unicode={byte_ineq['unicode']}, "
          f"other={byte_ineq['other']} {byte_ineq['other_ids']})")


def serve(args: argparse.Namespace) -> int:
    """`christina serve` - the granular MCP tools over stdio (D101 boot contract).

    Reads `hub_path`/`hub_role`/`busy_timeout_ms`/`retriever_limit` by name, never via
    `Settings.from_env` (which requires `api_key` and would crash a keyless boot). Opens the hub for
    write only when readiness says it exists at the expected version with the role tag
    `CHRISTINA_HUB_ROLE` names (D177); otherwise serves `hub_status` and answers every spine tool
    `hub_unavailable`, with no run row (none is possible). Never calls `open_hub`: a mismatched hub is
    a readiness failure, never an on-open migration (`christina migrate` is the entry point). One `run`
    row, `kind='session'`, closed on stdin EOF or SIGTERM.
    """
    configure_logging(logging.INFO)
    hub_path = os.environ.get("CHRISTINA_HUB_PATH")
    busy_timeout_raw = os.environ.get("CHRISTINA_BUSY_TIMEOUT_MS")
    retriever_limit_raw = os.environ.get("CHRISTINA_RETRIEVER_LIMIT")
    if not hub_path or not busy_timeout_raw or not retriever_limit_raw:
        logger.error("CHRISTINA_HUB_PATH, CHRISTINA_BUSY_TIMEOUT_MS and CHRISTINA_RETRIEVER_LIMIT are required")
        return 2
    busy_timeout_ms = int(busy_timeout_raw)
    retriever_limit = int(retriever_limit_raw)

    # D132: CHRISTINA_EVAL_ARM=B is the A/B eval harness's arm B mode. Any other value exits 2 (fail-closed,
    # the boundary_swap precedent); "B" requires four more harness-minted values, opens a
    # kind='eval' run under the driver's own id, and never binds ask_hub even if a full Settings
    # env is present (D132 ruling 7) - a stray ANTHROPIC_API_KEY cannot make arm B answer with it.
    eval_arm_env = os.environ.get("CHRISTINA_EVAL_ARM")
    eval_arm_b = False
    eval_run_id: str = ""
    eval_target: str = ""
    eval_parent_run_id: str = ""
    eval_config_version: str = ""
    if eval_arm_env is not None:
        if eval_arm_env != "B":
            logger.error("CHRISTINA_EVAL_ARM=%r is not a serve-recognised value", eval_arm_env)
            return 2
        eval_arm_b = True
        eval_run_id = os.environ.get("CHRISTINA_RUN_ID") or ""
        eval_target = os.environ.get("CHRISTINA_EVAL_TARGET") or ""
        eval_parent_run_id = os.environ.get("CHRISTINA_PARENT_RUN_ID") or ""
        eval_config_version = os.environ.get("CHRISTINA_CONFIG_VERSION") or ""
        if not eval_run_id or not eval_target or not eval_parent_run_id or not eval_config_version:
            logger.error(
                "CHRISTINA_EVAL_ARM=B requires CHRISTINA_RUN_ID, CHRISTINA_EVAL_TARGET, "
                "CHRISTINA_PARENT_RUN_ID and CHRISTINA_CONFIG_VERSION"
            )
            return 2

    # D107: serve attempts Settings.from_env() once at boot; on a missing variable it serves the
    # granular tools and hub_status and refuses ask_hub by name, rather than crashing keyless.
    consult_settings: Settings | None = None
    consult_missing: list[str] = []
    if eval_arm_b:
        consult_missing = ["eval_arm=B: ask_hub is never bound on an arm B session (D132)"]
    else:
        try:
            consult_settings = Settings.from_env()
        except ValueError as exc:
            consult_missing = [name.strip() for name in str(exc).partition(":")[2].split(",") if name.strip()]
            logger.info("ask_hub unavailable: %s", exc)

    # P9 Gap ruling 1: read by name, as the hub path is. Without it `Settings.from_env` above has
    # already refused ask_hub naming it, and hub_status still answers.
    process_max_usd_raw = os.environ.get("CHRISTINA_PROCESS_MAX_USD")
    # The 0.0 is never charged: SESSION_BUDGET trips on max_steps=0 before any process charge.
    process = spend_ceiling(float(process_max_usd_raw)) if process_max_usd_raw else SpendCeiling(0.0)

    ready = readiness(os.environ)
    conn = None
    # CHRISTINA_HUB_ROLE is read by readiness by name; a missing or wrong role lands here, never an exit.
    if ready.hub.exists and ready.hub.matches and ready.hub.role_matches:
        conn = connect(Path(hub_path), busy_timeout_ms=busy_timeout_ms)
    else:
        logger.error(
            "hub not ready (%s, user_version %s, expected %d): serving hub_status only; "
            "spine tools answer hub_unavailable", ready.hub.error or "version mismatch",
            ready.hub.user_version, ready.hub.expected,
        )

    run_id = eval_run_id if eval_arm_b else new_run_id()
    executor = Executor(
        run_id=run_id, providers={}, ledger=BudgetLedger(SESSION_BUDGET, process=process),
        schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS) | dict(CONSULT_SCHEMAS),
        hub_conn=conn, retriever=Fts5Retriever(conn) if conn is not None else None,
        retriever_limit=retriever_limit,
        status_probe=lambda: dataclasses.asdict(readiness(os.environ)),
    )
    consult_deps = ConsultDeps(
        settings=consult_settings, missing=consult_missing, conn=conn,
        session_run_id=run_id, code_rev=code_rev(),
    )
    executor.consult_handler = lambda args: run_ask_hub(args, consult_deps)

    with scope(run_id=run_id):
        if conn is not None:
            hub = conn
            if eval_arm_b and get_run(hub, run_id) is not None:
                logger.error("run %s already exists: a harness-minted id must be unused", run_id)
                conn.close()
                return 2
            if eval_arm_b:
                start_run(
                    hub, run_id=run_id, kind="eval", target=eval_target,
                    config_version=eval_config_version, prompt_set_version=prompt_set_version("armb"),
                    code_rev=code_rev(), retriever="fts5", eval_arm="B",
                    parent_run_id=eval_parent_run_id,
                )
            else:
                start_run(
                    hub, run_id=run_id, kind="session", target="mcp.stdio",
                    # No Settings is loaded (D101). The session's only answer-affecting knob is the hit
                    # count (D103), stamped literally rather than as a hash over config it never read.
                    config_version=f"retriever_limit={retriever_limit}", prompt_set_version="n/a",
                    code_rev=code_rev(), retriever="fts5",
                )

            def persist_step(row: RunStep) -> None:
                append_steps(hub, [row])

            executor.on_step = persist_step
        status = "running"
        terminated: list[int] = []

        def close_session(final_status: str) -> None:
            if conn is not None:
                finish_run(conn, run_id, status=final_status, totals=totals_from_steps(executor.steps), partial=False)
                set_issued_ids(conn, run_id, dump_issued_ids(executor.issued_ids))

        def exit_on_signal(signum: int) -> None:
            # Runs as a loop callback, between task steps, so no hub statement is in flight. The
            # SDK's stdin reader thread cannot be cancelled while the client holds the pipe open,
            # so the run is closed here and the process exits hard (P2-F4, P8 serve spin).
            terminated.append(signum)
            try:
                close_session("completed")
                if conn is not None:
                    conn.close()
            except Exception:
                logger.exception("serve: closing the session run on signal failed")
            finally:
                logging.shutdown()
                os._exit(0)

        def on_signal_before_loop(signum: int, frame: object) -> None:
            terminated.append(signum)
            raise SystemExit(0)

        async def serve_until_signal() -> None:
            loop = asyncio.get_running_loop()
            for signum in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(signum, exit_on_signal, signum)
            await mcp_serve(executor)

        # Claude Code ends a stdio server with SIGTERM, not always a clean EOF (P2-F4). Before the
        # loop runs, a plain handler raising SystemExit is safe; once it runs, the loop's handler
        # replaces it, since SystemExit raised inside a task step is swallowed into the SDK task
        # group's cancellation and waits forever on the stdin reader.
        signal.signal(signal.SIGTERM, on_signal_before_loop)
        signal.signal(signal.SIGINT, on_signal_before_loop)
        try:
            asyncio.run(serve_until_signal())
            status = "completed"
        except Exception:
            logger.exception("serve failed")
            status = "failed"
        finally:
            # `asyncio.run` closing the loop resets SIGTERM/SIGINT to their defaults, so a signal
            # during `close_session` would kill the process mid-write; defer it to the exit below.
            signal.signal(signal.SIGTERM, lambda signum, frame: terminated.append(signum))
            signal.signal(signal.SIGINT, lambda signum, frame: terminated.append(signum))
            if terminated and status == "running":
                status = "completed"
            close_session(status)
            if terminated:
                if conn is not None:
                    conn.close()
                logging.shutdown()
                os._exit(0)

    if conn is not None:
        conn.close()
    return 0 if status != "failed" else 1


def _stdin_is_terminal() -> bool:
    return sys.stdin.isatty()


def approve(args: argparse.Namespace, *, is_terminal: Callable[[], bool] = _stdin_is_terminal) -> int:
    """`christina approve <run_id>` (D115, D117, D118): on a terminal only, y/n per checkpointed
    target, one resume. There is deliberately no target flag and no non-interactive form: the
    approved set is typed by the operator, never composed by a model. `is_terminal` is bound by code
    only (V2-K22): `main` never passes it."""
    configure_logging(logging.INFO)
    if not is_terminal():
        logger.error("approve needs a terminal")
        return 2
    settings = Settings.from_env()
    conn = open_hub(settings.hub_path, busy_timeout_ms=settings.busy_timeout_ms, role=settings.hub_role)
    try:
        return _approve(conn, settings, args.run_id)
    finally:
        conn.close()


def _approve(conn: sqlite3.Connection, settings: Settings, run_id: str) -> int:
    resume_id = new_run_id()
    budget = TrajectoryBudget(
        max_steps=settings.consult_max_steps, max_wall_s=settings.consult_max_wall_s,
        max_tokens=settings.consult_max_tokens, max_usd=settings.consult_budget_usd(),
    )
    wiring = build_wiring(
        run_id=resume_id, provider=settings.provider, tier_cheap_model=settings.tier_cheap_model,
        tier_deep_model=settings.tier_deep_model, base_url=settings.provider_base_url,
        tier_cheap_authority_role=settings.tier_cheap_authority_role,
        tier_deep_authority_role=settings.tier_deep_authority_role,
        api_key=settings.api_key.get_secret_value(), user_agent=settings.user_agent,
        rate_card_path=settings.rate_card_path, dry_run=False, budget=budget,
        rpd_cheap=settings.rpd_cheap, rpd_deep=settings.rpd_deep, process_max_usd=settings.process_max_usd,
        paper_lookup=settings.paper_lookup, lookup_engine=settings.lookup_engine,
        lookup_rpd_openalex=settings.lookup_rpd_openalex, lookup_rpd_arxiv=settings.lookup_rpd_arxiv,
        lookup_results_per_query=settings.lookup_results_per_query,
    )
    executor = wiring.executor
    log_dir = Path(settings.hub_path).parent / "spawn-logs"
    executor.spawn = SpawnConfig(
        max_steps=settings.ingest_max_steps, max_wall_s=settings.ingest_max_wall_s,
        max_tokens=settings.ingest_max_tokens, max_usd=settings.ingest_spawn_budget_usd(),
        log_dir=log_dir, launcher=launch_detached,
    )

    # D117's order, with the executor built first so only the graph runs after the CAS. Every
    # refusal before the resume writes no run row.
    row = get_run(conn, run_id)
    if row is None:
        logger.error("no_such_run: %s", run_id)
        return 2
    if row["kind"] != "consult" or row["status"] != "suspended":
        logger.error("nothing_pending: %s is %s/%s", run_id, row["kind"], row["status"])
        return 2
    # D213: a suspended consult is rebuilt only by its own mode's row; none other restores it.
    mode = row["consult_mode"]
    if mode not in MODES:
        logger.error("nothing_pending: %s has consult_mode %r, which this code cannot rebuild", run_id, mode)
        return 2
    missing = mode_unbindable(settings, mode)
    if missing:
        logger.error("mode_unavailable: %s needs mode=%r, which needs %s", run_id, mode, ", ".join(missing))
        return 2
    plan_driven = MODES[mode]["plan_driven"]
    budget = consult_budget(settings, mode)
    bind_retriever(
        executor, conn=conn, retriever=MODES[mode]["retriever"],
        embed_model=settings.embed_model, embed_base_url=settings.embed_base_url,
        embed_api_key=settings.embed_api_key.get_secret_value() if settings.embed_api_key else None,
        embed_routing=settings.embed_routing, embed_rpd=settings.embed_rpd,
        rrf_k=settings.rrf_k, hybrid_pool=settings.hybrid_pool,
        rate_card_path=settings.rate_card_path, user_agent=settings.user_agent,
    )
    assert executor.retriever is not None
    hub_ids: frozenset[str] = frozenset()
    if settings.paper_lookup == "on":
        try:
            hub_ids = hub_arxiv_ids(conn, Path(settings.hub_path).parent / "aliases.json")
        except AliasError as exc:
            logger.error("aliases_malformed: %s", exc)
            return 2
    if not set_run_status(conn, run_id, "approving", expect="suspended"):
        logger.error("nothing_pending: %s was taken by another approval", run_id)
        return 2

    try:
        state = asyncio.run(
            _with_consult_graph(settings, executor, plan_driven, lambda app: pending_state(app, run_id))
        )
    except Exception:
        # D118: a checkpoint the current graph cannot restore is refused, not repaired.
        logger.exception("nothing_pending: the checkpoint of %s cannot be restored by this code", run_id)
        set_run_status(conn, run_id, "suspended")
        return 2
    if state is None:
        logger.error("nothing_pending: no interrupt on thread %s", run_id)
        set_run_status(conn, run_id, "rejected")
        return 2

    status = "failed"
    spawned: list[str] = []
    approved: list[str] = []
    with scope(run_id=resume_id):
        # D196 (a): the resume run starts before the prompt, so approve-time lookups and enrichment
        # leave rows even when the operator aborts.
        start_run(
            conn, run_id=resume_id, kind="consult", target=row["target"],
            config_version=mode_config_version(settings, mode), prompt_set_version=prompt_set_version("consult"),
            code_rev=code_rev(), rate_card=wiring.rate_card, retriever=executor.retriever.name, resumed_from=run_id,
            consult_mode=mode,
        )

        def persist_step(step: RunStep) -> None:
            append_steps(conn, [step])

        executor.on_step = persist_step
        proposals = list(state.get("proposals") or [])
        if "candidates" not in state:
            print(f"\n{len(proposals)} proposal(s) from a consult made before lookup existed (D195):")
            for proposal in proposals:
                print(f"  title (model, untrusted): {safe_display(proposal.get('title') or '', TITLE_MAX)}")
                print("    not fetchable: not verified by lookup")
            finish_run(conn, resume_id, status="rejected", totals=totals_from_steps(executor.steps), partial=False,
                       output_json=json.dumps({"not_verified_by_lookup": True}))
            set_run_status(conn, run_id, "rejected")
            return 0

        # D195 (ii): only the code-written lookup results, never `proposals`, never `run.issued_ids`.
        executor.issued_ids["arxiv"] = {c["arxiv_id"] for c in state["candidates"]}
        loop = _ApproveLoop(
            executor, budget=budget, ceiling=spend_ceiling(settings.process_max_usd),
            hub_ids=hub_ids, state=state,
        )
        try:
            approved = loop.run()
        except (EOFError, KeyboardInterrupt):
            finish_run(conn, resume_id, status="rejected", totals=totals_from_steps(executor.steps), partial=False,
                       output_json=json.dumps(loop.log | {"aborted": True}))
            set_run_status(conn, run_id, "suspended")
            print("\naborted before resuming: nothing approved, the consult is still suspended")
            return 1
        executor.approved_targets = frozenset(approved)
        # The wall clock starts at the resume, not while the operator was reading.
        executor.ledger = BudgetLedger(budget, process=spend_ceiling(settings.process_max_usd))
        try:
            spawned = asyncio.run(
                _with_consult_graph(
                    settings, executor, plan_driven, lambda app: resume_consult(app, run_id, approved),
                )
            )
            status = "completed"
        except Exception:
            # The consult row stays `approving`: a crash after the CAS is reset by hand (D117).
            logger.exception("resume of %s failed", run_id)
        finally:
            finish_run(conn, resume_id, status=status, totals=totals_from_steps(executor.steps), partial=False,
                       output_json=json.dumps(loop.log))
    if status == "failed":
        return 1

    set_run_status(conn, run_id, "completed" if approved else "rejected")
    print(f"\nresume run {resume_id}: {len(approved)} approved, {len(spawned)} ingest(s) started")
    for child in spawned:
        print(f"  ingest run {child}  log {log_dir / f'{child}.log'}")
    return 0


async def _with_consult_graph(settings: Settings, executor: Executor, plan_driven: bool, use: Any) -> Any:
    async with AsyncSqliteSaver.from_conn_string(settings.checkpoint_path) as saver:
        # A resume starts at `approve`; `discover` never runs here, so no hub id set is read for it.
        app = build_graph(
            executor, checkpointer=saver, plan_driven=plan_driven, hub_arxiv_ids=frozenset(), **graph_knobs(settings),
        )
        return await use(app)


#: D188: display ceilings for untrusted text on the operator's terminal (P9 Gap 12, plan-stage values).
TITLE_MAX = 300
LOCATOR_MAX = 80
SPAN_MAX = 4000
REASON_MAX = 1000
GUTTER = "    | "


def safe_display(text: str, max_len: int, *, gutter: str | None = None) -> str:
    """Escapes every non-printable (C0/C1, ESC, bidi, zero-width) as \\uXXXX (D188). Without `gutter`
    the result is one line (\\n escaped too); with it, \\n is kept and every line starts with
    `gutter`, so untrusted text cannot print a line that looks like the CLI's own labels."""
    out = "".join(
        c if (gutter is not None and c == "\n") or c.isprintable() else f"\\u{ord(c):04x}" for c in text
    )
    if len(out) > max_len:
        out = f"{out[:max_len]}[... +{len(out) - max_len} chars]"
    return out if gutter is None else gutter + out.replace("\n", "\n" + gutter)


def _ask(
    proposals: list[dict[str, Any]], describe: Callable[[dict[str, Any]], list[str]] | None = None,
) -> list[str]:
    """y/n per fetchable proposal, over the checkpointed list only (D115). Untrusted text is printed
    through single-line `safe_display`, so it can neither rewrite the terminal nor forge a line; each
    field names its source (D196 (ii)). `describe` adds approve-time lines (enrichment) per proposal."""
    print(f"\n{len(proposals)} proposal(s). Titles, authors and abstracts are author text, reasons model "
          "text: quoted, untrusted.")
    approved: list[str] = []
    for i, proposal in enumerate(proposals, start=1):
        arxiv_id = proposal.get("arxiv_id")
        source = "arxiv" if proposal.get("arxiv_title") else "model"
        print(f"\n[{i}] title (untrusted): {safe_display(proposal['title'], TITLE_MAX)}  [{source}]")
        print(f"    why   (untrusted): {safe_display(proposal['why'], REASON_MAX)}  [model]")
        if not arxiv_id or not is_arxiv_target(arxiv_id):
            print("    not fetchable: no arXiv id")
            continue
        if proposal.get("authors"):
            print(f"    authors (untrusted): {safe_display('; '.join(proposal['authors']), REASON_MAX)}  [arxiv]")
        if proposal.get("published"):
            print(f"    published: {safe_display(proposal['published'], LOCATOR_MAX)}  [arxiv]")
        if proposal.get("query"):
            print(f"    found by query (untrusted): {safe_display(proposal['query'], LOCATOR_MAX * 2)}  [model]")
        for line in describe(proposal) if describe is not None else []:
            print(line)
        print(f"    target: arxiv:{arxiv_id}  https://arxiv.org/abs/{arxiv_id}")
        if _yes(f"    fetch and ingest arxiv:{arxiv_id}? [y/n] "):
            approved.append(arxiv_id)
    return approved


APPROVE_KEYS = "    [a] all candidates  [n] next page  [q] new query  [s] sort by citations  [c<k>|f<k>] pick  [d] done: "


class _ApproveLoop:
    """The approve loop (D196 (iv), D195 (v)): the shortlist with enrichment, then `a`/`n`/`q`/`s` over
    the same lookup client on node `approve.lookup`. A pick among the checkpointed candidates (`c<k>`)
    is approved and spawned by the resume; a pick among approve-time finds (`f<k>`) is printed as a
    `christina ingest` command, never spawned. `log` is the resume run's `output_json` (D201 (iv))."""

    def __init__(
        self, executor: Executor, *, budget: TrajectoryBudget, ceiling: SpendCeiling, hub_ids: frozenset[str],
        state: dict[str, Any],
    ) -> None:
        self.executor, self.budget, self.ceiling, self.hub_ids = executor, budget, ceiling, hub_ids
        self.proposals: list[dict[str, Any]] = list(state.get("proposals") or [])
        self.candidates: list[dict[str, Any]] = list(state["candidates"])
        self.lookups: list[dict[str, Any]] = list(state.get("lookups") or [])
        self.finds: list[dict[str, Any]] = []
        answered = next((lk for lk in self.lookups if lk.get("engine")), None)
        #: The list `n`/`s` act on: the last answered query, pinned to the engine that answered (P4).
        self.current: dict[str, Any] | None = (
            {"query": answered["query"], "engine": answered["engine"], "page": 1, "sort": None} if answered else None
        )
        self.approved: list[str] = []
        self.log: dict[str, Any] = {
            "shortlist": [p["arxiv_id"] for p in self.proposals], "candidates_seen": [], "operator_picks": [],
            "operator_finds": [], "actions": [],
        }

    def run(self) -> list[str]:
        self._seen(p["arxiv_id"] for p in self.proposals)
        self.approved = _ask(self.proposals, self._enrich)
        self.log["operator_picks"] += self.approved
        if self.lookups:
            print("\nThe consult's queries (model text, untrusted):")
            for k, lk in enumerate(self.lookups, start=1):
                outcome = f"{lk['found']} found on {lk['engine']}" if lk.get("engine") else f"failed: {lk.get('error')}"
                print(f"  {k}. {safe_display(lk['query'], LOCATOR_MAX * 2)}  ({safe_display(outcome, REASON_MAX)})")
        print(f"\n{len(self.candidates)} checkpointed candidate(s); `a` lists them.")
        while True:
            key = input(APPROVE_KEYS).strip().lower()
            if key == "d":
                return self.approved
            if key == "a":
                self._list_all()
            elif key == "n":
                self._next_page()
            elif key == "q":
                self._query()
            elif key == "s":
                self._sort()
            elif key[:1] in ("c", "f") and key[1:].isdigit():
                self._pick(key[0], int(key[1:]))

    def _call(self, tool: str, args: dict[str, Any]) -> Any:
        # Operator reading time is never charged (P3-F7): each operator-initiated call gets a fresh
        # ledger under the consult's ceilings and the process ceiling.
        self.executor.ledger = BudgetLedger(self.budget, process=self.ceiling)
        return asyncio.run(self.executor.call("approve.lookup", tool, args))

    def _seen(self, ids: Any) -> None:
        for arxiv_id in ids:
            if arxiv_id not in self.log["candidates_seen"]:
                self.log["candidates_seen"].append(arxiv_id)

    def _enrich(self, proposal: dict[str, Any]) -> list[str]:
        """D196, D207: keyed by the id and the checkpointed candidate's own title, never typed text."""
        record = next((c for c in self.candidates if c["arxiv_id"] == proposal["arxiv_id"]), None)
        if record is None:
            return ["    enrichment unavailable (not a checkpointed candidate)"]
        try:
            found = self._call("paper.enrich", {"arxiv_id": record["arxiv_id"], "title": record["title"]})
        except Denied as exc:
            return [f"    enrichment unavailable ({safe_display(exc.decision.decision, REASON_MAX)})"]
        except CallFailed as exc:
            return [f"    enrichment unavailable ({safe_display(str(exc).split(':', 1)[0], LOCATOR_MAX)})"]
        lines = [f"    cited by: {found['cited_by_count']}  fwci: {found['fwci']}  [openalex]"]
        if found["institutions"]:
            names = safe_display("; ".join(found["institutions"]), REASON_MAX)
            lines.append(f"    institutions (untrusted): {names}  [openalex]")
        if found["is_retracted"]:
            lines.append("    RETRACTED  [openalex]")
        return lines

    def _show(self, label: str, c: dict[str, Any]) -> None:
        print(f"  {label}  title (untrusted): {safe_display(c['title'], TITLE_MAX)}  [arxiv]")
        authors = safe_display("; ".join(c.get("authors") or []), REASON_MAX)
        print(f"      authors (untrusted): {authors}  published: {safe_display(c.get('published') or '', LOCATOR_MAX)}  [arxiv]")

    def _list_all(self) -> None:
        """No network: the checkpointed candidates only."""
        self.log["actions"].append({"key": "a"})
        for k, c in enumerate(self.candidates, start=1):
            self._show(f"c{k}", c)
        self._seen(c["arxiv_id"] for c in self.candidates)

    def _query(self) -> None:
        text = input("    query (3..120 printable ASCII), or a consult query's number: ").strip()
        source = "operator"
        if text.isdigit() and 1 <= int(text) <= len(self.lookups):
            text, source = self.lookups[int(text) - 1]["query"], "model"
        self._lookup("q", {"query": text}, source=source)

    def _next_page(self) -> None:
        if self.current is None:
            print("    no answered query to page: use q")
            return
        args = {"query": self.current["query"], "engine": self.current["engine"], "page": self.current["page"] + 1}
        if self.current["sort"] is not None:
            args["sort"] = self.current["sort"]
        self._lookup("n", args)

    def _sort(self) -> None:
        if self.current is None:
            print("    no answered query to sort: use q")
            return
        if self.current["engine"] != "openalex":
            print("    not available on this engine")
            return
        self._lookup("s", {"query": self.current["query"], "engine": "openalex", "sort": OPENALEX_SORT})

    def _lookup(self, key: str, args: dict[str, Any], *, source: str | None = None) -> None:
        action: dict[str, Any] = {"key": key} | args | ({"source": source} if source else {})
        self.log["actions"].append(action)
        try:
            result = self._call("paper.lookup", args)
        except Denied as exc:
            action["error"] = exc.decision.decision
            print(f"    lookup refused ({safe_display(exc.decision.decision, REASON_MAX)})")
            return
        except CallFailed as exc:
            action["error"] = str(exc).split(":", 1)[0]
            print(f"    lookup failed ({safe_display(action['error'], LOCATOR_MAX)})")
            return
        self.current = {
            "query": args["query"], "engine": result["engine"], "page": args.get("page", 1), "sort": args.get("sort"),
        }
        self.finds = [c for c in result["candidates"] if c["arxiv_id"] not in self.hub_ids]
        action |= {"engine": result["engine"], "found": len(result["candidates"]), "in_hub_dropped":
                   len(result["candidates"]) - len(self.finds)}
        print(f"    {len(self.finds)} result(s) on {result['engine']}"
              f"{' (failover)' if result['failover'] else ''}, {action['in_hub_dropped']} already in the hub:")
        for k, c in enumerate(self.finds, start=1):
            self._show(f"f{k}", c)
        self._seen(c["arxiv_id"] for c in self.finds)

    def _pick(self, kind: str, k: int) -> None:
        pool = self.candidates if kind == "c" else self.finds
        if not 1 <= k <= len(pool):
            print(f"    no {kind}{k}")
            return
        arxiv_id = pool[k - 1]["arxiv_id"]
        if any(c["arxiv_id"] == arxiv_id for c in self.candidates):
            if arxiv_id not in self.approved and _yes(f"    fetch and ingest arxiv:{arxiv_id}? [y/n] "):
                self.approved.append(arxiv_id)
                self.log["operator_picks"].append(arxiv_id)
            return
        # D195 (v): not in the checkpoint, so the resume cannot spawn it; the operator types it.
        print(f"    not a checkpointed candidate; to fetch it, run: christina ingest {safe_display(arxiv_id, LOCATOR_MAX)}")
        if arxiv_id not in self.log["operator_finds"]:
            self.log["operator_finds"].append(arxiv_id)
            self.log["operator_picks"].append(arxiv_id)


def _yes(prompt: str) -> bool:
    while True:
        answer = input(prompt).strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False


def review(args: argparse.Namespace, *, is_terminal: Callable[[], bool] = _stdin_is_terminal) -> int:
    """`christina review [paper_id] [--context N]` (D188): on a terminal only, release / drop / skip
    per open hold. Builds no provider and has no decision flag: the decision is typed by the operator."""
    configure_logging(logging.INFO)
    if not is_terminal():
        logger.error("review needs a terminal")
        return 2
    if args.context < 0:
        logger.error("--context must be >= 0")
        return 2
    settings = Settings.from_env()
    conn = open_hub(settings.hub_path, busy_timeout_ms=settings.busy_timeout_ms, role=settings.hub_role)
    try:
        return _review(conn, look_at=settings.look_at, paper_id=args.paper_id, context=args.context)
    finally:
        conn.close()


_DECISIONS = {"r": "release", "d": "drop", "s": None}


def _review(conn: sqlite3.Connection, *, look_at: float, paper_id: int | None, context: int) -> int:
    where, params = ("AND paper_id = ?", (paper_id,)) if paper_id is not None else ("", ())
    holds = conn.execute(
        f"SELECT id, paper_id, reason, created_at FROM paper_hold WHERE decision IS NULL {where} ORDER BY id", params,
    ).fetchall()
    if not holds:
        print("no open holds" if paper_id is None else f"no open hold for paper {paper_id}")
        return 0 if paper_id is None else 2
    print(f"{len(holds)} open hold(s). Title, locator and span text are paper content: untrusted.")
    for hold in holds:
        shown = _show_hold(conn, hold, look_at=look_at, context=context)
        try:
            decision = _choose("    [r]elease / [d]rop / [s]kip? ")
        except (EOFError, KeyboardInterrupt):
            print("\naborted: this hold and the rest stay open")
            return 1
        if decision is None:
            continue
        cur = conn.execute(
            "UPDATE paper_hold SET decision = ?, decided_at = ?, decided_by = ?, spans_shown = ? "
            "WHERE id = ? AND decision IS NULL",
            (decision, datetime.now(UTC).isoformat(timespec="seconds"), getpass.getuser(), json.dumps(shown), hold["id"]),
        )
        conn.commit()
        print(f"    {decision}: written" if cur.rowcount else "    decided elsewhere: nothing written")
    return 0


def _show_hold(conn: sqlite3.Connection, hold: sqlite3.Row, *, look_at: float, context: int) -> list[int]:
    """Print one hold's flagged spans (any verdict but pass, or a Jev p >= look_at) and `context`
    neighbours each side in document order; return every span id shown."""
    paper = conn.execute("SELECT title FROM paper WHERE id = ?", (hold["paper_id"],)).fetchone()
    title = safe_display(paper["title"], TITLE_MAX) if paper is not None else "(paper no longer in the hub)"
    print(f"\npaper {hold['paper_id']}  held: {hold['reason']}  since {hold['created_at']}")
    print(f"  title (untrusted): {title}")
    spans = conn.execute(
        "SELECT id, locator, text FROM span WHERE paper_id = ? ORDER BY char_start, id", (hold["paper_id"],),
    ).fetchall()
    stages: dict[int, list[sqlite3.Row]] = {}
    for row in conn.execute(
        "SELECT ss.span_id, ss.stage, ss.p, ss.outcome FROM span_screen ss JOIN span s ON s.id = ss.span_id "
        "WHERE s.paper_id = ? ORDER BY ss.stage",
        (hold["paper_id"],),
    ):
        stages.setdefault(row["span_id"], []).append(row)
    flagged = {
        i for i, span in enumerate(spans)
        if any(r["outcome"] in ("flag", "invalid", "blocked") or (r["p"] is not None and r["p"] >= look_at)
               for r in stages.get(span["id"], []))
    }
    nearby = {j for i in flagged for j in range(i - context, i + context + 1) if 0 <= j < len(spans)}
    for i in sorted(nearby):
        span = spans[i]
        mark = "flagged" if i in flagged else "context"
        print(f"\n  [{mark}] span {span['id']}  {safe_display(span['locator'], LOCATOR_MAX)}")
        if i in flagged:
            trail = "  ".join(
                f"{r['stage']}: {r['outcome']}" + ("" if r["p"] is None else f" p={r['p']:.2f}")
                for r in stages[span["id"]]
            )
            print(f"    {trail}")
        print(safe_display(span["text"], SPAN_MAX, gutter=GUTTER))
    return [spans[i]["id"] for i in sorted(nearby)]


def _choose(prompt: str) -> str | None:
    while True:
        answer = input(prompt).strip().lower()[:1]
        if answer in _DECISIONS:
            return _DECISIONS[answer]


def ask(args: argparse.Namespace) -> int:
    """`christina ask "<question>"`: one consult through `ask_hub`'s own handler, response printed as
    JSON (control characters in model text arrive escaped). No session run; `--eval-arm` is stamped
    on `run.eval_arm` only (D132). `--mode` picks a production mode (D211; absent, the configured
    default); `--graph` instead selects an eval arm (D171), bypassing `MODES`. A suspended consult
    prints its `approval.command`, never runs it."""
    configure_logging(logging.INFO)
    if args.mode is not None and args.eval_arm is not None:
        logger.error("--mode is a production consult; --eval-arm labels an eval one (D213)")
        return 2
    settings = Settings.from_env()
    conn = open_hub(settings.hub_path, busy_timeout_ms=settings.busy_timeout_ms, role=settings.hub_role)
    deps = ConsultDeps(settings=settings, missing=[], conn=conn, session_run_id=None, code_rev=code_rev())
    production = args.graph is None and args.eval_arm is None
    try:
        response = asyncio.run(
            run_ask_hub({"question": args.question, "mode": args.mode}, deps) if production else run_ask_hub(
                {"question": args.question}, deps, eval_arm=args.eval_arm,
                single_pass=args.graph == "single_pass", plan_driven=args.graph == "plan_driven",
            )
        )
    except CallFailed as exc:
        logger.error("consult failed: %s", exc)
        return 1
    finally:
        conn.close()
    print(json.dumps(response, indent=2))
    return 0


def status(args: argparse.Namespace) -> int:
    """`christina status` - the readiness record `hub_status` returns, as JSON (D15, D101). Reads the
    environment by name; creates, writes and migrates nothing."""
    print(json.dumps(dataclasses.asdict(readiness(os.environ)), indent=2))
    return 0


def audit(args: argparse.Namespace) -> int:
    """`christina audit <paper_id>` (D126): print the mechanical audit for a paper already in the
    hub, on demand (e.g. unfamiliar provenance). Read-only on the hub; `new_entities` is therefore
    always the heuristic basis (only `persist`'s own transaction has the exact count)."""
    configure_logging(logging.INFO)
    hub_path = os.environ.get("CHRISTINA_HUB_PATH")
    hub_role_env = os.environ.get("CHRISTINA_HUB_ROLE")
    busy_timeout_raw = os.environ.get("CHRISTINA_BUSY_TIMEOUT_MS")
    if not hub_path or not hub_role_env or not busy_timeout_raw:
        logger.error("CHRISTINA_HUB_PATH, CHRISTINA_HUB_ROLE and CHRISTINA_BUSY_TIMEOUT_MS are required")
        return 2
    conn = connect(Path(hub_path), busy_timeout_ms=int(busy_timeout_raw), read_only=True)
    try:
        check_hub(conn, hub_role_env)
    except HubRoleError as exc:
        logger.error("%s: %s", hub_path, exc)
        conn.close()
        return 2
    row = conn.execute("SELECT id FROM paper WHERE id = ?", (args.paper_id,)).fetchone()
    if row is None:
        logger.error("no paper %s in %s", args.paper_id, hub_path)
        conn.close()
        return 2
    report = audit_paper(conn, args.paper_id)
    conn.close()
    print(json.dumps(report, indent=2))
    return 0


def migrate(args: argparse.Namespace) -> int:
    """`christina migrate <backup-path>` (D101 item 4, D178): the only migrator and the only tagger
    of an untagged file. `.backup` first, always; a tag that differs from `CHRISTINA_HUB_ROLE` is
    refused before anything is written."""
    configure_logging(logging.INFO)
    hub_path = os.environ.get("CHRISTINA_HUB_PATH")
    role = os.environ.get("CHRISTINA_HUB_ROLE")
    busy_timeout_raw = os.environ.get("CHRISTINA_BUSY_TIMEOUT_MS")
    if not hub_path or not role or not busy_timeout_raw:
        logger.error("CHRISTINA_HUB_PATH, CHRISTINA_HUB_ROLE and CHRISTINA_BUSY_TIMEOUT_MS are required")
        return 2
    if role not in APPLICATION_IDS:
        logger.error("CHRISTINA_HUB_ROLE=%r is not one of %s", role, sorted(APPLICATION_IDS))
        return 2
    src_path = Path(hub_path)
    if not src_path.exists():
        logger.error("no hub at %s", src_path)
        return 2

    before_conn = sqlite3.connect(src_path)
    before = user_version(before_conn)
    try:
        tag = hub_role(before_conn)
    except HubRoleError as exc:
        logger.error("%s: %s", src_path, exc)
        before_conn.close()
        return 2
    if tag is not None and tag != role:
        logger.error("hub is tagged %r, CHRISTINA_HUB_ROLE is %r: refusing to migrate", tag, role)
        before_conn.close()
        return 2
    old_id = int(before_conn.execute("PRAGMA application_id").fetchone()[0])
    backup_conn = sqlite3.connect(args.backup_path)
    with backup_conn:
        before_conn.backup(backup_conn)
    backup_conn.close()
    before_conn.close()
    print(f"backup written to {args.backup_path}")

    conn = connect(src_path, busy_timeout_ms=int(busy_timeout_raw))
    hub_db.migrate(conn)
    if tag is None:
        conn.execute(f"PRAGMA application_id = {APPLICATION_IDS[role]}")
    new_id = int(conn.execute("PRAGMA application_id").fetchone()[0])
    after = user_version(conn)
    run_n = conn.execute("SELECT count(*) AS n FROM run").fetchone()["n"]
    step_n = conn.execute("SELECT count(*) AS n FROM run_step").fetchone()["n"]
    conn.close()
    print(f"user_version: {before} -> {after}")
    print(f"application_id: {old_id:#010x} -> {new_id:#010x} ({role})")
    print(f"run rows: {run_n}   run_step rows: {step_n}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="christina")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("ingest", help="ingest one local paper")
    run.add_argument("target", help="a local file path, or an arXiv id (2401.12345, cs/0101027)")
    run.add_argument("--replace", action="store_true", help="delete and re-ingest a paper already in the hub")
    run.add_argument("--dry-run", action="store_true", help="fake adapter: no network, no spend")
    run.add_argument("--from-cache", action="store_true",
                     help="arXiv target only: ingest data/arxiv/<id>.html (else .pdf), no fetch, source stays 'arxiv'")
    run.add_argument("--no-embed", action="store_true",
                     help="skip the ingest-time embedding of this paper's rows (D217)")
    run.add_argument("--skip-consolidate", action="store_true",
                     help="extract only: no digest or merge calls, no findings (D86)")
    run.add_argument("--resume", metavar="RUN_ID", default=None,
                     help="resume RUN_ID's checkpoint as a new run; extracted sections are not re-paid for")
    run.add_argument("--max-steps", type=int, required=True)
    run.add_argument("--max-wall-s", type=float, required=True)
    run.add_argument("--max-tokens", type=int, required=True)
    run.add_argument("--max-usd", type=float, default=None)
    # Set only by a consult's `spawn` (D116), hence absent from --help.
    run.add_argument("--parent-run", metavar="RUN_ID", default=None, help=argparse.SUPPRESS)
    run.add_argument("--run-id", metavar="RUN_ID", default=None, help=argparse.SUPPRESS)
    run.set_defaults(func=ingest)

    cons = sub.add_parser("consolidate", help="enter the ingest graph at consolidate for one persisted paper")
    cons.add_argument("paper_id", type=int)
    cons.add_argument("--kind", choices=("ingest", "eval"), required=True)
    cons.add_argument("--dry-run", action="store_true", help="fake adapter: no network, no spend")
    cons.add_argument("--max-steps", type=int, required=True)
    cons.add_argument("--max-wall-s", type=float, required=True)
    cons.add_argument("--max-tokens", type=int, required=True)
    cons.add_argument("--max-usd", type=float, default=None)
    cons.set_defaults(func=consolidate)

    emb = sub.add_parser("embed", help="fill every embedding row missing or stale for Settings.embed_model (D158)")
    emb.add_argument("--max-steps", type=int, required=True)
    emb.add_argument("--max-wall-s", type=float, required=True)
    emb.add_argument("--max-tokens", type=int, required=True)
    emb.add_argument("--max-usd", type=float, default=None)
    emb.set_defaults(func=embed)

    apr = sub.add_parser("approve", help="on a terminal: review a suspended consult's proposals, y/n each")
    apr.add_argument("run_id")
    apr.set_defaults(func=approve)

    rev = sub.add_parser("review", help="on a terminal: release or drop each open hold (D188)")
    rev.add_argument("paper_id", type=int, nargs="?", default=None)
    rev.add_argument("--context", type=int, default=0, metavar="N", help="N neighbouring spans each side")
    rev.set_defaults(func=review)

    ask_p = sub.add_parser("ask", help="one consult over the hub, printed as JSON (spends model tokens)")
    ask_p.add_argument("question")
    ask_p.add_argument("--eval-arm", default=None, help="label stamped on run.eval_arm")
    picks = ask_p.add_mutually_exclusive_group()
    picks.add_argument("--mode", choices=tuple(MODES), default=None,
                       help="production consult mode (D211); default CHRISTINA_CONSULT_MODE")
    picks.add_argument(
        "--graph", choices=("loop", "single_pass", "plan_driven"), default=None,
        help="eval-only consult arm (D171), bypassing the mode table",
    )
    ask_p.set_defaults(func=ask)

    srv = sub.add_parser("serve",help="MCP server over stdio: granular read tools (D101)")
    srv.set_defaults(func=serve)

    sts = sub.add_parser("status", help="per-dependency readiness as JSON; never creates or migrates the hub")
    sts.set_defaults(func=status)

    adt = sub.add_parser("audit", help="print the mechanical post-ingest audit for a paper (D126), read-only")
    adt.add_argument("paper_id", type=int)
    adt.set_defaults(func=audit)

    mig = sub.add_parser("migrate", help="back up hub.db, then apply pending migrations")
    mig.add_argument("backup_path", help="where to write the .backup copy before migrating")
    mig.set_defaults(func=migrate)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
