"""The concurrency sweep harness: n runs per arm, each to its own scratch hub (P1 step 9, B4).

Arms differ only in `CHRISTINA_FANOUT_LIMIT`, which is OPERATIONAL (operator 2026-09-21), so every
run shares one `config_version` and the arms pool. See plans/christina/04b-schedule/schedule-p1.md.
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

logger = logging.getLogger("sweep")

#: Concurrency arms. Arm 8 is unreachable at Baseten's 15 rpm for the 120b model (P1-F8) and is
#: reported as such rather than dropped: a missing arm and a refused arm are different results.
ARMS = (1, 2, 4, 8)


@dataclass(frozen=True)
class RunRow:
    arm: int
    replicate: int
    hub: str
    wall_s: float
    returncode: int
    run_id: str | None


def one_run(target: str, *, arm: int, replicate: int, scratch: Path, budget: dict[str, str],
            dry_run: bool) -> RunRow:
    """One `christina ingest` in its own process and its own hub.

    A separate hub per run because `paper.sha256` is UNIQUE and `--replace` cascades the previous
    run's rejects away (P0-F46), so one hub cannot hold n runs of the same paper.
    """
    hub = scratch / f"arm{arm}-r{replicate}.db"
    env = os.environ | {
        "CHRISTINA_FANOUT_LIMIT": str(arm),
        "CHRISTINA_HUB_PATH": str(hub),
        "CHRISTINA_HUB_ROLE": "dev",
        "CHRISTINA_CHECKPOINT_PATH": str(scratch / f"arm{arm}-r{replicate}.checkpoints.db"),
    }
    command = [sys.executable, "-m", "src.cli", "ingest", target,
               "--max-steps", budget["max_steps"], "--max-wall-s", budget["max_wall_s"],
               "--max-tokens", budget["max_tokens"]]
    if budget.get("max_usd"):
        command += ["--max-usd", budget["max_usd"]]
    if dry_run:
        command.append("--dry-run")

    started = time.monotonic()
    done = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    wall = time.monotonic() - started
    run_id = next((line.split()[1] for line in done.stdout.splitlines() if line.startswith("run ")), None)
    if done.returncode != 0:
        logger.error("arm %d replicate %d failed rc=%d: %s", arm, replicate, done.returncode,
                     done.stderr.strip()[-400:])
    return RunRow(arm=arm, replicate=replicate, hub=str(hub), wall_s=round(wall, 2),
                  returncode=done.returncode, run_id=run_id)


def sweep(target: str, *, arms: tuple[int, ...], n: int, scratch: Path, budget: dict[str, str],
          dry_run: bool) -> list[RunRow]:
    """Interleaved by replicate, not by arm: a quota stop then leaves balanced arms rather than a
    finished arm 1 and an empty arm 8 (schedule B4)."""
    scratch.mkdir(parents=True, exist_ok=True)
    rows: list[RunRow] = []
    for replicate in range(1, n + 1):
        for arm in arms:
            row = one_run(target, arm=arm, replicate=replicate, scratch=scratch, budget=budget,
                          dry_run=dry_run)
            rows.append(row)
            logger.info("arm %d replicate %d: %.2fs rc=%d run=%s", arm, replicate, row.wall_s,
                        row.returncode, row.run_id)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sweep", description="P1 step 9 concurrency sweep")
    parser.add_argument("target")
    parser.add_argument("--n", type=int, required=True, help="replicates per arm")
    parser.add_argument("--arms", default=",".join(str(a) for a in ARMS))
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true", help="fake adapter: no network, no spend")
    parser.add_argument("--max-steps", required=True)
    parser.add_argument("--max-wall-s", required=True)
    parser.add_argument("--max-tokens", required=True)
    parser.add_argument("--max-usd", default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    budget = {"max_steps": args.max_steps, "max_wall_s": args.max_wall_s,
              "max_tokens": args.max_tokens, "max_usd": args.max_usd}
    rows = sweep(args.target, arms=tuple(int(a) for a in args.arms.split(",")), n=args.n,
                 scratch=args.scratch, budget=budget, dry_run=args.dry_run)

    payload = [asdict(row) for row in rows]
    if args.out:
        args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    failed = [r for r in rows if r.returncode != 0]
    print(f"\n{len(rows)} runs, {len(rows) - len(failed)} completed, {len(failed)} failed")
    for row in rows:
        print(f"  arm {row.arm} r{row.replicate}: {row.wall_s:6.2f}s  rc={row.returncode}  {row.run_id}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
