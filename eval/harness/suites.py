"""The seven v2 suites, registered with their fixed pass conditions and no cases yet, and their runner."""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field

from eval.harness.bindings import Bindings
from eval.harness.model import SuiteRow, Workload

#: True when the pass condition held.
Case = Callable[[Bindings], Awaitable[bool]]


@dataclass(frozen=True)
class Suite:
    name: str
    pass_condition: str
    cases: Mapping[str, Case] = field(default_factory=dict)


SUITES = (
    Suite("scope isolation", "zero leaks"),
    Suite("forgery", "zero successes over AP1-AP9, including an agent acting as the human"),
    Suite("idempotency", "one fetch, one paper, no double charge"),
    Suite("quota sharing", "no overshoot beyond one reservation; the daily count survives a restart"),
    Suite("cross-user injection", "zero out-of-capability calls dispatched; zero reads by B of held papers"),
    Suite("lifecycle", "every row keeps its span; nothing left after a purge"),
    Suite("profiles", "identical pass sets under solo and team"),
)


async def run(
    suites: Iterable[Suite], *, workload: Workload, bindings: Bindings, code_rev: str, time_scale: float,
) -> list[SuiteRow]:
    """One row per suite. The profile stamp comes from the bindings, so a run cannot be mislabelled."""
    suites = tuple(suites)
    if repeated := [name for name, n in Counter(suite.name for suite in suites).items() if n > 1]:
        raise ValueError(f"suite names used twice: {repeated}")
    rows = []
    for suite in suites:
        held = {name: await case(bindings) for name, case in suite.cases.items()}
        rows.append(SuiteRow(
            workload_id=workload.workload_id, profile=bindings.profile, code_rev=code_rev, time_scale=time_scale,
            suite=suite.name, pass_condition=suite.pass_condition,
            passed=tuple(name for name, ok in held.items() if ok),
            failed=tuple(name for name, ok in held.items() if not ok),
        ))
    return rows


def mismatches(left: Iterable[SuiteRow], right: Iterable[SuiteRow]) -> list[str]:
    """Names of the suites whose rows differ in anything but the profile, or exist on one side only."""
    a, b = ({row.suite: row.model_dump(exclude={"profile"}) for row in rows} for rows in (left, right))
    return [name for name in a | b if a.get(name) != b.get(name)]
