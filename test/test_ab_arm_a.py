"""P5 B0: the in-process arm A driver - one `kind='eval', eval_arm='p5-batch'` parent run, one
`ask_hub(..., eval_arm='A')` call per question, sequential, question in, run_id out."""

from __future__ import annotations

import asyncio
import json

from eval.ab_arm_a import open_batch_run, run_batch, run_question
from src.hub.runs import get_run
from test.test_consult import ScriptedProvider, _response
from test.test_mcp_consult import (  # noqa: F401
    _FakeSettings,
    _install_fake_wiring,
    full_hub,
)


def _cheap_and_deep():
    cheap = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": "q", "expected_evidence": "claim"}]}),
            _response(text="found nothing"),
            _response(parsed={"verdict": "sufficient", "gaps": []}),
        ]
    )
    synth = {"assertions": [{"text": "nothing found", "grounding": "model-knowledge", "citation_indices": []}], "citations": []}
    deep = ScriptedProvider([_response(parsed=synth)])
    return cheap, deep


def test_open_batch_run_stamps_the_p5_batch_metadata(full_hub):  # noqa: F811
    conn, *_ = full_hub
    run_id = open_batch_run(
        conn, set_version="setv1", mask_id="maskv1", seed=7, hub_base_hash="deadbeef",
        claude_version="2.1.283", model="claude-sonnet-5", code_rev="abc123",
    )
    row = get_run(conn, run_id)
    assert (row["kind"], row["eval_arm"], row["status"]) == ("eval", "p5-batch", "completed")
    meta = json.loads(row["output_json"])
    assert meta == {
        "set_version": "setv1", "mask_id": "maskv1", "seed": 7, "hub_base_hash": "deadbeef",
        "claude_version": "2.1.283", "model": "claude-sonnet-5",
    }


def test_run_question_stamps_eval_arm_a_and_returns_the_consult_run_id(monkeypatch, full_hub):  # noqa: F811
    conn, *_ = full_hub
    cheap, deep = _cheap_and_deep()
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=deep)
    parent_run_id = open_batch_run(
        conn, set_version="setv1", mask_id="maskv1", seed=7, hub_base_hash="deadbeef",
        claude_version="2.1.283", model="claude-sonnet-5", code_rev="abc123",
    )

    run_id = asyncio.run(
        run_question(conn, question="q", settings=_FakeSettings(), parent_run_id=parent_run_id, code_rev="abc123")
    )

    row = get_run(conn, run_id)
    assert (row["eval_arm"], row["parent_run_id"], row["kind"]) == ("A", parent_run_id, "consult")


def test_run_batch_is_sequential_and_returns_one_run_id_per_question(monkeypatch, full_hub):  # noqa: F811
    conn, *_ = full_hub

    def fake_wiring_factory(monkeypatch):
        cheap, deep = _cheap_and_deep()
        _install_fake_wiring(monkeypatch, cheap=cheap, deep=deep)

    # Two questions need two independent scripted providers - install fresh ones per call by
    # wrapping build_wiring so it re-scripts on every invocation.
    from src.mcp import consult as mcp_consult
    from src.mediation.budget import BudgetLedger, SpendCeiling
    from src.mediation.executor import Executor
    from src.mediation.wiring import Wiring

    def fake_build(*, run_id, budget, **_ignored):
        cheap, deep = _cheap_and_deep()
        return Wiring(
            executor=Executor(run_id=run_id, providers={"cheap": cheap, "deep": deep}, ledger=BudgetLedger(budget, process=SpendCeiling(100.0))),
            rate_card="test-rate-card", provider_name="fake",
        )

    monkeypatch.setattr(mcp_consult, "build_wiring", fake_build)

    run_ids = asyncio.run(
        run_batch(
            conn, questions=[{"id": "q1", "question": "a"}, {"id": "q2", "question": "b"}],
            settings=_FakeSettings(), code_rev="abc123", set_version="setv1", mask_id="maskv1",
            seed=7, hub_base_hash="deadbeef", claude_version="2.1.283", model="claude-sonnet-5",
        )
    )

    assert set(run_ids) == {"q1", "q2"}
    assert run_ids["q1"] != run_ids["q2"]
    for run_id in run_ids.values():
        row = get_run(conn, run_id)
        assert row["eval_arm"] == "A"
