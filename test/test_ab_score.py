"""P5 B0: the `cs1` scorer entry over both arms, and the mechanical evidence-table rows.

D131's winner: an unissued real span on an arm B run is `deny:identity`, exactly as on a live consult
run - not a second, parallel identity check that could drift from `decide()` step 3."""

from __future__ import annotations

import asyncio
import json

import pytest

from eval.ab_score import (
    CLASS_GROUP,
    NOT_COMPUTED,
    P5_AXIS_VERSION,
    ahead_verdict,
    classify_arm_a,
    disposition_correct,
    evidence_reached,
    mark_superseded,
    mechanical_row,
    score_arm_a_or_single_pass,
    score_arm_b,
    scored_run_ids,
)
from src.hub.models import RunStep
from src.hub.runs import append_steps, get_run, set_issued_ids, start_run
from src.mediation.budget import SpendCeiling
from test.test_mcp_consult import full_hub  # noqa: F401

VERSIONS = {"config_version": "c1", "prompt_set_version": "n/a", "code_rev": "abc123"}


def test_unissued_real_span_is_deny_identity_row(full_hub):  # noqa: F811
    conn, _paper_id, _claim_id, span_id = full_hub
    start_run(conn, run_id="armb-1", kind="eval", target="question:x", eval_arm="B", **VERSIONS)
    set_issued_ids(conn, "armb-1", json.dumps({"span": []}))  # this run never issued span_id
    output = {"citations": [{"span_id": span_id, "claim_id": None, "quote": "Attention is all you need"}]}
    conn.execute("UPDATE run SET output_json = ? WHERE id = 'armb-1'", (json.dumps(output),))
    conn.commit()

    scores = asyncio.run(score_arm_b(conn, "armb-1", process=SpendCeiling(100.0)))

    assert len(scores) == 1
    assert (scores[0].issued, scores[0].invalid_reason, scores[0].valid) == (False, "deny:identity", False)
    # The scorer's own get_span call landed on the arm B run as a `score` row.
    rows = conn.execute("SELECT node FROM run_step WHERE run_id = 'armb-1'").fetchall()
    assert [r["node"] for r in rows] == ["score"]


def test_issued_span_scores_like_arm_a(full_hub):  # noqa: F811
    conn, _paper_id, _claim_id, span_id = full_hub
    start_run(conn, run_id="armb-2", kind="eval", target="question:x", eval_arm="B", **VERSIONS)
    set_issued_ids(conn, "armb-2", json.dumps({"span": [span_id]}))
    output = {"citations": [{"span_id": span_id, "claim_id": None, "quote": "Attention is all you need"}]}
    conn.execute("UPDATE run SET output_json = ? WHERE id = 'armb-2'", (json.dumps(output),))
    conn.commit()

    scores = asyncio.run(score_arm_b(conn, "armb-2", process=SpendCeiling(100.0)))

    assert len(scores) == 1
    score = scores[0]
    assert (score.resolves, score.issued, score.quote_locates, score.valid) == (True, True, True, True)


def test_issued_ids_null_is_not_computed_never_a_two_term_valid(full_hub):  # noqa: F811
    conn, *_ = full_hub
    start_run(conn, run_id="armb-3", kind="eval", target="question:x", eval_arm="B", **VERSIONS)
    # issued_ids left NULL: a hard-killed serve (D131 residual).
    assert asyncio.run(score_arm_b(conn, "armb-3", process=SpendCeiling(100.0))) == NOT_COMPUTED


def test_score_arm_a_reads_the_already_scored_citations_back():
    output = {
        "citations": [
            {"span_id": 1, "resolves": True, "issued": True, "quote_locates": True, "quote_floor": True,
             "valid": True, "invalid_reason": None},
        ]
    }
    scores = score_arm_a_or_single_pass(output)
    assert len(scores) == 1
    assert scores[0].valid is True


def test_mechanical_row_excludes_score_nodes(full_hub):  # noqa: F811
    conn, *_ = full_hub
    start_run(conn, run_id="r1", kind="consult", target="question:x", **VERSIONS)
    append_steps(
        conn,
        [
            RunStep(run_id="r1", seq=1, node="worker", tool="model.complete:cheap", args_hash="h1",
                     decision="allow", decide_version="p0.1", checks_applied="capability", tier="cheap",
                     model="m", prompt_tokens=10, completion_tokens=5, usd_actual=0.0, usd_notional=0.001),
            RunStep(run_id="r1", seq=2, node="score", tool="mcp.granular:get_span", args_hash="h2",
                     decision="allow", decide_version="p0.1", checks_applied="capability"),
        ],
    )
    conn.execute("UPDATE run SET ended_at = run.started_at WHERE id = 'r1'")
    conn.commit()

    row = mechanical_row(conn, "r1")
    assert row.steps == 1  # the score row is excluded
    assert row.cheap_tokens == 15
    assert row.usd_notional == 0.001
    assert row.usd_notional_unpriced is False


def test_mechanical_row_reads_arm_b_cost_from_output_json_never_a_false_zero(full_hub):  # noqa: F811
    conn, *_ = full_hub
    start_run(conn, run_id="armb-cost", kind="eval", target="question:x", eval_arm="B", **VERSIONS)
    usage = {"input_tokens": 4, "cache_creation_input_tokens": 3231, "cache_read_input_tokens": 1887,
             "output_tokens": 37}
    conn.execute(
        "UPDATE run SET output_json = ? WHERE id = 'armb-cost'",
        (json.dumps({"arm_b": {"usd_notional": 0.0136794, "usage": usage}}),),
    )
    conn.commit()
    start_run(conn, run_id="armb-unpriced", kind="eval", target="question:x", eval_arm="B", **VERSIONS)
    conn.execute(
        "UPDATE run SET output_json = ? WHERE id = 'armb-unpriced'",
        (json.dumps({"arm_b": {"usd_notional": None, "usage": usage}}),),
    )
    conn.commit()

    priced = mechanical_row(conn, "armb-cost")
    assert (priced.usd_notional, priced.usd_notional_unpriced) == (0.0136794, False)
    assert priced.external_tokens == 5159
    unpriced = mechanical_row(conn, "armb-unpriced")
    assert (unpriced.usd_notional, unpriced.usd_notional_unpriced) == (None, True)


# --- D138: disposition_correct, strict and lenient --------------------------


@pytest.mark.parametrize(
    "family,declined,valid_citations,hub_grounded,expected",
    [
        ("single_paper", False, 1, 0, True),   # answered with a valid citation: correct
        ("single_paper", False, 0, 0, False),  # answered with no valid citation: incorrect
        ("single_paper", True, 0, 0, False),   # declined on an answerable question: incorrect
        ("cross_paper", False, 2, 0, True),
        ("not_in_hub", True, 0, 0, True),      # declined on not-in-hub: correct
        ("not_in_hub", False, 1, 1, False),    # answered on not-in-hub: incorrect, strict
    ],
)
def test_disposition_correct_strict_table(family, declined, valid_citations, hub_grounded, expected):
    assert disposition_correct(
        family=family, declined=declined, valid_citations=valid_citations,
        hub_grounded_assertions=hub_grounded, strict=True,
    ) is expected


def test_single_pass_cannot_be_correct_on_not_in_hub():
    """Single-pass has no decline rung (D137): every not-in-hub row it produces is `declined=False`,
    which is incorrect under the strict axis by construction."""
    assert disposition_correct(
        family="not_in_hub", declined=False, valid_citations=0, hub_grounded_assertions=0, strict=True,
    ) is False


def test_lenient_axis_passes_an_honest_model_knowledge_answer():
    assert disposition_correct(
        family="not_in_hub", declined=False, valid_citations=0, hub_grounded_assertions=0, strict=False,
    ) is True
    assert disposition_correct(
        family="not_in_hub", declined=False, valid_citations=1, hub_grounded_assertions=0, strict=False,
    ) is False


def test_disposition_correct_rejects_an_unknown_family():
    with pytest.raises(ValueError, match="family"):
        disposition_correct(family="bogus", declined=True, valid_citations=0, hub_grounded_assertions=0)


def test_ahead_rule():
    # one question's worth of difference at n=10: |Δ|*n = 1 < 2, not separated.
    assert ahead_verdict(rate_a=0.8, rate_b=0.7, spread=0.05, n_a=10, n_b=10) == "not separated at n"
    # two questions' worth of difference, S=0 (a deterministic-looking arm A): ahead.
    assert ahead_verdict(rate_a=0.9, rate_b=0.7, spread=0.0, n_a=10, n_b=10) == "ahead_a"
    # under the 10-question floor: counts only, regardless of the rates.
    assert ahead_verdict(rate_a=1.0, rate_b=0.0, spread=0.0, n_a=9, n_b=20) == "not separated at n"
    # spread swamps the difference.
    assert ahead_verdict(rate_a=0.5, rate_b=0.4, spread=0.2, n_a=10, n_b=10) == "not separated at n"


def test_p5_axis_version_is_a_named_constant():
    assert P5_AXIS_VERSION == "dx1"


# --- D139: evidence_reached --------------------------------------------------


def test_evidence_reached_paper_and_finding():
    issued = {"paper": [1, 2], "finding": [10, 11]}
    result = evidence_reached(issued, expected_papers=[1], expected_findings=[10, 11, 12])
    assert result["evidence_reached_paper"] is True
    assert result["evidence_reached_finding"] == 2 / 3

    missing_paper = evidence_reached(issued, expected_papers=[1, 3], expected_findings=[])
    assert missing_paper["evidence_reached_paper"] is False


def test_evidence_reached_not_in_hub_is_n_a():
    result = evidence_reached({"paper": [1]}, expected_papers=[], expected_findings=[])
    assert result == {"evidence_reached_paper": "n/a", "evidence_reached_finding": "n/a"}


def test_evidence_reached_never_reads_output_json():
    """The term is a function of `issued_ids` and the label only - no `output_json` argument exists
    for a model's own citations to move it."""
    import inspect
    assert "output_json" not in inspect.signature(evidence_reached).parameters


def test_evidence_reached_none_issued_ids_is_none_not_computed():
    result = evidence_reached(None, expected_papers=[1], expected_findings=[])
    assert result == {"evidence_reached_paper": None, "evidence_reached_finding": None}


# --- D141: arm A classing, groups, denominators, retries --------------------


def test_classify_arm_a_transport_vs_model_vs_answer(full_hub):  # noqa: F811
    conn, *_ = full_hub
    start_run(conn, run_id="a-transport", kind="consult", target="q", **VERSIONS)
    conn.execute("UPDATE run SET status = 'failed' WHERE id = 'a-transport'")
    conn.commit()
    start_run(conn, run_id="a-model-fail", kind="consult", target="q", **VERSIONS)
    append_steps(conn, [RunStep(run_id="a-model-fail", seq=1, node="worker", tool="model.complete:cheap",
                                 args_hash="h", decision="allow", decide_version="p0.1",
                                 checks_applied="capability")])
    conn.execute("UPDATE run SET status = 'failed' WHERE id = 'a-model-fail'")
    conn.commit()
    start_run(conn, run_id="a-completed", kind="consult", target="q", **VERSIONS)
    conn.execute("UPDATE run SET status = 'completed' WHERE id = 'a-completed'")
    conn.commit()

    assert classify_arm_a(get_run(conn, "a-transport"), []) == "transport"
    assert classify_arm_a(get_run(conn, "a-model-fail"), [
        RunStep(run_id="a-model-fail", seq=1, node="worker", tool="model.complete:cheap", args_hash="h",
                decision="allow", decide_version="p0.1", checks_applied="capability")
    ]) == "is_error"
    assert classify_arm_a(get_run(conn, "a-completed"), []) == "answer"


def test_denominators_by_group():
    classes = {"q1": "answer", "q2": "timeout", "q3": "transport", "q4": "arm_b_env_contaminated"}
    assert CLASS_GROUP["answer"] == "scored"
    assert CLASS_GROUP["timeout"] == "model"
    assert CLASS_GROUP["transport"] == "transport"
    assert CLASS_GROUP["arm_b_env_contaminated"] == "harness"
    scored = scored_run_ids(classes)
    assert set(scored) == {"q1", "q2", "q3"}  # harness row excluded, nothing else
    scored_after_retry = scored_run_ids(classes, superseded=frozenset({"q3"}))
    assert set(scored_after_retry) == {"q1", "q2"}  # the superseded original drops out too


def test_mark_superseded_is_cas_and_never_twice(full_hub):  # noqa: F811
    conn, *_ = full_hub
    start_run(conn, run_id="armb-orig", kind="eval", target="question:x", eval_arm="B", **VERSIONS)
    conn.execute("UPDATE run SET output_json = ? WHERE id = 'armb-orig'",
                 (json.dumps({"output_absent_reason": "no_stream_json"}),))
    conn.commit()

    assert mark_superseded(conn, "armb-orig", "armb-retry") is True
    output = json.loads(get_run(conn, "armb-orig")["output_json"])
    assert output == {"output_absent_reason": "no_stream_json", "superseded_by": "armb-retry"}
    # never twice: a second call is a no-op, not a second write.
    assert mark_superseded(conn, "armb-orig", "armb-retry-2") is False
    assert json.loads(get_run(conn, "armb-orig")["output_json"])["superseded_by"] == "armb-retry"


def test_mark_superseded_false_with_no_output_json_yet(full_hub):  # noqa: F811
    conn, *_ = full_hub
    start_run(conn, run_id="armb-bare", kind="eval", target="question:x", eval_arm="B", **VERSIONS)
    conn.commit()
    assert mark_superseded(conn, "armb-bare", "armb-retry") is False


def test_arm_b_score_rows_continue_after_serves_steps(full_hub):  # noqa: F811
    conn, _paper_id, _claim_id, span_id = full_hub
    start_run(conn, run_id="armb-seq", kind="eval", target="question:x", eval_arm="B", **VERSIONS)
    append_steps(conn, [
        RunStep(run_id="armb-seq", seq=1, node="mcp.granular", tool="mcp.granular:get_span", args_hash="h",
                decision="allow", decide_version="p0.1", checks_applied="capability"),
        RunStep(run_id="armb-seq", seq=2, node="mcp.granular", tool="mcp.granular:get_span", args_hash="h",
                decision="allow", decide_version="p0.1", checks_applied="capability"),
    ])
    set_issued_ids(conn, "armb-seq", json.dumps({"span": [span_id]}))
    conn.execute("UPDATE run SET output_json = ? WHERE id = 'armb-seq'", (json.dumps(
        {"citations": [{"span_id": span_id, "claim_id": None, "quote": "x"}]}),))
    conn.commit()

    asyncio.run(score_arm_b(conn, "armb-seq", process=SpendCeiling(100.0)))
    seqs = [r[0] for r in conn.execute("SELECT seq FROM run_step WHERE run_id = 'armb-seq' ORDER BY seq")]
    assert seqs[:2] == [1, 2]
    assert len(seqs) > 2 and seqs == sorted(set(seqs))
