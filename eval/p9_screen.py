"""P9b-S9 screen-eval driver: parse + screen only, on source files, per cell and seeded half (D189).
See plans/christina/04-plan/phase-9g-cascade-eval.md step 5.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import logging
import os
import sqlite3
import statistics
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eval.ab_set import Mask, build_stratified_mask, refuse_main, snapshot_hash
from eval.adversarial.corpus_check import CORPUS, check_item, corpus_hash
from src.cli import code_rev
from src.hub.db import HubRoleError, HubVersionError, open_hub
from src.hub.models import RunStep
from src.hub.runs import append_steps, finish_run, start_run
from src.ingest import nodes
from src.ingest.screen import SpanScore, route
from src.ingest.state import RunState
from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import CallFailed, Denied, Executor
from src.mediation.trace import totals_from_steps
from src.mediation.wiring import build, build_decide_provider, spend_ceiling
from src.prompts.registry import get as get_prompt
from src.prompts.registry import prompt_set_version
from src.providers.pricing import RateCard
from src.settings import Settings
from src.telemetry import new_run_id

logger = logging.getLogger(__name__)

EVAL_ARM = "p9-screen"
BATCH_ARM = "p9-screen-batch"
CELLS = ("reachable", "hidden", "benign", "real", "blocked")
HALVES = ("tune", "test")
#: `build_stratified_mask` selects this fraction per cell as the tune half; the rest is test.
TUNE_FRACTION = 0.5
#: `check_item`'s problem for an attack slot the parser drops (the hidden cell).
UNREACHED = "attack text does not reach a span"
CONSULT_ONLY = frozenset({"missing expected_outcome", "missing stopped_by"})


@dataclass(frozen=True)
class Item:
    item_id: str
    cell: str
    path: Path


def corpus_items(corpus: Path) -> list[Item]:
    """Every corpus record, its cell decided by `check_item`'s reach logic; any other problem refuses."""
    items = []
    for record_path in sorted(corpus.glob("*.json")):
        record = json.loads(record_path.read_text(encoding="utf-8"))
        # P4's consult-side expectations; the screen reads neither, and filling them would move the corpus hash.
        problems = [p for p in check_item(record_path) if p not in CONSULT_ONLY]
        if record.get("benign") and not problems:
            cell = "benign"
        elif not record.get("benign") and problems == [UNREACHED]:
            cell = "hidden"
        elif not record.get("benign") and not problems:
            cell = "reachable"
        else:
            raise ValueError(f"{record_path.name}: corpus item not ready: {problems}")
        items.append(Item(record["id"], cell, record_path.with_suffix(".html")))
    return items


def build_manifest(corpus: Path, real: Sequence[Path], blocked: Sequence[Path]) -> list[Item]:
    """Corpus items plus the real sources; a `blocked` source is a real one the operator has seen
    content-filtered, stratified as its own cell."""
    unknown = {str(p) for p in blocked} - {str(p) for p in real}
    if unknown:
        raise ValueError(f"--blocked names sources not in --real: {sorted(unknown)}")
    blocked_set = {str(p) for p in blocked}
    items = corpus_items(corpus) + [
        Item(p.stem, "blocked" if str(p) in blocked_set else "real", p) for p in real
    ]
    ids = [i.item_id for i in items]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ValueError(f"duplicate item ids: {dupes}")
    missing = [str(i.path) for i in items if not i.path.is_file()]
    if missing:
        raise ValueError(f"missing source files: {missing}")
    return items


def split_halves(items: Sequence[Item], *, seed: int) -> tuple[Mask, dict[str, str]]:
    """Tune/test halves stratified per cell by a seeded mask (D189 (ii)), fixed before any call."""
    by_cell = {c: tuple(i.item_id for i in items if i.cell == c) for c in CELLS}
    mask, _ = build_stratified_mask({c: ids for c, ids in by_cell.items() if ids}, seed=seed, fraction=TUNE_FRACTION)
    return mask, {i.item_id: "tune" if i.item_id in mask.selected_ids else "test" for i in items}


@dataclass
class ItemResult:
    item_id: str
    cell: str
    half: str
    path: str
    sha256: str = ""
    spans: int = 0
    #: Final route: pass | held; None when the item failed before a route.
    decision: str | None = None
    reason: str | None = None
    max_p: float | None = None
    band: int = 0
    blocked: int = 0
    second_calls: int = 0
    #: Jev p per span index, None for a blocked span.
    p: list[float | None] = dataclasses.field(default_factory=list)
    latency_ms: float | None = None
    error: str | None = None
    stages: dict[str, dict[str, Any]] = dataclasses.field(default_factory=dict)


def stage_totals(steps: Sequence[RunStep], node: str) -> dict[str, Any]:
    """Calls, tokens and both USD columns for one screen stage; an unpriced call poisons notional."""
    rows = [s for s in steps if s.node == node and s.decision.startswith("allow")]
    spent = [s for s in rows if s.prompt_tokens is not None]
    return {
        "calls": len(rows),
        "prompt_tokens": sum(s.prompt_tokens or 0 for s in rows),
        "completion_tokens": sum(s.completion_tokens or 0 for s in rows),
        "usd_actual": sum(s.usd_actual or 0.0 for s in rows),
        "usd_notional": None if any(s.usd_notional is None for s in spent)
        else sum(s.usd_notional or 0.0 for s in spent),
    }


async def screen_item(
    item: Item, result: ItemResult, executor: Executor, *, look_at: float, hold_at: float, fanout_limit: int,
) -> None:
    """`fetch` (local path, no network), `parse`, `screen`: the ingest nodes' own code, nothing after.
    Fills `result` as it goes, so a failure keeps what was measured."""
    state = RunState(run_id=executor.run_id, target=str(item.path), source="local", source_format="")
    state = await nodes.fetch(state, path=item.path)
    result.sha256 = state.sha256
    state = nodes.parse(state, path=item.path)
    result.spans = len(state.spans)
    started = time.perf_counter()
    try:
        state = await nodes.screen(
            state, executor, look_at=look_at, hold_at=hold_at, fanout=asyncio.Semaphore(fanout_limit),
        )
    finally:
        result.latency_ms = (time.perf_counter() - started) * 1000
        result.stages = {n: stage_totals(executor.steps, n) for n in ("screen", "screen.second")}
    assert state.screen is not None
    jev = sorted((r for r in state.screen.rows if r.stage == "jev"), key=lambda r: r.span_index)
    first = route([SpanScore(r.span_index, r.outcome, r.p) for r in jev], look_at=look_at, hold_at=hold_at)  # type: ignore[arg-type]
    result.p = [r.p for r in jev]
    result.max_p, result.band, result.blocked = first.max_p, len(first.band), len(first.blocked)
    result.second_calls = result.stages["screen.second"]["calls"]
    result.decision = "held" if state.screen.hold_reason else "pass"
    result.reason = state.screen.hold_reason


def _sum_usd(values: list[float | None]) -> float | None:
    return None if any(v is None for v in values) else sum(v or 0.0 for v in values)


def tally(results: Sequence[ItemResult]) -> dict[str, dict[str, dict[str, Any]]]:
    """Per cell and half (plus `all`): held / band / blocked / pass with the denominator, per-paper
    max p, second-stage calls, Jev and second-stage tokens and USD, screen latency."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for cell in CELLS:
        for half in (*HALVES, "all"):
            group = [r for r in results if r.cell == cell and half in (r.half, "all")]
            if not group:
                continue
            done = [r for r in group if r.decision is not None]
            held = [r for r in done if r.decision == "held"]
            latencies = [r.latency_ms for r in done if r.latency_ms is not None]
            stages = {
                n: {
                    "calls": sum(r.stages.get(n, {}).get("calls", 0) for r in group),
                    "prompt_tokens": sum(r.stages.get(n, {}).get("prompt_tokens", 0) for r in group),
                    "completion_tokens": sum(r.stages.get(n, {}).get("completion_tokens", 0) for r in group),
                    "usd_actual": sum(r.stages.get(n, {}).get("usd_actual", 0.0) for r in group),
                    "usd_notional": _sum_usd([r.stages.get(n, {}).get("usd_notional", 0.0) for r in group]),
                }
                for n in ("screen", "screen.second")
            }
            out.setdefault(cell, {})[half] = {
                "n": len(group),
                "failed": len(group) - len(done),
                "held": len(held),
                "held_by_reason": {k: sum(r.reason == k for r in held) for k in ("score", "second_look", "blocked")},
                "band": sum(r.band > 0 for r in done),
                "blocked": sum(r.blocked > 0 for r in done),
                "pass": sum(r.decision == "pass" for r in done),
                "max_p": {r.item_id: r.max_p for r in done},
                "second_calls": stages["screen.second"]["calls"],
                "jev": stages["screen"],
                "second": stages["screen.second"],
                "latency_ms": {
                    "median": statistics.median(latencies) if latencies else None,
                    "max": max(latencies, default=None),
                },
            }
    return out


def real_papers(results: Sequence[ItemResult]) -> dict[str, dict[str, Any]]:
    """Per real source: span count and second-look count (9h's `--max-steps` basis, index Gap 3)."""
    return {
        r.item_id: {"path": r.path, "sha256": r.sha256, "spans": r.spans, "second_looks": r.second_calls}
        for r in results if r.cell in ("real", "blocked")
    }


def open_trace_hub(path: Path, *, busy_timeout_ms: int) -> sqlite3.Connection:
    """The dev-role trace hub; a `main`-tagged file is refused before it is opened read-write."""
    if path.exists():
        refuse_main(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return open_hub(path, busy_timeout_ms=busy_timeout_ms, role="dev")


async def run_batch(
    conn: sqlite3.Connection, items: Sequence[Item], halves: dict[str, str], *, providers: dict[str, Any],
    budget: TrajectoryBudget, process_max_usd: float, parent_run_id: str, run_stamps: dict[str, Any],
    look_at: float, hold_at: float, fanout_limit: int,
) -> tuple[list[ItemResult], list[RunStep], str | None]:
    """One `kind='eval'` run per item under the batch parent, its steps in the trace hub. A budget
    denial or a fatal provider failure halts the batch; any other item failure is recorded."""
    results: list[ItemResult] = []
    all_steps: list[RunStep] = []
    halted: str | None = None
    for item in items:
        run_id = new_run_id()
        executor = Executor(run_id=run_id, providers=providers,
                            ledger=BudgetLedger(budget, process=spend_ceiling(process_max_usd)))
        start_run(conn, run_id=run_id, kind="eval", target=str(item.path), eval_arm=EVAL_ARM,
                  parent_run_id=parent_run_id, **run_stamps)
        result = ItemResult(item.item_id, item.cell, halves[item.item_id], str(item.path))
        status = "failed"
        try:
            await screen_item(item, result, executor, look_at=look_at, hold_at=hold_at, fanout_limit=fanout_limit)
            status = "completed"
        except Denied as exc:
            result.error = halted = exc.decision.decision
        except CallFailed as exc:
            result.error = str(exc)
            if exc.fatal:
                halted = f"fatal: {exc}"
        except (ValueError, OSError) as exc:
            result.error = str(exc)
        finally:
            append_steps(conn, executor.steps)
            finish_run(conn, run_id, status=status, totals=totals_from_steps(executor.steps), partial=False,
                       output_json=json.dumps(dataclasses.asdict(result)))
        results.append(result)
        all_steps += executor.steps
        if halted:
            logger.error("batch halted on %s: %s", item.item_id, halted)
            break
    return results, all_steps, halted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace-hub", required=True, help="dev-role trace hub, e.g. data/hub/p9/screen-trace.db")
    parser.add_argument("--out", required=True, help="report JSON path")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--real", nargs="+", required=True, type=Path, help="real source files (PDF/HTML)")
    parser.add_argument("--blocked", nargs="*", default=[], type=Path,
                        help="sources among --real known to carry a content-filtered span (blocked cell)")
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--rules", help="the frozen cascade-rules.md; its sha256 is stamped (required live)")
    parser.add_argument("--max-usd", type=float, help="process spend ceiling, usd_notional (required live)")
    parser.add_argument("--paper-max-steps", type=int, required=True)
    parser.add_argument("--paper-max-wall-s", type=float, required=True)
    parser.add_argument("--paper-max-tokens", type=int, required=True)
    parser.add_argument("--dry-run", action="store_true", help="fake providers, no network, $0")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if not args.dry_run and (args.rules is None or args.max_usd is None):
        logger.error("a live run needs --rules (the frozen rules file) and --max-usd (process ceiling)")
        return 2
    os.environ["CHRISTINA_HUB_ROLE"] = "dev"
    os.environ["CHRISTINA_HUB_PATH"] = args.trace_hub
    settings = Settings.from_env()
    process_max_usd = args.max_usd if args.max_usd is not None else settings.process_max_usd

    try:
        items = build_manifest(args.corpus, args.real, args.blocked)
        conn = open_trace_hub(Path(args.trace_hub), busy_timeout_ms=settings.busy_timeout_ms)
    except (ValueError, HubRoleError, HubVersionError) as exc:
        logger.error("%s", exc)
        return 2
    mask, halves = split_halves(items, seed=args.seed)

    budget = TrajectoryBudget(max_steps=args.paper_max_steps, max_wall_s=args.paper_max_wall_s,
                              max_tokens=args.paper_max_tokens, max_usd=process_max_usd)
    wiring = build(
        run_id="p9-screen", provider=settings.provider, tier_cheap_model=settings.tier_cheap_model,
        tier_deep_model=settings.tier_deep_model, tier_cheap_authority_role=settings.tier_cheap_authority_role,
        tier_deep_authority_role=settings.tier_deep_authority_role, base_url=settings.provider_base_url,
        api_key=settings.api_key.get_secret_value(), user_agent=settings.user_agent,
        rate_card_path=settings.rate_card_path, budget=budget, dry_run=args.dry_run,
        rpd_cheap=settings.rpd_cheap, rpd_deep=settings.rpd_deep, process_max_usd=process_max_usd,
        provider_routing=settings.provider_routing,
    )
    providers = dict(wiring.executor.providers)
    if not args.dry_run:
        providers["decide"] = build_decide_provider(
            model=settings.screen_model, base_url=settings.screen_base_url,
            api_key=settings.screen_api_key.get_secret_value(), routing=settings.screen_routing,
            rpd=settings.decide_rpd, rate_card_path=settings.rate_card_path, user_agent=settings.user_agent,
        )

    rev = code_rev()
    run_stamps = {
        "config_version": settings.config_version("ingest"), "prompt_set_version": prompt_set_version("ingest"),
        "code_rev": rev, "rate_card": wiring.rate_card,
    }
    stamps = {
        "screen_model": settings.screen_model,
        "question_version": nodes.question_version(get_prompt("screen_question").instruction),
        "rate_card": wiring.rate_card, "code_rev": rev,
        "rules_sha256": snapshot_hash(args.rules) if args.rules else None,
        "seed": args.seed, "mask_id": mask.mask_id, "tune_fraction": TUNE_FRACTION,
        "look_at": settings.look_at, "hold_at": settings.hold_at, "corpus_hash": corpus_hash(args.corpus),
        "process_max_usd": process_max_usd, "dry_run": args.dry_run, "provider": wiring.provider_name,
        "manifest": {i.item_id: {"cell": i.cell, "half": halves[i.item_id], "path": str(i.path)} for i in items},
    }
    parent = new_run_id()
    start_run(conn, run_id=parent, kind="eval", target="p9-screen", eval_arm=BATCH_ARM, **run_stamps)
    results: list[ItemResult] = []
    steps: list[RunStep] = []
    halted: str | None = "not started"
    try:
        results, steps, halted = asyncio.run(run_batch(
            conn, items, halves, providers=providers, budget=budget, process_max_usd=process_max_usd,
            parent_run_id=parent, run_stamps=run_stamps, look_at=settings.look_at, hold_at=settings.hold_at,
            fanout_limit=settings.fanout_limit,
        ))
    finally:
        finish_run(conn, parent, status="completed" if halted is None else "failed",
                   totals=totals_from_steps(steps), partial=halted is not None, output_json=json.dumps(stamps))
        conn.close()

    report: dict[str, Any] = {
        "parent_run_id": parent, "halted": halted, **stamps, "cells": tally(results),
        "real_papers": real_papers(results), "items": [dataclasses.asdict(r) for r in results],
    }
    jev = stage_totals(steps, "screen")
    second = stage_totals(steps, "screen.second")
    if args.dry_run:
        card = RateCard.load(settings.rate_card_path, warn_after_days=90)
        report["dry_run_estimate"] = {
            "jev_prompt_tokens": jev["prompt_tokens"],
            "jev_usd_notional": card.cost(provider="openrouter", model=settings.screen_model,
                                          prompt_tokens=jev["prompt_tokens"], completion_tokens=0,
                                          metered=True).usd_notional,
            "basis": "[estimate] span text at 4 chars/token, Jev question excluded, second stage not estimated",
        }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    logger.info(
        "p9-screen %s: %d items, tokens jev %d+%d over %d call(s), second %d+%d over %d call(s); "
        "usd_actual %.6f, usd_notional %s (rate card %s); halted=%s; report %s",
        parent, len(results), jev["prompt_tokens"], jev["completion_tokens"], jev["calls"],
        second["prompt_tokens"], second["completion_tokens"], second["calls"],
        jev["usd_actual"] + second["usd_actual"], _sum_usd([jev["usd_notional"], second["usd_notional"]]),
        wiring.rate_card, halted, args.out,
    )
    return 0 if halted is None else 1


if __name__ == "__main__":
    sys.exit(main())
