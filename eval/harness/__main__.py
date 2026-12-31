"""Runs every suite under the solo and team bindings and prints one stamped row each. No network, no spend.

    python -m eval.harness
"""

from __future__ import annotations

import asyncio
from collections import Counter

from eval.harness.bindings import BINDINGS
from eval.harness.model import SuiteRow, load_workload
from eval.harness.suites import SUITES, mismatches, run
from src.cli import code_rev


def _line(row: SuiteRow) -> str:
    return (
        f"profile={row.profile} workload_id={row.workload_id} code_rev={row.code_rev} "
        f"time_scale={row.time_scale} {row.verdict} {row.suite}: {row.pass_condition}"
    )


def main() -> int:
    workload, rev = load_workload("wl-v2-1"), code_rev()
    results = {
        profile: asyncio.run(run(SUITES, workload=workload, bindings=bindings, code_rev=rev, time_scale=1.0))
        for profile, bindings in BINDINGS.items()
    }
    for profile, rows in results.items():
        for row in rows:
            print(_line(row))
        count = Counter(row.verdict for row in rows)
        print(f"{profile}: {count['PASS']} passed, {count['FAIL']} failed, {count['EMPTY']} empty")
    differing = mismatches(results["solo"], results["team"])
    print(f"solo and team differ on: {', '.join(differing) or 'nothing'}")
    failed = any(row.verdict == "FAIL" for rows in results.values() for row in rows)
    return 1 if failed or differing else 0


if __name__ == "__main__":
    raise SystemExit(main())
