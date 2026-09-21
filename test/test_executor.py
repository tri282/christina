"""The executor: no spend without a row, denials are recorded, a budget trip degrades."""

from __future__ import annotations

import asyncio

import pytest

from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import CAPABILITIES, CallFailed, Denied, Executor
from src.providers.contract import (
    FREE,
    UNPRICED,
    Capabilities,
    Cost,
    ProviderError,
    Request,
    Response,
    Usage,
)
from src.telemetry import scope

#: A real, non-zero notional cost, so a max_usd ceiling has something to bite on.
PRICED = Cost(usd_actual=0.002, usd_notional=0.002, metered=True, rate_card="test")

CAPS = Capabilities(
    structured_output="native",
    tool_calling="native",
    streaming=False,
    max_context_tokens=131_072,
    max_output_tokens=32_768,
    supports_system_role=True,
    rate_limit_signal="reset_header",
)


class FakeProvider:
    name = "fake"
    model = "fake-1"
    caps = CAPS

    def __init__(self, *, fail: Exception | None = None, cost=FREE, degraded=()) -> None:
        self.calls = 0
        self._fail = fail
        self._cost = cost
        self._degraded = list(degraded)

    def estimate_notional(self, req: Request) -> float | None:
        return self._cost.usd_notional

    async def complete(self, req: Request) -> Response:
        self.calls += 1
        if self._fail:
            raise self._fail
        return Response(
            text="ok",
            usage=Usage(prompt_tokens=10, completion_tokens=5, model=self.model, cost=self._cost),
            finish_reason="stop",
            degraded_capabilities=self._degraded,
        )


def executor(provider: FakeProvider | None = None, **budget_overrides) -> tuple[Executor, FakeProvider]:
    p = provider or FakeProvider()
    budget = TrajectoryBudget(
        **({"max_steps": 10, "max_wall_s": 60.0, "max_tokens": 10_000, "max_usd": None} | budget_overrides)
    )
    return Executor(run_id="run-1", providers={"cheap": p, "deep": p}, ledger=BudgetLedger(budget)), p


#: What a node passes: a description of the call, never a provider Request. The executor shapes it,
#: so nothing outside mediation imports the providers package (invariant 1).
CALL_ARGS = {"messages": [("user", "hello")], "max_output_tokens": 64, "temperature": 0.0}


def call(ex: Executor, node="extract", tool="model.complete:deep", **args):
    with scope(run_id="run-1", node=node):
        return asyncio.run(ex.call(node, tool, CALL_ARGS | args))


def test_a_model_call_leaves_exactly_one_row():
    ex, provider = executor()
    call(ex)
    assert provider.calls == 1
    assert len(ex.steps) == 1
    row = ex.steps[0]
    assert (row.decision, row.tool, row.node) == ("allow", "model.complete:deep", "extract")
    assert (row.prompt_tokens, row.completion_tokens) == (10, 5)
    assert row.run_id == "run-1"


def test_a_denied_call_never_reaches_the_provider_but_still_leaves_a_row():
    ex, provider = executor()
    with pytest.raises(Denied):
        call(ex, tool="model.complete:cheap")  # extract holds deep only (D39)
    assert provider.calls == 0
    assert ex.steps[0].decision == "deny:capability"


def test_a_budget_trip_denies_and_records_the_ceiling():
    ex, provider = executor(max_tokens=1)
    with pytest.raises(Denied):
        call(ex)
    assert provider.calls == 0
    assert ex.steps[0].decision == "deny:budget:tokens"


def test_every_row_carries_the_decide_stamps():
    ex, _ = executor()
    call(ex)
    row = ex.steps[0]
    assert row.decide_version and row.checks_applied == "capability,budget"


def test_a_provider_failure_settles_at_the_reservation_and_marks_the_usage_estimated():
    ex, _ = executor(FakeProvider(fail=ProviderError("boom")))
    with pytest.raises(CallFailed, match="boom"):
        call(ex)
    row = ex.steps[0]
    assert row.error == "boom"
    assert row.usage_estimated is True
    assert ex.ledger.tokens > 0


def test_an_unpriced_call_reports_no_notional_rather_than_zero():
    ex, _ = executor(FakeProvider(cost=UNPRICED))
    call(ex)
    assert ex.steps[0].usd_notional is None


def test_a_priced_call_passes_a_max_usd_ceiling_it_fits_under():
    """The half nobody asserted: the ceiling must be reachable, not only deniable.

    The executor reserved `args['usd_estimate']`, which no node has ever set, so every call under a
    max_usd ceiling denied as budget:unpriced and the ceiling could only ever refuse. That is the
    R117 shape - a control with a green test for its denial and no test for its pass. The adapter
    holds the rate card, so it prices the pending call.
    """
    ex, provider = executor(FakeProvider(cost=PRICED), max_usd=1.0)
    call(ex)
    assert provider.calls == 1
    assert ex.steps[0].decision == "allow"


def test_an_unpriced_call_under_a_ceiling_is_still_denied():
    ex, provider = executor(FakeProvider(cost=UNPRICED), max_usd=1.0)
    with pytest.raises(Denied, match="unpriced"):
        call(ex)
    assert provider.calls == 0


def test_a_degradation_is_stamped_on_the_row():
    ex, _ = executor(FakeProvider(degraded=["no_system_role"]))
    call(ex)
    assert ex.steps[0].degraded_capability == "no_system_role"


def test_the_proxy_carries_node_identity_and_does_not_filter():
    ex, _ = executor()
    proxy = ex.proxy("extract")
    with scope(run_id="run-1"):
        asyncio.run(proxy.call("model.complete:deep", **CALL_ARGS))
    assert ex.steps[0].node == "extract"

    denied = ex.proxy("summarize")
    with pytest.raises(Denied), scope(run_id="run-1"):
        asyncio.run(denied.call("model.complete:deep", **CALL_ARGS))  # summarize holds cheap only


def test_capabilities_are_declared_per_node():
    assert CAPABILITIES["extract"] == frozenset({"model.complete:deep"})
    assert "model.complete:cheap" not in CAPABILITIES["extract"]


def test_an_auth_failure_is_fatal_not_a_per_unit_failure():
    """A bad key fails every call identically; holding each section in turn learns one fact slowly."""
    ex, _ = executor(FakeProvider(fail=ProviderError("Invalid API Key", status=401)))
    with pytest.raises(CallFailed) as exc:
        call(ex)
    assert exc.value.fatal is True


def test_an_ordinary_provider_failure_is_not_fatal():
    ex, _ = executor(FakeProvider(fail=ProviderError("upstream hiccup", status=503)))
    with pytest.raises(CallFailed) as exc:
        call(ex)
    assert exc.value.fatal is False


def test_an_unschedulable_reservation_leaves_a_row_and_is_fatal():
    """A request bigger than the whole per-minute ceiling can never be scheduled.

    It must still leave a run_step: a failure visible only in stdout is a failure the hub cannot
    account for.
    """
    from src.providers.limits import LimitError

    ex, _ = executor(FakeProvider(fail=LimitError("single request needs ~8950 tokens")))
    with pytest.raises(CallFailed) as exc:
        call(ex)
    assert exc.value.fatal is True
    assert exc.value.unschedulable is True
    assert len(ex.steps) == 1
    assert "8950" in (ex.steps[0].error or "")
