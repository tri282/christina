"""The tier-2 arm harness (D51, D55): every arm x `n`, over a fixed paper, `kind='eval'`.

In-process, not subprocess like `eval/sweep.py` — a consolidate-entry run never touches `fetch`, so
there is no per-run scratch hub to build, and a paper's claim set is fixed by construction (D47
option B: consolidation cost only, no extraction draw). Prints tokens by tier and `usd_notional`
per run; scoring is `eval/cluster_score.py`, called separately per paper once a gold file exists.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from src.hub.db import connect
from src.ingest.consolidate import ARM_LISTING, ARM_TIER1_ONLY, consolidate
from src.ingest.nodes import load_consolidate_entry
from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import Executor
from src.mediation.trace import totals_from_steps
from src.providers.fake import FakeProvider
from src.telemetry import new_run_id

logger = logging.getLogger("consolidate_harness")

ARMS = (ARM_TIER1_ONLY, ARM_LISTING)

#: `open_hub` migrates on open, so pointing a sweep at the hub of record would upgrade it with no
#: backup. Refused unless asked for explicitly.
_REAL_HUB = Path("data/hub/hub.db")


@dataclass(frozen=True)
class ArmRun:
    paper_id: int
    arm: str
    replicate: int
    run_id: str
    findings: int
    dedupe: int
    merge: int
    rejects: int
    cheap_prompt_tokens: int
    cheap_completion_tokens: int
    deep_prompt_tokens: int
    deep_completion_tokens: int
    usd_notional: float | None


def _check_hub_path(path: Path, *, allow_real_hub: bool) -> None:
    if path.resolve() == _REAL_HUB.resolve() and not allow_real_hub:
        raise SystemExit(
            f"refusing to open {_REAL_HUB} directly (open_hub migrates on open); "
            "pass --allow-real-hub, or point --hub at a copy"
        )


async def one_run(
    conn, paper_id: int, arm: str, replicate: int, *, budget: TrajectoryBudget,
    max_output_tokens: int, temperature: float,
) -> ArmRun:
    run_id = f"{new_run_id()}-{arm}-r{replicate}"
    ledger = BudgetLedger(budget)
    fake = FakeProvider()
    executor = Executor(run_id=run_id, providers={"cheap": fake, "deep": fake}, ledger=ledger)

    state = load_consolidate_entry(conn, paper_id, run_id=run_id)
    state.run_kind = "eval"
    state.eval_arm = arm
    await consolidate(state, executor, arm=arm, max_output_tokens=max_output_tokens, temperature=temperature)

    totals = totals_from_steps(executor.steps)
    dedupe = sum(1 for f in state.findings if f.kind == "dedupe")
    merge = sum(1 for f in state.findings if f.kind == "merge")
    logger.info(
        "paper %d arm=%s r%d: %d findings (%d dedupe, %d merge), usd_notional=%s",
        paper_id, arm, replicate, len(state.findings), dedupe, merge, totals.usd_notional,
    )
    return ArmRun(
        paper_id=paper_id, arm=arm, replicate=replicate, run_id=run_id, findings=len(state.findings),
        dedupe=dedupe, merge=merge, rejects=len(state.rejects),
        cheap_prompt_tokens=totals.cheap_prompt_tokens, cheap_completion_tokens=totals.cheap_completion_tokens,
        deep_prompt_tokens=totals.deep_prompt_tokens, deep_completion_tokens=totals.deep_completion_tokens,
        usd_notional=totals.usd_notional,
    )


async def sweep(
    hub_path: Path, paper_ids: list[int], *, arms: tuple[str, ...], n: int, budget: TrajectoryBudget,
    max_output_tokens: int, temperature: float, busy_timeout_ms: int,
) -> list[ArmRun]:
    conn = connect(hub_path, busy_timeout_ms=busy_timeout_ms, read_only=True)
    try:
        rows: list[ArmRun] = []
        for replicate in range(1, n + 1):
            for arm in arms:
                for paper_id in paper_ids:
                    rows.append(
                        await one_run(
                            conn, paper_id, arm, replicate, budget=budget,
                            max_output_tokens=max_output_tokens, temperature=temperature,
                        )
                    )
        return rows
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="consolidate_harness", description="consolidation arm sweep")
    parser.add_argument("paper_ids", type=int, nargs="+")
    parser.add_argument("--hub", type=Path, required=True)
    parser.add_argument("--allow-real-hub", action="store_true")
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--n", type=int, required=True)
    parser.add_argument("--max-steps", type=int, required=True)
    parser.add_argument("--max-wall-s", type=float, required=True)
    parser.add_argument("--max-tokens", type=int, required=True)
    parser.add_argument("--max-usd", type=float, default=None)
    parser.add_argument("--max-output-tokens", type=int, required=True)
    parser.add_argument("--temperature", type=float, required=True)
    parser.add_argument("--busy-timeout-ms", type=int, default=5000)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    _check_hub_path(args.hub, allow_real_hub=args.allow_real_hub)
    budget = TrajectoryBudget(
        max_steps=args.max_steps, max_wall_s=args.max_wall_s, max_tokens=args.max_tokens,
        max_usd=args.max_usd,
    )
    rows = asyncio.run(
        sweep(
            args.hub, args.paper_ids, arms=tuple(args.arms.split(",")), n=args.n, budget=budget,
            max_output_tokens=args.max_output_tokens, temperature=args.temperature,
            busy_timeout_ms=args.busy_timeout_ms,
        )
    )

    payload = [asdict(r) for r in rows]
    if args.out:
        args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\n{len(rows)} runs")
    for row in rows:
        print(
            f"  paper {row.paper_id} arm={row.arm:11s} r{row.replicate}: "
            f"{row.findings:3d} findings ({row.dedupe} dedupe, {row.merge} merge)  "
            f"tokens cheap {row.cheap_prompt_tokens}+{row.cheap_completion_tokens} "
            f"deep {row.deep_prompt_tokens}+{row.deep_completion_tokens}  usd_notional={row.usd_notional}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
