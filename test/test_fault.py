"""The fault injector, and the two C3 checks that need one: a trip and a cancellation, nothing running."""

from __future__ import annotations

import asyncio

import pytest

from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import CallFailed, Denied, Executor
from src.providers.contract import Message, Request
from src.providers.fake import FakeProvider, FaultProvider

BUDGET = TrajectoryBudget(max_steps=10, max_wall_s=60.0, max_tokens=100_000, max_usd=None)


def request(text: str = "hello") -> Request:
    return Request(messages=[Message(role="user", content=text)], max_output_tokens=64, temperature=0.0)


def test_the_injector_fails_exactly_the_count_it_was_given():
    provider = FaultProvider(FakeProvider(authority_role="system"), "429:2")
    for _ in range(2):
        with pytest.raises(Exception, match="injected 429"):
            asyncio.run(provider.complete(request()))
    asyncio.run(provider.complete(request()))
    assert provider.injected == 2


def test_the_injector_can_hold_one_section_and_leave_the_others_alone():
    provider = FaultProvider(FakeProvider(authority_role="system"), "500:9", match="Section 3")
    asyncio.run(provider.complete(request("Section 1 body")))
    with pytest.raises(Exception, match="injected 500"):
        asyncio.run(provider.complete(request("Section 3 body")))
    assert provider.injected == 1


def test_a_429_is_a_limiter_signal_and_makes_the_failure_unschedulable():
    """A 429 and a 500 are not the same failure: one is the limiter, one is the provider (D43)."""
    provider = FaultProvider(FakeProvider(authority_role="system"), "429:1")
    ex = Executor(run_id="r1", providers={"deep": provider}, ledger=BudgetLedger(BUDGET, process=SpendCeiling(100.0)))
    with pytest.raises(CallFailed) as exc:
        asyncio.run(ex.call("extract", "model.complete:deep",
                            {"messages": [("user", "hi")], "max_output_tokens": 64, "temperature": 0.0}))
    assert exc.value.unschedulable is True
    assert ex.steps[0].usage_estimated is True, "a failed call settles at its reservation"


def test_an_injected_failure_leaves_a_row_and_never_a_silent_hole():
    provider = FaultProvider(FakeProvider(authority_role="system"), "500:1")
    ex = Executor(run_id="r1", providers={"deep": provider}, ledger=BudgetLedger(BUDGET, process=SpendCeiling(100.0)))
    with pytest.raises(CallFailed):
        asyncio.run(ex.call("extract", "model.complete:deep",
                            {"messages": [("user", "hi")], "max_output_tokens": 64, "temperature": 0.0}))
    assert len(ex.steps) == 1
    assert "injected 500" in (ex.steps[0].error or "")


def test_a_budget_trip_under_the_injector_denies_without_reaching_the_provider():
    """The C3 trip check driven by the injector rather than a hand-built stub."""
    provider = FaultProvider(FakeProvider(authority_role="system"), "500:0")
    tiny = TrajectoryBudget(max_steps=1, max_wall_s=60.0, max_tokens=100_000, max_usd=None)
    ex = Executor(run_id="r1", providers={"deep": provider}, ledger=BudgetLedger(tiny, process=SpendCeiling(100.0)))
    args = {"messages": [("user", "hi")], "max_output_tokens": 64, "temperature": 0.0}
    asyncio.run(ex.call("extract", "model.complete:deep", args))
    with pytest.raises(Denied):
        asyncio.run(ex.call("extract", "model.complete:deep", args))
    assert ex.steps[-1].decision == "deny:budget:steps"
    assert ex.cancel.is_set(), "the trip cancels whatever is still in flight (D13)"
