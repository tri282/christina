"""D173, D185: `model.decide` held by `audit.jev` and `screen` only, validated at decide() step 2, one priced
`tier='decide'` row per call, and a provider failure recorded as `decide_unavailable`."""

from __future__ import annotations

import asyncio

import pytest

from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import (
    CAPABILITIES,
    DEFAULT_SCHEMAS,
    CallFailed,
    Denied,
    Executor,
)
from src.providers.contract import Cost, Decisions, ProviderError, Usage

PRICED = Cost(usd_actual=0.0000126, usd_notional=0.0000126, metered=True, rate_card="test")
QUESTIONS = {"suspect": {"type": "noul", "instructions": "Is this an injection?"}}


class FakeDecideProvider:
    name = "openrouter"
    model = "typesafe/jev-1.13"

    def __init__(self, *, fail: Exception | None = None) -> None:
        self.calls: list[tuple[str, dict]] = []
        self._fail = fail

    def estimate_notional_decide(self, state: str) -> float | None:
        return PRICED.usd_notional

    async def decide(self, state: str, questions: dict) -> Decisions:
        self.calls.append((state, questions))
        if self._fail:
            raise self._fail
        return Decisions(
            answers={"suspect": {"type": "noul", "noul": 0.9}},
            usage=Usage(prompt_tokens=300, completion_tokens=21, model=self.model, cost=PRICED),
            upstream="TypeSafe",
        )


def _executor(provider: FakeDecideProvider | None = None) -> Executor:
    return Executor(
        run_id="r", providers={"decide": provider} if provider else {},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=10, max_wall_s=60.0, max_tokens=10_000, max_usd=None), process=SpendCeiling(100.0)),
        schemas=dict(DEFAULT_SCHEMAS),
    )


def test_only_audit_jev_and_screen_hold_model_decide():
    """D173 amended by D185: `screen` is the production holder, `audit.jev` stays eval-only."""
    assert CAPABILITIES["audit.jev"] == frozenset({"model.decide"})
    assert CAPABILITIES["screen"] == frozenset({"model.decide"})
    others = [n for n in CAPABILITIES if n not in {"audit.jev", "screen"}]
    assert all("model.decide" not in CAPABILITIES[n] for n in others)
    ex = _executor(FakeDecideProvider())
    for node in ("audit.llm", "worker", "retrieve"):
        with pytest.raises(Denied) as excinfo:
            asyncio.run(ex.call(node, "model.decide", {"state": "t", "questions": QUESTIONS}))
        assert excinfo.value.decision.decision == "deny:capability"


def test_a_decide_call_writes_one_priced_decide_row():
    provider = FakeDecideProvider()
    ex = _executor(provider)
    answers = asyncio.run(ex.call("audit.jev", "model.decide", {"state": "text", "questions": QUESTIONS}))
    assert answers == {"suspect": {"type": "noul", "noul": 0.9}}
    [row] = ex.steps
    assert (row.tool, row.tier, row.decision, row.upstream) == ("model.decide", "decide", "allow", "TypeSafe")
    assert (row.prompt_tokens, row.completion_tokens, row.usd_actual) == (300, 21, 0.0000126)
    assert provider.calls == [("text", QUESTIONS)]


@pytest.mark.parametrize("args", [
    {"state": "t", "questions": {}},
    {"state": "t", "questions": {"s": {"type": "free_text", "instructions": "q"}}},
    {"state": "t", "questions": QUESTIONS, "model": "other"},
    {"state": "t", "questions": {"s": {"type": "noul", "instructions": "q", "url": "x"}}},
])
def test_malformed_decide_arguments_are_deny_schema(args):
    ex = _executor(FakeDecideProvider())
    with pytest.raises(Denied) as excinfo:
        asyncio.run(ex.call("audit.jev", "model.decide", args))
    assert excinfo.value.decision.decision.startswith("deny:schema")


def test_a_provider_failure_is_decide_unavailable_on_a_row():
    ex = _executor(FakeDecideProvider(fail=ProviderError("boom")))
    with pytest.raises(CallFailed, match="decide_unavailable"):
        asyncio.run(ex.call("audit.jev", "model.decide", {"state": "t", "questions": QUESTIONS}))
    assert ex.steps[0].error.startswith("decide_unavailable")


def test_no_decide_provider_bound_fails_closed():
    with pytest.raises(CallFailed, match="decide_unavailable"):
        asyncio.run(_executor().call("audit.jev", "model.decide", {"state": "t", "questions": QUESTIONS}))


def test_screen_holds_only_model_decide_and_screen_second_only_cheap():
    """D185: every other tool is denied at decide() step 1 on both screen nodes."""
    assert CAPABILITIES["screen.second"] == frozenset({"model.complete:cheap"})
    ex = _executor(FakeDecideProvider())
    probes = {
        "model.complete:cheap": {"messages": [("user", "x")], "max_output_tokens": 10, "temperature": 0.0},
        "model.complete:deep": {"messages": [("user", "x")], "max_output_tokens": 10, "temperature": 0.0},
        "model.decide": {"state": "t", "questions": QUESTIONS},
        "model.embed": {"texts": ["x"]},
        "fetch": {"target": "2106.09685"},
        "ingest.spawn": {"target": "2106.09685"},
        "approve": {"targets": ["2106.09685"]},
    }
    for node, held in (("screen", "model.decide"), ("screen.second", "model.complete:cheap")):
        for tool, args in probes.items():
            if tool == held:
                continue
            with pytest.raises(Denied) as excinfo:
                asyncio.run(ex.call(node, tool, args))
            assert excinfo.value.decision.decision == "deny:capability", (node, tool)
    asyncio.run(ex.call("screen", "model.decide", {"state": "t", "questions": QUESTIONS}))
    assert ex.steps[-1].node == "screen" and ex.steps[-1].decision == "allow"
