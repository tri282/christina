"""P8 scorer: refuses a column with two values on a stamp key or two upstreams, accepts a NULL
upstream on a Baseten column, and slices ids into H/C/A."""

from __future__ import annotations

import json

import pytest

from eval.p8_score import (
    ScorerRefusal,
    embed_unavailable_rate,
    score_column,
    slice_membership,
    valid_citation_rate,
)
from src.hub.models import RunStep
from src.hub.runs import append_steps, finish_run, start_run
from src.mediation.trace import totals_from_steps
from test.test_mcp_consult import full_hub  # noqa: F401

VERSIONS = {"config_version": "c1", "prompt_set_version": "p1", "code_rev": "abc123"}


def _consult(conn, run_id, *, retriever="fts5", rate_card="rc1", code_rev="abc123", upstream=None,
             tool="model.complete:cheap", node="worker", error=None, output_json=None):
    start_run(conn, run_id=run_id, kind="consult", target=f"question:{run_id}", retriever=retriever,
              rate_card=rate_card, config_version="c1", prompt_set_version="p1", code_rev=code_rev)
    append_steps(conn, [
        RunStep(run_id=run_id, seq=1, node=node, tool=tool, args_hash="h", decision="allow",
                decide_version="p0.1", checks_applied="capability", upstream=upstream, error=error),
    ])
    finish_run(conn, run_id, status="completed", totals=totals_from_steps([]), partial=False,
               output_json=output_json)
    conn.commit()


def test_score_column_accepts_one_null_upstream_value_on_a_baseten_column(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", upstream=None)
    _consult(conn, "r2", upstream=None)
    scored = score_column(conn, "p8-loop", ["r1", "r2"])
    assert scored.upstream is None
    assert scored.stamps["retriever"] == "fts5"


def test_score_column_refuses_two_values_on_a_stamp_key(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", retriever="fts5")
    _consult(conn, "r2", retriever="dense")
    with pytest.raises(ScorerRefusal, match="retriever"):
        score_column(conn, "p8-loop", ["r1", "r2"])


def test_score_column_refuses_two_upstreams(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", upstream="deepinfra")
    _consult(conn, "r2", upstream="novita")
    with pytest.raises(ScorerRefusal, match="upstream"):
        score_column(conn, "p8-loop", ["r1", "r2"])


def test_score_column_refuses_two_code_revs(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", code_rev="abc123")
    _consult(conn, "r2", code_rev="def456")
    with pytest.raises(ScorerRefusal, match="code_rev"):
        score_column(conn, "p8-loop", ["r1", "r2"])


def test_score_column_accepts_a_single_upstream_value(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", upstream="anthropic")
    _consult(conn, "r2", upstream="anthropic")
    scored = score_column(conn, "p8-sonnet", ["r1", "r2"])
    assert scored.upstream == "anthropic"


def test_slice_membership_splits_by_id():
    ids = ["c1", "c2", "h1", "h2", "h3"]
    slices = slice_membership(ids, slice_c_ids=frozenset({"c1", "c2"}))
    assert slices["C"] == frozenset({"c1", "c2"})
    assert slices["H"] == frozenset({"h1", "h2", "h3"})
    assert slices["A"] == frozenset(ids)


def test_valid_citation_rate_counts_valid_over_total_and_reports_unscored(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", output_json=json.dumps({"citations": [{"valid": True}, {"valid": False}]}))
    _consult(conn, "r2", output_json=None)
    rate = valid_citation_rate(conn, ["r1", "r2"])
    assert rate == {"valid": 1, "total": 2, "rate": 0.5, "unscored_runs": 1, "n": 2}


def test_embed_unavailable_rate_over_search_hub_attempts(full_hub):  # noqa: F811
    conn, *_ = full_hub
    _consult(conn, "r1", tool="search_hub", error="embed_unavailable: no key")
    _consult(conn, "r2", tool="search_hub", error=None)
    _consult(conn, "r3", tool="model.complete:cheap", error=None)
    rate = embed_unavailable_rate(conn, ["r1", "r2", "r3"])
    assert rate == {"embed_unavailable": 1, "search_hub_attempts": 2, "rate": 0.5}
