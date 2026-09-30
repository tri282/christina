"""P8 scorer: refuses a column with two values on a stamp key or two upstreams, accepts a NULL
upstream on a Baseten column, and slices ids into H/C/A."""

from __future__ import annotations

import json

import pytest

from eval.p8_run import open_batch_run
from eval.p8_score import (
    ScorerRefusal,
    embed_unavailable_rate,
    main,
    score_column,
    slice_c_ids,
    slice_membership,
    upstreams_by_route,
    valid_citation_rate,
)
from src.hub.models import RunStep
from src.hub.runs import append_steps, finish_run, start_run
from src.mediation.trace import totals_from_steps
from test.test_mcp_consult import full_hub  # noqa: F401

VERSIONS = {"config_version": "c1", "prompt_set_version": "p1", "code_rev": "abc123"}


def _parent(conn, *, set_version="s1", hub_base_hash="h1"):
    return open_batch_run(
        conn, set_version=set_version, mask_id="m", seed=1, hub_base_hash=hub_base_hash, spine_hash="sp",
        embed_model="m", embed_templates="t", columns=("p8-loop-fts5",), rules_file_sha256="r",
        openrouter_key_usage_start=0.0, code_rev="abc123",
    )


def _consult(conn, run_id, *, retriever="fts5", rate_card="rc1", code_rev="abc123", upstream=None,
             tool="model.complete:cheap", node="worker", error=None, output_json=None, parent="auto",
             embed_upstream=None):
    if parent == "auto":
        row = conn.execute("SELECT id FROM run WHERE eval_arm = 'p8-batch' ORDER BY rowid LIMIT 1").fetchone()
        parent = row["id"] if row is not None else _parent(conn)
    start_run(conn, run_id=run_id, kind="consult", target=f"question:{run_id}", retriever=retriever,
              rate_card=rate_card, config_version="c1", prompt_set_version="p1", code_rev=code_rev,
              parent_run_id=parent)
    steps = [
        RunStep(run_id=run_id, seq=1, node=node, tool=tool, args_hash="h", decision="allow",
                decide_version="p0.1", checks_applied="capability", upstream=upstream, error=error),
    ]
    if embed_upstream is not None:
        steps.append(RunStep(run_id=run_id, seq=2, node="retrieve.embed", tool="model.embed", args_hash="h",
                             decision="allow", decide_version="p0.1", checks_applied="capability",
                             upstream=embed_upstream))
    append_steps(conn, steps)
    finish_run(conn, run_id, status="completed", totals=totals_from_steps([]), partial=False,
               output_json=output_json)
    conn.commit()


def test_score_column_accepts_one_null_upstream_value_on_a_baseten_column(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", upstream=None)
    _consult(conn, "r2", upstream=None)
    scored = score_column(conn, "p8-loop-fts5", ["r1", "r2"])
    assert scored.upstreams == {"complete": None}
    assert scored.stamps["retriever"] == "fts5"


def test_score_column_refuses_two_values_on_a_stamp_key(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", retriever="fts5")
    _consult(conn, "r2", retriever="dense")
    with pytest.raises(ScorerRefusal, match="retriever"):
        score_column(conn, "p8-loop-fts5", ["r1", "r2"])


def test_score_column_refuses_two_upstreams(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", upstream="deepinfra")
    _consult(conn, "r2", upstream="novita")
    with pytest.raises(ScorerRefusal, match="upstream"):
        score_column(conn, "p8-loop-fts5", ["r1", "r2"])


def test_score_column_refuses_two_code_revs(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", code_rev="abc123")
    _consult(conn, "r2", code_rev="def456")
    with pytest.raises(ScorerRefusal, match="code_rev"):
        score_column(conn, "p8-loop-fts5", ["r1", "r2"])


def test_score_column_accepts_a_single_upstream_value(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", upstream="anthropic")
    _consult(conn, "r2", upstream="anthropic")
    scored = score_column(conn, "p8-sonnet-fts5", ["r1", "r2"])
    assert scored.upstreams == {"complete": "anthropic"}


def test_a_dense_baseten_column_has_one_upstream_per_route(full_hub):  # noqa: F811
    """P2 (operator 2026-09-28): unrouted chat (NULL) beside routed embed (DeepInfra) is accepted."""
    conn, *_ = full_hub
    _consult(conn, "r1", retriever="dense", upstream=None, embed_upstream="DeepInfra")
    _consult(conn, "r2", retriever="dense", upstream=None, embed_upstream="DeepInfra")
    scored = score_column(conn, "p8-loop-dense", ["r1", "r2"])
    assert scored.upstreams == {"complete": None, "embed": "DeepInfra"}


def test_a_second_upstream_on_the_embed_route_refuses(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", retriever="dense", embed_upstream="DeepInfra")
    _consult(conn, "r2", retriever="dense", embed_upstream="Novita")
    with pytest.raises(ScorerRefusal, match="embed upstreams"):
        score_column(conn, "p8-loop-dense", ["r1", "r2"])


def test_tool_rows_never_count_as_an_upstream(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", upstream="anthropic")
    _consult(conn, "r2", tool="search_hub", upstream=None)
    assert score_column(conn, "p8-sonnet-fts5", ["r1", "r2"]).upstreams == {"complete": "anthropic"}


def test_score_column_refuses_runs_under_parents_with_different_batch_stamps(full_hub):  # noqa: F811
    """U2: 8f step 3 groups by the parent's (set_version, hub_base_hash); a mix refuses."""
    conn, *_ = full_hub
    _consult(conn, "r1", parent=_parent(conn, hub_base_hash="h1"))
    _consult(conn, "r2", parent=_parent(conn, hub_base_hash="h2"))
    with pytest.raises(ScorerRefusal, match="batch parents"):
        score_column(conn, "p8-loop-fts5", ["r1", "r2"])


def test_score_column_accepts_a_resumed_batch_under_an_identical_parent(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", parent=_parent(conn))
    _consult(conn, "r2", parent=_parent(conn))
    assert score_column(conn, "p8-loop-fts5", ["r1", "r2"]).batch == ("s1", "h1")


def test_score_column_refuses_a_run_with_no_batch_parent(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", parent=None)
    with pytest.raises(ScorerRefusal, match="no p8-batch parent"):
        score_column(conn, "p8-loop-fts5", ["r1"])


def test_slice_membership_splits_by_id_and_nh_is_in_both_h_and_c():
    ids = ["sp-01", "cp-01", "nh-01", "p8-01", "p8-02"]
    c = slice_c_ids(ids)
    assert c == frozenset({"sp-01", "cp-01", "nh-01"})
    slices = slice_membership(ids, slice_c_ids=c, nh_ids=frozenset({"nh-01"}))
    assert slices["C"] == frozenset({"sp-01", "cp-01", "nh-01"})
    assert slices["H"] == frozenset({"p8-01", "p8-02", "nh-01"})
    assert slices["A"] == frozenset(ids)


def test_the_real_set_slices_are_30_30_50():
    """D164: H = 20 `p8-*` + 10 nh, C = the 30 carried P5 rows, A = 50."""
    from eval.ab_set import load_set

    qset = load_set("eval/questions-p8.json")
    c = slice_c_ids(qset.ids())
    nh = frozenset(qset.ids_by_family()["not_in_hub"])
    slices = slice_membership(list(qset.ids()), slice_c_ids=c, nh_ids=nh)
    assert (len(slices["H"]), len(slices["C"]), len(slices["A"])) == (30, 30, 50)


def test_the_scorer_entry_point_requires_its_inputs():
    """U1: `python -m eval.p8_score` has no default working copy, set or attempt log."""
    with pytest.raises(SystemExit):
        main([])


def test_valid_citation_rate_counts_valid_over_total_and_reports_unscored(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", output_json=json.dumps({"citations": [{"valid": True}, {"valid": False}]}))
    _consult(conn, "r2", output_json=None)
    _consult(conn, "r3", output_json=json.dumps({"citations": [{"valid": False}] * 3}))
    conn.execute("UPDATE run SET degradation_rung = 'EXTRACTIVE' WHERE id = 'r3'")
    rate = valid_citation_rate(conn, ["r1", "r2", "r3"])
    assert rate == {"valid": 1, "total": 2, "rate": 0.5, "unscored_runs": 2, "unscored_citations": 3, "n": 3}


def test_embed_unavailable_rate_over_search_hub_attempts(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", tool="search_hub", error="embed_unavailable: no key")
    _consult(conn, "r2", tool="search_hub", error=None)
    _consult(conn, "r3", tool="model.complete:cheap", error=None)
    rate = embed_unavailable_rate(conn, ["r1", "r2", "r3"])
    assert rate == {"embed_unavailable": 1, "search_hub_attempts": 2, "rate": 0.5}


def test_a_denied_or_failed_model_row_is_not_an_upstream():
    """A budget-denied `synthesize` never reached a provider, so its NULL is not a second host
    (the grid's first chunk halted on exactly this, `P8-F16` part 4)."""
    steps = [
        {"tool": "model.complete:cheap", "upstream": "Google", "decision": "allow", "error": None},
        {"tool": "model.complete:deep", "upstream": None, "decision": "deny:budget:tokens", "error": None},
        {"tool": "model.complete:deep", "upstream": None, "decision": "allow", "error": "transport"},
        {"tool": "search_hub", "upstream": None, "decision": "allow", "error": None},
    ]
    assert upstreams_by_route(steps) == {"complete": {"Google"}}
