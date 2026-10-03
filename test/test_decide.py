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
    """D24: an unbuilt control is visible in the function, never absent from it - step 4 (loop)
    went live under D112/p3.1, so none remain unbuilt."""
    source = inspect.getsource(decide_module.decide)
    positions = [source.index(f"# {n}.") for n in range(1, 7)]
    assert positions == sorted(positions)
    assert source.count("unbuilt(") == 0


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


# --- step 4: the per-worker repeat memo (D112) ---------------------------------------------------


def test_loop_none_means_step_4_does_not_apply():
    """No worker trajectory carried (an ingest or plan/judge/synthesize call): a repeated key is
    an ordinary allow, never a memo hit."""
    d = decide(ctx(call_key=("get_span", "h1"), prior_calls=(("get_span", "h1"),), loop_n=None))
    assert d.decision == "allow"


def test_a_first_seen_key_is_an_ordinary_allow():
    d = decide(ctx(call_key=("get_span", "h1"), prior_calls=(), loop_n=3))
    assert d.decision == "allow"


def test_a_repeated_key_under_the_threshold_is_allow_memo():
    d = decide(ctx(call_key=("get_span", "h1"), prior_calls=(("get_span", "h1"),), memo_hits=0, loop_n=3))
    assert d.decision == "allow:memo"


def test_a_repeated_key_at_the_threshold_is_deny_loop():
    d = decide(ctx(call_key=("get_span", "h1"), prior_calls=(("get_span", "h1"),), memo_hits=2, loop_n=3))
    assert d.decision == "deny:loop"


def test_step_1_denial_never_reaches_step_5():
    """capability first: a call the node does not even hold is deny:capability, not deny:budget,
    even though budget_remaining=False would also deny it (order is the point)."""
    d = decide(ctx(tool="model.complete:deep", capabilities=CHEAP, budget_remaining=False, loop_n=3))
    assert d.decision == "deny:capability"


def test_step_4_denial_never_reaches_the_budget_lease():
    """A loop-detected call is denied before the budget check runs, even with budget exhausted."""
    d = decide(ctx(call_key=("get_span", "h1"), prior_calls=(("get_span", "h1"),), memo_hits=2,
                    loop_n=3, budget_remaining=False))
    assert d.decision == "deny:loop"


def test_decide_version_and_checks_applied_stamp_p3_3():
    assert DECIDE_VERSION == "p3.3"
    assert CHECKS_APPLIED.split(",") == ["capability", "schema", "identity", "loop", "budget", "egress"]


def test_id_arg_kind_covers_every_id_bearing_field_in_the_registered_schemas():
    """A new tool with an id-shaped argument that nobody adds to `ID_ARG_KIND` would silently skip
    step 3 (D105) - this reflects over the real registered schemas rather than trusting the list to
    stay in sync by hand."""
    from src.mcp.models import CONSULT_SCHEMAS, GRANULAR_SCHEMAS

    for tool, schema in (GRANULAR_SCHEMAS | CONSULT_SCHEMAS).items():
        for name in schema.model_fields:
            if name == "id" or name.endswith("_id"):
                assert tool in decide_module.ID_ARG_KIND, f"{tool}.{name} is id-shaped, not in ID_ARG_KIND"
                assert decide_module.ID_ARG_KIND[tool][0] == name


# --- step 6: the approval and the spawn (D116) -------------------------------------------------

SPAWN = frozenset({"ingest.spawn"})


def test_approve_needs_approval_even_for_a_target_named_in_the_proposal():
    d = decide(ctx(tool="approve", capabilities=frozenset({"approve"}), args={"targets": ["1706.03762"]},
                   operator_target="1706.03762", approved_targets=frozenset({"1706.03762"})))
    assert d.decision == "needs_approval"


def test_spawn_is_approved_only_for_a_target_in_the_approved_set():
    approved = frozenset({"1706.03762"})
    assert decide(ctx(tool="ingest.spawn", capabilities=SPAWN, args={"target": "1706.03762"},
                      approved_targets=approved)).decision == "approved"
    assert decide(ctx(tool="ingest.spawn", capabilities=SPAWN, args={"target": "2403.00001"},
                      approved_targets=approved)).decision == "rejected"
    # Byte-identical, not "the same paper": a prefixed form of an approved id is still rejected.
    assert decide(ctx(tool="ingest.spawn", capabilities=SPAWN, args={"target": "arxiv:1706.03762"},
                      approved_targets=approved)).decision == "rejected"


def test_spawn_is_rejected_when_no_approved_set_is_bound():
    """An executor that is not a consult resume carries `approved_targets=None`."""
    d = decide(ctx(tool="ingest.spawn", capabilities=SPAWN, args={"target": "1706.03762"}))
    assert d.decision == "rejected"


def test_spawn_needs_the_capability_before_the_approved_set_counts():
    d = decide(ctx(tool="ingest.spawn", capabilities=CHEAP, args={"target": "1706.03762"},
                   approved_targets=frozenset({"1706.03762"})))
    assert d.decision == "deny:capability"


def test_a_tripped_budget_denies_a_spawn_before_step_6():
    d = decide(ctx(tool="ingest.spawn", capabilities=SPAWN, args={"target": "1706.03762"},
                   approved_targets=frozenset({"1706.03762"}), budget_remaining=False))
    assert d.decision == "deny:budget"


def test_approved_and_rejected_are_stamped_p3_3():
    for target in ("1706.03762", "2403.00001"):
        d = decide(ctx(tool="ingest.spawn", capabilities=SPAWN, args={"target": target},
                       approved_targets=frozenset({"1706.03762"})))
        assert d.decide_version == "p3.3"


# --- D194, D195: the metadata lookup and list-form identity ---------------------------------------------


def _executor_ctx(node: str, tool: str, args: dict, **overrides) -> CallContext:
    from src.mediation.executor import CAPABILITIES, DEFAULT_SCHEMAS

    return ctx(node=node, tool=tool, args=args, capabilities=CAPABILITIES.get(node, frozenset()),
               schema=DEFAULT_SCHEMAS.get(tool), **overrides)


LOOKUP = {"query": "attention is all you need"}
ENRICH = {"arxiv_id": "1706.03762", "title": "Attention Is All You Need"}


def test_discover_holds_only_lookup_and_approve_lookup_holds_both():
    from src.mediation.executor import CAPABILITIES

    assert CAPABILITIES["discover"] == frozenset({"paper.lookup"})
    assert CAPABILITIES["approve.lookup"] == frozenset({"paper.lookup", "paper.enrich"})
    assert [n for n, caps in CAPABILITIES.items() if caps & {"paper.lookup", "paper.enrich"}] == [
        "discover", "approve.lookup",
    ]
    assert decide(_executor_ctx("discover", "paper.lookup", LOOKUP)).decision == "allow"
    assert decide(_executor_ctx("discover", "paper.enrich", ENRICH)).decision == "deny:capability"
    assert decide(_executor_ctx("approve.lookup", "paper.enrich", ENRICH)).decision == "allow"


@pytest.mark.parametrize("node", ["worker", "retrieve", "mcp.granular", "screen", "propose", "pick"])
@pytest.mark.parametrize(("tool", "args"), [("paper.lookup", LOOKUP), ("paper.enrich", ENRICH)])
def test_every_other_node_asking_for_the_lookup_is_denied_capability(node, tool, args):
    assert decide(_executor_ctx(node, tool, args)).decision == "deny:capability"


@pytest.mark.parametrize(("tool", "args"), [
    ("paper.lookup", {"query": "x" * 121}),
    ("paper.lookup", {"query": "ab"}),
    ("paper.lookup", {"query": "caf\u00e9 society"}),
    ("paper.lookup", {"query": "attention", "host": "evil.example"}),
    ("paper.enrich", {"arxiv_id": "1706.03762 OR x", "title": "t"}),
    ("paper.enrich", {"arxiv_id": "1706.03762", "title": "line\nbreak"}),
    ("paper.enrich", {"arxiv_id": "1706.03762"}),
])
def test_step_2_bounds_the_lookup_arguments(tool, args):
    node = "approve.lookup"
    assert decide(_executor_ctx(node, tool, args)).decision.startswith("deny:schema")


def test_step_6_allows_the_lookup_explicitly_after_the_budget():
    source = inspect.getsource(decide_module.decide)
    egress = source[source.index("# 6."):]
    assert '("paper.lookup", "paper.enrich")' in egress
    assert {"paper.lookup", "paper.enrich"} <= decide_module.EGRESS_TOOLS
    denied = decide(_executor_ctx("discover", "paper.lookup", LOOKUP, budget_remaining=False))
    assert denied.decision == "deny:budget"


APPROVE = frozenset({"approve"})


def test_list_form_identity_every_target_issued_reaches_the_approval():
    d = decide(ctx(node="approve", tool="approve", capabilities=APPROVE, args={"targets": ["1706.03762", "1409.3215"]},
                   state_ids={"arxiv": frozenset({"1706.03762", "1409.3215", "2005.11401"})}))
    assert d.decision == "needs_approval"


def test_list_form_identity_one_unissued_target_denies_the_whole_call():
    d = decide(ctx(node="approve", tool="approve", capabilities=APPROVE, args={"targets": ["1706.03762", "2403.00001"]},
                   state_ids={"arxiv": frozenset({"1706.03762"}), "paper": frozenset({1})}))
    assert d.decision == "deny:identity"
