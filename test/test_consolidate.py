"""The `consolidate` node: tier 1 -> 2 -> 3, D52 wiring, the partial/budget-trip skip (D44, D47).

`ScriptedProvider` returns canned tier-2/tier-3 responses keyed by which schema a call carries
(`clusters` vs `text`), enough to script keep_one/merge/split and a D52 reject with no real model.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field

from src.ingest.consolidate import ARM_LISTING, ARM_TIER1_ONLY, consolidate
from src.ingest.state import RunState
from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import Executor
from src.providers.contract import FREE, Capabilities, Response, Usage
from src.providers.fake import FAKE_CAPS


@dataclass
class ScriptedProvider:
    """Pops one canned response per call, keyed by schema shape: `clusters` -> the listing call,
    `text` -> a merge call. Exhausting a queue is a test bug, not a runtime fallback."""

    cluster_responses: list[dict] = field(default_factory=list)
    merge_responses: list[dict] = field(default_factory=list)
    name: str = "scripted"
    model: str = "scripted-1"
    caps: Capabilities = field(default_factory=lambda: FAKE_CAPS)

    def __post_init__(self) -> None:
        self._cluster_i = 0
        self._merge_i = 0

    def estimate_notional(self, req):
        return 0.0

    async def complete(self, req) -> Response:
        properties = (req.output_schema or {}).get("properties", {})
        if "clusters" in properties:
            payload = self.cluster_responses[self._cluster_i]
            self._cluster_i += 1
        else:
            payload = self.merge_responses[self._merge_i]
            self._merge_i += 1
        rendered = json.dumps(payload)
        return Response(
            text=rendered,
            usage=Usage(prompt_tokens=10, completion_tokens=10, model=self.model, cost=FREE),
            finish_reason="stop",
            parsed=payload,
        )


def _executor(provider, *, max_tokens: int = 200_000) -> Executor:
    ledger = BudgetLedger(TrajectoryBudget(max_steps=50, max_wall_s=60.0, max_tokens=max_tokens, max_usd=None))
    return Executor(run_id="r1", providers={"cheap": provider, "deep": provider}, ledger=ledger)


def _state(claim_texts: list[str]) -> RunState:
    return RunState(
        run_id="r1", target="paper:1", source="local", source_format="pdf", paper_id=1,
        entry="consolidate", run_kind="eval", claim_texts=claim_texts,
    )


CLAIMS = [
    "System A processes 10 items per second.",
    "System A can process ten items every second.",
    "The pipeline reduces latency by using a cache.",
    "Because of the cache, tail latency drops significantly.",
    "The model requires GPU memory of 8 GB.",
    "Training took 3 days on 8 GPUs.",
]


def _run(state, executor, arm):
    return asyncio.run(consolidate(state, executor, arm=arm, max_output_tokens=1024, temperature=0.0))


def test_tier1_only_arm_makes_no_model_call():
    state = _state(CLAIMS)
    executor = _executor(ScriptedProvider())
    _run(state, executor, ARM_TIER1_ONLY)
    assert executor.steps == []
    assert state.findings == []  # no near-verbatim pair among CLAIMS


def test_listing_arm_exercises_keep_one_merge_split_and_a_d52_reject():
    cluster_response = {
        "clusters": [
            {"indices": [0, 1], "shape": "same_idea", "decision": "keep_one", "canonical_index": 0},
            {"indices": [2, 3], "shape": "complementary", "decision": "merge", "canonical_index": -1},
            {"indices": [4, 5], "shape": "same_idea", "decision": "split", "canonical_index": -1},
            # out-of-range index -> unresolved_support (D52 item 1), never a partial insert
            {"indices": [0, 99], "shape": "same_idea", "decision": "keep_one", "canonical_index": 0},
        ]
    }
    merge_response = {"text": "Using a cache reduces latency and cuts tail latency significantly."}
    provider = ScriptedProvider(cluster_responses=[cluster_response], merge_responses=[merge_response])
    state = _state(CLAIMS)
    executor = _executor(provider)

    _run(state, executor, ARM_LISTING)

    kinds = sorted((f.kind, f.tier) for f in state.findings)
    assert kinds == [("dedupe", 2), ("merge", 3)]

    keep_one = next(f for f in state.findings if f.kind == "dedupe")
    assert keep_one.canonical_claim_index == 0
    assert keep_one.claim_indices == [0, 1]

    merged = next(f for f in state.findings if f.kind == "merge")
    assert merged.text == merge_response["text"]
    assert merged.claim_indices == [2, 3]
    assert merged.canonical_claim_index is None

    # split -> no finding; the out-of-range cluster -> a reject, not a silent drop
    reasons = [r.kind for r in state.rejects]
    assert "unresolved_support" in reasons

    # every consolidate model call left a run_step naming the tier and the prompt
    assert executor.steps  # at least the listing call and the one merge call
    for step in executor.steps:
        assert step.tier == "deep"
        assert step.prompt_id in {"cluster", "merge"}


def test_a_number_the_support_does_not_carry_is_rejected():
    """D52 item 2: `number_not_in_support`, never a partial insert."""
    cluster_response = {
        "clusters": [
            {"indices": [2, 3], "shape": "complementary", "decision": "merge", "canonical_index": -1},
        ]
    }
    merge_response = {"text": "The cache cuts tail latency by 30%, a number neither claim states."}
    provider = ScriptedProvider(cluster_responses=[cluster_response], merge_responses=[merge_response])
    state = _state(CLAIMS)
    executor = _executor(provider)

    _run(state, executor, ARM_LISTING)

    assert state.findings == []
    assert [r.kind for r in state.rejects] == ["number_not_in_support"]


def test_a_partial_paper_commits_zero_findings_and_a_skip_marker():
    state = _state(CLAIMS)
    state.status = "partial"
    executor = _executor(ScriptedProvider())

    _run(state, executor, ARM_LISTING)

    assert state.findings == []
    assert len(executor.steps) == 1
    assert executor.steps[0].tool == "consolidate:skipped-partial"
    assert executor.steps[0].node == "consolidate"


def test_a_budget_trip_mid_tier_keeps_findings_built_so_far():
    cluster_response = {
        "clusters": [
            {"indices": [2, 3], "shape": "complementary", "decision": "merge", "canonical_index": -1},
        ]
    }
    provider = ScriptedProvider(cluster_responses=[cluster_response], merge_responses=[{"text": "never reached"}])
    state = _state(CLAIMS)
    # One call's worth of tokens only: the listing call leases fine, the merge call trips.
    executor = _executor(provider, max_tokens=1)

    _run(state, executor, ARM_LISTING)

    assert state.findings == []  # the merge call never landed; nothing to commit from tier 3
    assert executor.ledger.tripped == "tokens"


def test_a_tier1_cluster_reaches_tier_2_as_its_canonical_and_is_absorbed():
    """D44: tier 2 sees a tier-1 cluster as one unit (its longer member). When tier 2 folds that
    unit into a wider cluster, the finding carries the whole tier-1 cluster and the tier-1 finding
    goes: one idea, one finding."""
    claims = [
        "Beam search beats best-of-N at low budgets.",
        "We find that beam search beats best-of-N at low budgets.",
        "At small compute budgets, beam search is the stronger strategy.",
        "Training took 3 days on 8 GPUs.",
    ]
    provider = ScriptedProvider(
        cluster_responses=[{"clusters": [
            {"indices": [1, 2], "shape": "same_idea", "decision": "keep_one", "canonical_index": 1},
        ]}],
    )
    state = _run(_state(claims), _executor(provider), ARM_LISTING)

    assert [(f.tier, f.claim_indices, f.canonical_claim_index) for f in state.findings] == [(2, [0, 1, 2], 1)]


def test_a_tier1_member_that_is_not_the_canonical_is_not_shown_to_tier_2():
    claims = [
        "Beam search beats best-of-N at low budgets.",
        "We find that beam search beats best-of-N at low budgets.",
        "Training took 3 days on 8 GPUs.",
    ]
    provider = ScriptedProvider(
        cluster_responses=[{"clusters": [
            {"indices": [0, 2], "shape": "same_idea", "decision": "keep_one", "canonical_index": 0},
        ]}],
    )
    state = _run(_state(claims), _executor(provider), ARM_LISTING)

    assert [(f.tier, f.claim_indices) for f in state.findings] == [(1, [0, 1])]
    assert [r.kind for r in state.rejects] == ["unresolved_support"]


def test_an_empty_merge_is_a_schema_reject_not_a_number_reject():
    provider = ScriptedProvider(
        cluster_responses=[{"clusters": [
            {"indices": [2, 3], "shape": "complementary", "decision": "merge", "canonical_index": -1},
        ]}],
        merge_responses=[{"text": "  "}],
    )
    state = _run(_state(CLAIMS), _executor(provider), ARM_LISTING)

    assert state.findings == []
    assert [r.kind for r in state.rejects] == ["schema_invalid"]


def test_a_keep_one_whose_canonical_drops_a_members_number_becomes_a_merge():
    """D58: a dedupe quotes one member, so every member's numbers must be in it."""
    claims = [
        "The reranked system reaches 36.5 BLEU, close to the best result.",
        "We obtain 36.5 BLEU, improving the baseline by 3.2 points.",
        "Training took 3 days on 8 GPUs.",
    ]
    provider = ScriptedProvider(
        cluster_responses=[{"clusters": [
            {"indices": [0, 1], "shape": "same_idea", "decision": "keep_one", "canonical_index": 0},
        ]}],
        merge_responses=[{"text": "The reranked system reaches 36.5 BLEU, 3.2 points over the baseline."}],
    )
    state = _run(_state(claims), _executor(provider), ARM_LISTING)

    assert [(f.kind, f.tier, f.claim_indices) for f in state.findings] == [("merge", 3, [0, 1])]


def test_a_keep_one_whose_canonical_carries_every_number_stays_a_dedupe():
    claims = [
        "We obtain 36.5 BLEU, improving the baseline by 3.2 points.",
        "The reranked system reaches 36.5 BLEU.",
        "Training took 3 days on 8 GPUs.",
    ]
    provider = ScriptedProvider(
        cluster_responses=[{"clusters": [
            {"indices": [0, 1], "shape": "same_idea", "decision": "keep_one", "canonical_index": 0},
        ]}],
    )
    state = _run(_state(claims), _executor(provider), ARM_LISTING)

    assert [(f.kind, f.canonical_claim_index) for f in state.findings] == [("dedupe", 0)]
