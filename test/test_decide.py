"""The chokepoint: fixed order, capability first, and every unbuilt check still visible."""

from __future__ import annotations

import inspect

from src.mediation import decide as decide_module
from src.mediation.decide import CHECKS_APPLIED, DECIDE_VERSION, CallContext, decide

CHEAP = frozenset({"model.complete:cheap"})


def ctx(**overrides) -> CallContext:
    base = {"node": "extract", "tool": "model.complete:cheap", "args": {}, "capabilities": CHEAP}
    return CallContext(**(base | overrides))


def test_a_held_capability_is_allowed():
    assert decide(ctx()).decision == "allow"


def test_a_tool_the_node_does_not_hold_is_denied():
    assert decide(ctx(tool="model.complete:deep")).decision == "deny:capability"


def test_capability_is_checked_before_budget():
    """A denied call never reaches the lease, so an injected model cannot burn budget probing."""
    d = decide(ctx(tool="model.complete:deep", capabilities=CHEAP, budget_remaining=False))
    assert d.decision == "deny:capability"


def test_a_tripped_budget_denies():
    assert decide(ctx(budget_remaining=False)).decision == "deny:budget"


def test_fetch_is_allowed_only_on_a_byte_identical_operator_target():
    caps = frozenset({"fetch"})
    target = "https://arxiv.org/abs/1706.03762"
    assert decide(ctx(tool="fetch", capabilities=caps, args={"target": target}, operator_target=target)).decision == "allow"
    assert decide(ctx(tool="fetch", capabilities=caps, args={"target": target + "v2"}, operator_target=target)).decision == "deny:egress"
    assert decide(ctx(tool="fetch", capabilities=caps, args={"target": target}, operator_target=None)).decision == "deny:egress"


def test_approve_is_always_an_approval_never_an_allow():
    d = decide(ctx(tool="approve", capabilities=frozenset({"approve"})))
    assert d.decision == "needs_approval"


def test_every_decision_carries_its_stamps():
    d = decide(ctx())
    assert (d.decide_version, d.checks_applied) == (DECIDE_VERSION, CHECKS_APPLIED)
    assert decide(ctx(budget_remaining=False)).checks_applied == CHECKS_APPLIED


def test_all_six_checks_are_present_in_order():
    """D24: an unbuilt control is visible in the function, never absent from it."""
    source = inspect.getsource(decide_module.decide)
    positions = [source.index(f"# {n}.") for n in range(1, 7)]
    assert positions == sorted(positions)
    assert source.count("unbuilt(") == 3


def test_the_unbuilt_checks_name_their_phase():
    source = inspect.getsource(decide_module.decide)
    assert 'unbuilt("schema", phase="P2")' in source
    assert 'unbuilt("identity", phase="P2")' in source
    assert 'unbuilt("loop", phase="P3")' in source
