"""Trajectory budget: ceilings are required, the lease is atomic, unpriced under max_usd denies, and one
process ceiling bounds every ledger that shares it (D176)."""

from __future__ import annotations

import asyncio

import pytest

from src.mediation.budget import (
    BudgetExceeded,
    BudgetLedger,
    SpendCeiling,
    TrajectoryBudget,
)


def budget(**overrides) -> TrajectoryBudget:
    return TrajectoryBudget(**({"max_steps": 10, "max_wall_s": 60.0, "max_tokens": 1000, "max_usd": None} | overrides))


@pytest.mark.parametrize("missing", ["max_steps", "max_wall_s", "max_tokens", "max_usd"])
def test_every_ceiling_is_required(missing):
    kwargs = {"max_steps": 1, "max_wall_s": 1.0, "max_tokens": 1, "max_usd": None}
    del kwargs[missing]
    with pytest.raises(TypeError):
        TrajectoryBudget(**kwargs)


def test_a_reservation_inside_every_ceiling_succeeds():
    ledger = BudgetLedger(budget(), process=SpendCeiling(100.0))
    lease = asyncio.run(ledger.reserve(tokens=100, usd_notional=0.01))
    assert lease.tokens == 100
    assert ledger.steps == 1


def test_the_token_ceiling_trips():
    ledger = BudgetLedger(budget(max_tokens=100), process=SpendCeiling(100.0))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(ledger.reserve(tokens=101, usd_notional=None))
    assert exc.value.ceiling == "tokens"
    assert ledger.tripped == "tokens"


def test_the_step_ceiling_trips():
    ledger = BudgetLedger(budget(max_steps=1), process=SpendCeiling(100.0))
    asyncio.run(ledger.reserve(tokens=1, usd_notional=0.0))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(ledger.reserve(tokens=1, usd_notional=0.0))
    assert exc.value.ceiling == "steps"


def test_max_usd_is_enforced_on_notional_not_actual():
    ledger = BudgetLedger(budget(max_usd=0.05), process=SpendCeiling(100.0))
    asyncio.run(ledger.reserve(tokens=1, usd_notional=0.04))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(ledger.reserve(tokens=1, usd_notional=0.02))
    assert exc.value.ceiling == "usd"


def test_an_unpriced_call_under_a_usd_ceiling_denies():
    ledger = BudgetLedger(budget(max_usd=1.0), process=SpendCeiling(100.0))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(ledger.reserve(tokens=1, usd_notional=None))
    assert exc.value.ceiling == "unpriced"


def test_an_unpriced_call_without_a_run_usd_ceiling_still_trips_the_process_ceiling():
    """D176: the process ceiling is always set, so the ledger's unpriced trip always applies (F6)."""
    ledger = BudgetLedger(budget(max_usd=None), process=SpendCeiling(100.0))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(ledger.reserve(tokens=1, usd_notional=None))
    assert exc.value.ceiling == "unpriced"
    assert ledger.tripped == "unpriced"


def test_a_tripped_ledger_refuses_every_later_reservation():
    ledger = BudgetLedger(budget(max_tokens=10), process=SpendCeiling(100.0))
    with pytest.raises(BudgetExceeded):
        asyncio.run(ledger.reserve(tokens=11, usd_notional=None))
    with pytest.raises(BudgetExceeded, match="already tripped"):
        asyncio.run(ledger.reserve(tokens=1, usd_notional=None))


def test_concurrent_workers_cannot_both_pass_a_ceiling_only_one_fits_under():
    ledger = BudgetLedger(budget(max_tokens=100), process=SpendCeiling(100.0))

    async def run() -> list[object]:
        return await asyncio.gather(
            *(ledger.reserve(tokens=60, usd_notional=0.0) for _ in range(2)),
            return_exceptions=True,
        )

    results = asyncio.run(run())
    assert sum(isinstance(r, BudgetExceeded) for r in results) == 1
    assert ledger.tokens == 60


def test_settling_replaces_the_reservation_with_the_actual():
    ledger = BudgetLedger(budget(), process=SpendCeiling(100.0))
    lease = asyncio.run(ledger.reserve(tokens=500, usd_notional=0.05))
    ledger.settle(lease, actual_tokens=120, actual_usd_notional=0.012)
    assert ledger.tokens == 120
    assert ledger.usd_notional == pytest.approx(0.012)


def test_a_cancelled_call_keeps_its_reservation():
    ledger = BudgetLedger(budget(), process=SpendCeiling(100.0))
    lease = asyncio.run(ledger.reserve(tokens=500, usd_notional=0.05))
    ledger.settle_at_reservation(lease)
    assert ledger.tokens == 500


def test_two_ledgers_sharing_one_process_ceiling_the_second_trips_on_process_usd():
    process = SpendCeiling(0.10)
    first = BudgetLedger(budget(max_usd=0.08), process=process)
    second = BudgetLedger(budget(max_usd=0.08), process=process)
    asyncio.run(first.reserve(tokens=1, usd_notional=0.07))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(second.reserve(tokens=1, usd_notional=0.07))
    assert exc.value.ceiling == "process_usd"
    assert second.tripped == "process_usd"
    assert first.tripped is None
    assert process.usd_notional == pytest.approx(0.07)


def test_concurrent_ledgers_cannot_both_pass_a_process_ceiling_only_one_fits_under():
    process = SpendCeiling(0.10)
    ledgers = [BudgetLedger(budget(max_usd=None), process=process) for _ in range(2)]

    async def run() -> list[object]:
        return await asyncio.gather(
            *(ledger.reserve(tokens=1, usd_notional=0.06) for ledger in ledgers), return_exceptions=True,
        )

    results = asyncio.run(run())
    assert sum(isinstance(r, BudgetExceeded) for r in results) == 1
    assert process.usd_notional == pytest.approx(0.06)


def test_settle_moves_the_process_total_to_the_actual():
    process = SpendCeiling(1.0)
    ledger = BudgetLedger(budget(), process=process)
    lease = asyncio.run(ledger.reserve(tokens=500, usd_notional=0.05))
    assert process.usd_notional == pytest.approx(0.05)
    ledger.settle(lease, actual_tokens=120, actual_usd_notional=0.012)
    assert process.usd_notional == pytest.approx(0.012)


def test_a_negative_process_ceiling_is_refused():
    with pytest.raises(ValueError, match="max_usd"):
        SpendCeiling(-0.01)
