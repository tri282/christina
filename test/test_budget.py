"""Trajectory budget: ceilings are required, the lease is atomic, and unpriced under max_usd denies."""

from __future__ import annotations

import asyncio

import pytest

from src.mediation.budget import BudgetExceeded, BudgetLedger, TrajectoryBudget


def budget(**overrides) -> TrajectoryBudget:
    return TrajectoryBudget(**({"max_steps": 10, "max_wall_s": 60.0, "max_tokens": 1000, "max_usd": None} | overrides))


@pytest.mark.parametrize("missing", ["max_steps", "max_wall_s", "max_tokens", "max_usd"])
def test_every_ceiling_is_required(missing):
    kwargs = {"max_steps": 1, "max_wall_s": 1.0, "max_tokens": 1, "max_usd": None}
    del kwargs[missing]
    with pytest.raises(TypeError):
        TrajectoryBudget(**kwargs)


def test_a_reservation_inside_every_ceiling_succeeds():
    ledger = BudgetLedger(budget())
    lease = asyncio.run(ledger.reserve(tokens=100, usd_notional=0.01))
    assert lease.tokens == 100
    assert ledger.steps == 1


def test_the_token_ceiling_trips():
    ledger = BudgetLedger(budget(max_tokens=100))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(ledger.reserve(tokens=101, usd_notional=None))
    assert exc.value.ceiling == "tokens"
    assert ledger.tripped == "tokens"


def test_the_step_ceiling_trips():
    ledger = BudgetLedger(budget(max_steps=1))
    asyncio.run(ledger.reserve(tokens=1, usd_notional=None))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(ledger.reserve(tokens=1, usd_notional=None))
    assert exc.value.ceiling == "steps"


def test_max_usd_is_enforced_on_notional_not_actual():
    ledger = BudgetLedger(budget(max_usd=0.05))
    asyncio.run(ledger.reserve(tokens=1, usd_notional=0.04))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(ledger.reserve(tokens=1, usd_notional=0.02))
    assert exc.value.ceiling == "usd"


def test_an_unpriced_call_under_a_usd_ceiling_denies():
    ledger = BudgetLedger(budget(max_usd=1.0))
    with pytest.raises(BudgetExceeded) as exc:
        asyncio.run(ledger.reserve(tokens=1, usd_notional=None))
    assert exc.value.ceiling == "unpriced"


def test_an_unpriced_call_without_a_usd_ceiling_is_allowed():
    ledger = BudgetLedger(budget(max_usd=None))
    asyncio.run(ledger.reserve(tokens=1, usd_notional=None))
    assert ledger.usd_notional is None


def test_a_tripped_ledger_refuses_every_later_reservation():
    ledger = BudgetLedger(budget(max_tokens=10))
    with pytest.raises(BudgetExceeded):
        asyncio.run(ledger.reserve(tokens=11, usd_notional=None))
    with pytest.raises(BudgetExceeded, match="already tripped"):
        asyncio.run(ledger.reserve(tokens=1, usd_notional=None))


def test_concurrent_workers_cannot_both_pass_a_ceiling_only_one_fits_under():
    ledger = BudgetLedger(budget(max_tokens=100))

    async def run() -> list[object]:
        return await asyncio.gather(
            *(ledger.reserve(tokens=60, usd_notional=None) for _ in range(2)),
            return_exceptions=True,
        )

    results = asyncio.run(run())
    assert sum(isinstance(r, BudgetExceeded) for r in results) == 1
    assert ledger.tokens == 60


def test_settling_replaces_the_reservation_with_the_actual():
    ledger = BudgetLedger(budget())
    lease = asyncio.run(ledger.reserve(tokens=500, usd_notional=0.05))
    ledger.settle(lease, actual_tokens=120, actual_usd_notional=0.012)
    assert ledger.tokens == 120
    assert ledger.usd_notional == pytest.approx(0.012)


def test_a_cancelled_call_keeps_its_reservation():
    ledger = BudgetLedger(budget())
    lease = asyncio.run(ledger.reserve(tokens=500, usd_notional=0.05))
    ledger.settle_at_reservation(lease)
    assert ledger.tokens == 500
