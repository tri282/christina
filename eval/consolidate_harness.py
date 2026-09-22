"""The tier-2 arm sweep (D51, D55): every arm x `n` over fixed papers, as `kind='eval'` runs.

Each run is one `christina consolidate` process, so it binds the configured provider, writes its own
`run`/`run_step` rows, and carries the `config_version` of its own arm. Scoring is
`eval/cluster_score.py`, over the run ids this prints. See docs/06-evaluation.md.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from src.hub.db import connect
from src.ingest.consolidate import ARM_LISTING, ARM_TIER1_ONLY

logger = logging.getLogger("consolidate_harness")

ARMS = (ARM_TIER1_ONLY, ARM_LISTING)

#: `open_hub` migrates on open, so a sweep pointed at the hub of record upgrades it with no backup
#: whenever the code is ahead of the file. Refused unless asked for explicitly.
_REAL_HUB = Path("data/hub/hub.db")


@dataclass(frozen=True)
class ArmRun:
    paper_id: int
    arm: str
    replicate: int
    returncode: int
    wall_s: float
    run_id: str | None
    status: str | None = None
    findings: int | None = None
    dedupe: int | None = None
    merge: int | None = None
    rejects: int | None = None
    deep_prompt_tokens: int | None = None
    deep_completion_tokens: int | None = None
    usd_notional: float | None = None
    config_version: str | None = None


def _check_hub_path(path: Path, *, allow_real_hub: bool) -> None:
    if path.resolve() == _REAL_HUB.resolve() and not allow_real_hub:
        raise SystemExit(
            f"refusing to open {_REAL_HUB} directly (open_hub migrates on open); "
            "pass --allow-real-hub, or point --hub at a copy"
        )


def one_run(paper_id: int, arm: str, replicate: int, *, hub: Path, budget: dict[str, str],
            dry_run: bool) -> ArmRun:
    env = os.environ | {"CHRISTINA_CONSOLIDATION_ARM": arm, "CHRISTINA_HUB_PATH": str(hub)}
    command = [sys.executable, "-m", "src.cli", "consolidate", str(paper_id),
               "--kind", "eval", "--eval-arm", arm,
               "--max-steps", budget["max_steps"], "--max-wall-s", budget["max_wall_s"],
               "--max-tokens", budget["max_tokens"]]
    if budget.get("max_usd"):
        command += ["--max-usd", budget["max_usd"]]
    if dry_run:
        command.append("--dry-run")

    started = time.monotonic()
    done = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    wall = round(time.monotonic() - started, 2)
    run_id = next((line.split()[1] for line in done.stdout.splitlines() if line.startswith("run ")), None)
    if done.returncode != 0:
        logger.error("paper %d arm=%s r%d failed rc=%d: %s", paper_id, arm, replicate,
                     done.returncode, done.stderr.strip()[-400:])
    return ArmRun(paper_id=paper_id, arm=arm, replicate=replicate, returncode=done.returncode,
                  wall_s=wall, run_id=run_id)


def _with_run_row(row: ArmRun, conn) -> ArmRun:
    """Fill a run's counts from what it wrote: the hub is the record, stdout is only the pointer."""
    if row.run_id is None:
        return row
    rec = conn.execute(
        "SELECT status, deep_prompt_tokens, deep_completion_tokens, usd_notional, config_version, "
        "output_json FROM run WHERE id = ?", (row.run_id,),
    ).fetchone()
    if rec is None:
        return row
    output = json.loads(rec["output_json"] or "{}")
    findings = output.get("findings", [])
    return ArmRun(
        **{**asdict(row), "status": rec["status"], "findings": len(findings),
           "dedupe": sum(1 for f in findings if f["kind"] == "dedupe"),
           "merge": sum(1 for f in findings if f["kind"] == "merge"),
           "rejects": len(output.get("rejects", [])),
           "deep_prompt_tokens": rec["deep_prompt_tokens"],
           "deep_completion_tokens": rec["deep_completion_tokens"],
           "usd_notional": rec["usd_notional"], "config_version": rec["config_version"]},
    )


def sweep(paper_ids: list[int], *, arms: tuple[str, ...], n: int, hub: Path, budget: dict[str, str],
          dry_run: bool, busy_timeout_ms: int) -> list[ArmRun]:
    """Interleaved by replicate, then arm, then paper: a stop mid-sweep leaves balanced arms."""
    rows: list[ArmRun] = []
    for replicate in range(1, n + 1):
        for arm in arms:
            for paper_id in paper_ids:
                row = one_run(paper_id, arm, replicate, hub=hub, budget=budget, dry_run=dry_run)
                logger.info("paper %d arm=%s r%d: %.2fs rc=%d run=%s", paper_id, arm, replicate,
                            row.wall_s, row.returncode, row.run_id)
                rows.append(row)
    conn = connect(hub, busy_timeout_ms=busy_timeout_ms, read_only=True)
    try:
        return [_with_run_row(row, conn) for row in rows]
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="consolidate_harness", description="consolidation arm sweep")
    parser.add_argument("paper_ids", type=int, nargs="+")
    parser.add_argument("--hub", type=Path, required=True)
    parser.add_argument("--allow-real-hub", action="store_true")
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--n", type=int, required=True)
    parser.add_argument("--dry-run", action="store_true", help="fake adapter: no network, no spend")
    parser.add_argument("--max-steps", required=True)
    parser.add_argument("--max-wall-s", required=True)
    parser.add_argument("--max-tokens", required=True)
    parser.add_argument("--max-usd", default=None)
    parser.add_argument("--busy-timeout-ms", type=int, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    _check_hub_path(args.hub, allow_real_hub=args.allow_real_hub)
    budget = {"max_steps": args.max_steps, "max_wall_s": args.max_wall_s,
              "max_tokens": args.max_tokens, "max_usd": args.max_usd}
    rows = sweep(args.paper_ids, arms=tuple(args.arms.split(",")), n=args.n, hub=args.hub,
                 budget=budget, dry_run=args.dry_run, busy_timeout_ms=args.busy_timeout_ms)

    if args.out:
        args.out.write_text(json.dumps([asdict(r) for r in rows], indent=2), encoding="utf-8")
    failed = [r for r in rows if r.returncode != 0]
    total = sum(r.usd_notional or 0.0 for r in rows)
    print(f"\n{len(rows)} runs, {len(rows) - len(failed)} completed, {len(failed)} failed, "
          f"usd_notional {total:.6f}")
    for r in rows:
        print(f"  paper {r.paper_id} {r.arm:11s} r{r.replicate}: {r.findings} findings "
              f"({r.dedupe} dedupe, {r.merge} merge, {r.rejects} rejects)  "
              f"deep {r.deep_prompt_tokens}+{r.deep_completion_tokens}  usd {r.usd_notional}  "
              f"{r.wall_s}s  {r.run_id}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
