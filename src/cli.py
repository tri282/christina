"""`christina ingest <target>` — a local file, or an arXiv id fetched per §V.0 (D19).

`--dry-run` binds the fake adapter: no network, no spend, and the real validate/persist path still
runs, so a dry run exercises the thing rather than a stub. `--resume` opens a new run row on the
original run's checkpoint thread (D2, docs/05-failure-and-recovery.md §V).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import subprocess
import sys
from pathlib import Path

from src.hub.db import open_hub
from src.hub.models import RunStep
from src.hub.runs import append_steps, finish_run, get_run, start_run
from src.ingest.graph import run_ingest
from src.ingest.state import RunState
from src.mediation.budget import TrajectoryBudget
from src.mediation.executor import Executor
from src.mediation.trace import totals_from_steps
from src.mediation.wiring import build as build_wiring
from src.mediation.wiring import is_arxiv_target
from src.prompts.registry import prompt_set_version
from src.settings import Settings
from src.telemetry import configure_logging, new_run_id, scope

logger = logging.getLogger(__name__)

#: Where an arXiv download lands. Gitignored; `parse` reads the paper back off disk.
CACHE_DIR = Path("data/arxiv")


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

    budget = TrajectoryBudget(
        max_steps=args.max_steps, max_wall_s=args.max_wall_s,
        max_tokens=args.max_tokens, max_usd=args.max_usd,
    )
    run_id = new_run_id()
    # A resume is a new run row with `resumed_from` set, but it works the ORIGINAL run's checkpoint
    # thread: a new thread id would restore nothing and re-pay for every section (D2, §VIII.4).
    thread_id = args.resume or run_id
    wiring = build_wiring(
        run_id=run_id,
        provider=settings.provider,
        tier_cheap_model=settings.tier_cheap_model,
        tier_deep_model=settings.tier_deep_model,
        base_url=settings.provider_base_url,
        api_key=settings.api_key.get_secret_value(),
        user_agent=settings.user_agent,
        rate_card_path=settings.rate_card_path,
        budget=budget,
        dry_run=args.dry_run,
    )
    executor = wiring.executor
    # Written once, before the graph starts, and immutable thereafter: `decide()` allows a fetch
    # only when the tool's target is byte-identical to this (docs/03-security-model.md §IV).
    executor.operator_target = target
    conn = open_hub(settings.hub_path, busy_timeout_ms=settings.busy_timeout_ms)
    if args.resume is not None and get_run(conn, args.resume) is None:
        logger.error("no run %s in this hub; nothing to resume", args.resume)
        conn.close()
        return 2
    state = RunState(
        run_id=run_id, target=target, source="arxiv" if arxiv else "local", source_format="",
        thread_id=thread_id,
    )

    with scope(run_id=run_id):
        start_run(
            conn, run_id=run_id, kind="ingest", target=target,
            config_version=settings.config_version(), prompt_set_version=prompt_set_version(),
            code_rev=code_rev(), rate_card=wiring.rate_card, retriever="fts5",
            eval_arm="dry-run" if args.dry_run else None, resumed_from=args.resume,
        )
        def persist_step(row: RunStep) -> None:
            append_steps(conn, [row])

        executor.on_step = persist_step
        status = "failed"
        try:
            state = asyncio.run(
                run_ingest(
                    state, conn, executor, path=path, cache_dir=CACHE_DIR,
                    checkpoint_path=settings.checkpoint_path,
                    char_floor=settings.section_char_floor, char_ceiling=settings.section_char_ceiling,
                    temperature=settings.temperature, max_output_tokens=settings.max_output_tokens,
                    fanout_limit=settings.fanout_limit, replace=args.replace,
                )
            )
            status = state.status
        except Exception as exc:
            logger.exception("ingest failed")
            state.error = str(exc)
            status = "failed"
        finally:
            finish_run(
                conn, run_id, status=status, totals=totals_from_steps(executor.steps),
                partial=bool(state.holes) or state.tripped_ceiling is not None,
                proposed=state.proposed,
            )

    _report(state, executor, run_id, status)
    conn.close()
    return 0 if status != "failed" else 1


def _report(state: RunState, executor: Executor, run_id: str, status: str) -> None:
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
    print(f"  usd_actual : {totals.usd_actual}   usd_notional: {notional}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="christina")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("ingest", help="ingest one local paper")
    run.add_argument("target", help="a local file path, or an arXiv id (2401.12345, cs/0101027)")
    run.add_argument("--replace", action="store_true", help="delete and re-ingest a paper already in the hub")
    run.add_argument("--dry-run", action="store_true", help="fake adapter: no network, no spend")
    run.add_argument("--resume", metavar="RUN_ID", default=None,
                     help="resume RUN_ID's checkpoint as a new run; extracted sections are not re-paid for")
    run.add_argument("--max-steps", type=int, required=True)
    run.add_argument("--max-wall-s", type=float, required=True)
    run.add_argument("--max-tokens", type=int, required=True)
    run.add_argument("--max-usd", type=float, default=None)
    run.set_defaults(func=ingest)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
