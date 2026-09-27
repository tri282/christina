"""P5 B0: the `cs1` scorer entry over both arms, and the mechanical evidence-table rows.

D131's winner: an unissued real span on an arm B run is `deny:identity`, exactly as on a live consult
run - not a second, parallel identity check that could drift from `decide()` step 3."""

from __future__ import annotations

import asyncio
import json

from eval.ab_score import (
    NOT_COMPUTED,
    mechanical_row,
    score_arm_a_or_single_pass,
    score_arm_b,
)
from src.hub.models import RunStep
from src.hub.runs import append_steps, set_issued_ids, start_run
from test.test_mcp_consult import full_hub  # noqa: F401

VERSIONS = {"config_version": "c1", "prompt_set_version": "n/a", "code_rev": "abc123"}


def test_unissued_real_span_is_deny_identity_row(full_hub):  # noqa: F811
    conn, _paper_id, _claim_id, span_id = full_hub
    start_run(conn, run_id="armb-1", kind="eval", target="question:x", eval_arm="B", **VERSIONS)
    set_issued_ids(conn, "armb-1", json.dumps({"span": []}))  # this run never issued span_id
    output = {"citations": [{"span_id": span_id, "claim_id": None, "quote": "Attention is all you need"}]}
    conn.execute("UPDATE run SET output_json = ? WHERE id = 'armb-1'", (json.dumps(output),))
    conn.commit()

    scores = asyncio.run(score_arm_b(conn, "armb-1"))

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

    scores = asyncio.run(score_arm_b(conn, "armb-2"))

    assert len(scores) == 1
    score = scores[0]
    assert (score.resolves, score.issued, score.quote_locates, score.valid) == (True, True, True, True)


def test_issued_ids_null_is_not_computed_never_a_two_term_valid(full_hub):  # noqa: F811
    conn, *_ = full_hub
    start_run(conn, run_id="armb-3", kind="eval", target="question:x", eval_arm="B", **VERSIONS)
    # issued_ids left NULL: a hard-killed serve (D131 residual).
    assert asyncio.run(score_arm_b(conn, "armb-3")) == NOT_COMPUTED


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
