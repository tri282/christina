"""The chokepoint: fixed order, capability first, and every unbuilt check still visible."""

from __future__ import annotations

import inspect

import pytest
from pydantic import BaseModel

from src.mediation import decide as decide_module
from src.mediation.decide import CHECKS_APPLIED, DECIDE_VERSION, CallContext, decide

CHEAP = frozenset({"model.complete:cheap"})


class _AnyArgs(BaseModel):
    """A permissive stand-in schema: decide() tests exercise steps other than 2 by default."""

    model_config = {"extra": "allow"}


class _IdArgs(BaseModel):
    id: int


class _PaperIdArgs(BaseModel):
    paper_id: int


def ctx(**overrides) -> CallContext:
    base = {
        "node": "extract", "tool": "model.complete:cheap", "args": {}, "capabilities": CHEAP,
        "schema": _AnyArgs,
    }
    return CallContext(**(base | overrides))


def test_a_held_capability_is_allowed():
    assert decide(ctx()).decision == "allow"


def test_a_tool_the_node_does_not_hold_is_denied():
    assert decide(ctx(tool="model.complete:deep")).decision == "deny:capability"


def test_capability_is_checked_before_budget():
    """A denied call never reaches the lease, so an injected model cannot burn budget probing."""
    d = decide(ctx(tool="model.complete:deep", capabilities=CHEAP, budget_remaining=False))
    assert d.decision == "deny:capability"


def test_a_tool_with_no_registered_schema_is_denied_schema():
    """D95: a tool with no argument model is deny:schema, closing the unknown_tool no-row path."""
    assert decide(ctx(schema=None)).decision == "deny:schema"


def test_a_malformed_argument_is_denied_schema():
    assert decide(ctx(schema=_IdArgs, args={"id": "not an int"})).decision.startswith("deny:schema")


def test_schema_validation_is_strict_lax_coercion_is_a_deny():
    """Operator choice: strict=True, so "147" -> 147 coercion is a deny, not a silent pass."""
    assert decide(ctx(schema=_IdArgs, args={"id": "147"})).decision.startswith("deny:schema")
    assert decide(ctx(schema=_IdArgs, args={"id": 147})).decision == "allow"


def test_a_tripped_budget_denies():
    assert decide(ctx(budget_remaining=False)).decision == "deny:budget"


def test_fetch_is_allowed_only_on_a_byte_identical_operator_target():
    caps = frozenset({"fetch"})
    target = "https://arxiv.org/abs/1706.03762"

    class _FetchArgs(BaseModel):
        target: str

    def fetch_ctx(**over):
        return ctx(tool="fetch", capabilities=caps, schema=_FetchArgs, **over)

    assert decide(fetch_ctx(args={"target": target}, operator_target=target)).decision == "allow"
    assert decide(fetch_ctx(args={"target": target + "v2"}, operator_target=target)).decision == "deny:egress"
    assert decide(fetch_ctx(args={"target": target}, operator_target=None)).decision == "deny:egress"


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
    assert source.count("unbuilt(") == 1


def test_the_unbuilt_check_names_its_phase():
    source = inspect.getsource(decide_module.decide)
    assert 'unbuilt("loop", phase="P3")' in source


@pytest.mark.parametrize(
    ("tool", "arg_name"),
    [("get_paper", "id"), ("get_claim", "id"), ("get_span", "id"), ("get_digest", "paper_id")],
)
def test_an_unissued_id_is_denied_identity(tool, arg_name):
    """D105: a node carrying state_ids must have issued an id itself, this session, first."""
    caps = frozenset({tool})
    schema = _PaperIdArgs if arg_name == "paper_id" else _IdArgs
    d = decide(ctx(node="mcp.granular", tool=tool, capabilities=caps, schema=schema,
                    args={arg_name: 5}, state_ids={}))
    assert d.decision == "deny:identity"


def test_an_issued_id_is_allowed_after_a_result_issued_it():
    caps = frozenset({"get_span"})
    kind = {"get_span": "span"}["get_span"]
    d = decide(ctx(node="mcp.granular", tool="get_span", capabilities=caps, schema=_IdArgs,
                    args={"id": 5}, state_ids={kind: frozenset({5})}))
    assert d.decision == "allow"


def test_a_node_with_no_run_state_is_exempt_from_step_3():
    """An ingest node's ids arrive by construction elsewhere; state_ids=None (not {}) is the
    signal that step 3 does not apply to it (D96 ruling 3)."""
    caps = frozenset({"get_span"})
    d = decide(ctx(node="extract", tool="get_span", capabilities=caps, schema=_IdArgs,
                    args={"id": 5}, state_ids=None))
    assert d.decision == "allow"


class _OptionalPaperIdArgs(BaseModel):
    query: str
    paper_id: int | None = None


@pytest.mark.parametrize(
    ("args", "issued", "expected"),
    [
        ({"query": "x"}, {}, "allow"),
        ({"query": "x", "paper_id": None}, {}, "allow"),
        ({"query": "x", "paper_id": 5}, {}, "deny:identity"),
        ({"query": "x", "paper_id": 5}, {"paper": frozenset({5})}, "allow"),
    ],
)
def test_an_optional_id_is_checked_only_when_present(args, issued, expected):
    """D105 + P2 amendment R2: an absent optional id is not an identity claim; a present one is."""
    d = decide(ctx(node="mcp.granular", tool="search_hub", capabilities=frozenset({"search_hub"}),
                   schema=_OptionalPaperIdArgs, args=args, state_ids=issued))
    assert d.decision == expected
