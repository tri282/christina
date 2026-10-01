"""P9 scorer (9j-a step 6, D184, index Q3/Q8): slices from the set file, refusal on two stamp values,
latency median/p95, the blind adjudication listing and the adjudicated rescoring."""

from __future__ import annotations

import json

import pytest

from eval.ab_set import load_set
from eval.p8_score import ScorerRefusal
from eval.p9_run import open_batch_run
from eval.p9_score import (
    blind_listing,
    load_adjudication,
    metrics,
    p95,
    score,
    score_column,
)
from src.hub.db import open_hub
from src.hub.runs import dump_issued_ids, finish_run, set_issued_ids, start_run
from src.hub.write import persist
from src.mediation.trace import totals_from_steps
from test.test_p9_run import row
from test.test_write import ingest_run, record

OTHER = "b" * 64


@pytest.fixture
def hub(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    persist(conn, record(sha256=OTHER), run_id=ingest_run(conn))
    conn.commit()
    yield conn
    conn.close()


def _set(tmp_path, rows):
    path = tmp_path / "set.json"
    path.write_text(json.dumps({"hub_base_sha256": "h", "spine_hash": "s", "rows": rows}), encoding="utf-8")
    return load_set(path)


def _consult(conn, parent, label, *, code_rev="abc", cited_papers=(), rung="FULL", issued=None):
    run_id = f"c{conn.execute('SELECT count(*) FROM run').fetchone()[0]}"
    start_run(conn, run_id=run_id, kind="consult", target="t", parent_run_id=parent, eval_arm=label,
              retriever="fts5", config_version="c", prompt_set_version="p", code_rev=code_rev, rate_card="rc")
    citations = [{"paper_id": p, "resolves": True, "valid": True} for p in cited_papers]
    finish_run(conn, run_id, status="completed", totals=totals_from_steps([], degradation_rung=rung), partial=False,
               output_json=json.dumps({"citations": citations, "assertions": []}))
    if issued is not None:
        set_issued_ids(conn, run_id, dump_issued_ids(issued))
    return run_id


def _parent(conn):
    return open_batch_run(conn, stamps={"set_version": "sv", "hub_base_sha256": "h"}, code_rev="abc")


def test_score_column_refuses_two_code_revs(hub):
    parent = _parent(hub)
    ids = [_consult(hub, parent, "p9-loop-fts5"), _consult(hub, parent, "p9-loop-fts5", code_rev="def-dirty")]
    with pytest.raises(ScorerRefusal, match="code_rev"):
        score_column(hub, "p9-loop-fts5", ids)


def test_score_column_refuses_a_run_without_a_p9_parent(hub):
    rid = _consult(hub, None, "p9-loop-fts5")
    with pytest.raises(ScorerRefusal, match="p9-batch"):
        score_column(hub, "p9-loop-fts5", [rid])


def test_slices_and_repeats_come_from_the_set_file_and_the_label(hub, tmp_path):
    qset = _set(tmp_path, [row("x1", "G"), row("x2", "R")])
    parent = _parent(hub)
    entries = [
        {"qid": "x1", "column": "p9-loop-fts5", "run_id": _consult(hub, parent, "p9-loop-fts5", cited_papers=[1]), "wall_s": 3.0},
        {"qid": "x1", "column": "p9-loop-fts5-r2", "run_id": _consult(hub, parent, "p9-loop-fts5-r2", cited_papers=[1]), "wall_s": 5.0},
        {"qid": "x2", "column": "p9-loop-fts5", "run_id": _consult(hub, parent, "p9-loop-fts5", cited_papers=[1]), "wall_s": 7.0},
    ]
    report = score(hub, qset, entries, [])
    assert not report["refused"]
    assert sorted((r["qid"], r["slice"], r["repeat"], r["column"]) for r in report["rows"]) == [
        ("x1", "G", "r1", "p9-loop-fts5"), ("x1", "G", "r2", "p9-loop-fts5"), ("x2", "R", "r1", "p9-loop-fts5")]
    cells = report["cells"]["p9-loop-fts5"]
    assert set(cells) == {"G", "R"} and set(cells["G"]) == {"r1", "r2"} and set(cells["R"]) == {"r1"}
    assert cells["G"]["r1"]["latency_median_s"] == 3.0
    assert set(cells["G"]["r1"]["families"]) == {"single_paper", "cross_paper", "not_in_hub"}
    assert report["batches"][0]["batch_wall_s"] == 0


def test_latency_median_and_nearest_rank_p95():
    rows = [{"latency_s": float(s), "family": "single_paper", "correct_strict": True, "correct_lenient": True,
             "false_gap": False, "valid": 1, "scored_citations": 1, "unscored_citations": 0, "rung": "FULL",
             "evidence_reached_paper": True, "evidence_reached_finding": None, "tokens": 10, "usd_actual": 0.001,
             "trips": [], "wall_s": 1.0, "declined": False} for s in range(1, 21)]
    m = metrics(rows)
    assert m["latency_median_s"] == 10.5
    assert m["latency_p95_s"] == 19.0
    assert p95([]) is None and p95([4.0]) == 4.0
    assert m["usd_per_consult"] == pytest.approx(0.001)


def test_blind_listing_names_off_label_papers_and_never_the_column(hub, tmp_path):
    cp = row("g-cp-03", "G", "cross_paper")
    qset = _set(tmp_path, [cp])
    parent = _parent(hub)
    a = _consult(hub, parent, "p9-loop-fts5", cited_papers=[1, 2])
    b = _consult(hub, parent, "p9-plan-dense-r2", cited_papers=[2])
    listing = blind_listing(hub, {"g-cp-03": [a, b]}, qset, decided=set())
    assert [(e["row_id"], e["paper_sha256"]) for e in listing] == [("g-cp-03", OTHER)]
    assert set(listing[0]) == {"row_id", "question", "paper_sha256", "title"}
    assert blind_listing(hub, {"g-cp-03": [a, b]}, qset, decided={("g-cp-03", OTHER)}) == []


def test_an_accepted_paper_rescores_every_column_and_repeat(hub, tmp_path):
    """`evidence_reached_paper` reads the row's expectations; an accepted paper joins them for all."""
    qset = _set(tmp_path, [row("g-cp-03", "G", "cross_paper")])
    parent = _parent(hub)
    entries = [
        {"qid": "g-cp-03", "column": label, "run_id": _consult(hub, parent, label, cited_papers=[1], issued={"paper": {1}}),
         "wall_s": 1.0}
        for label in ("p9-loop-fts5", "p9-loop-fts5-r2", "p9-plan-dense")
    ]
    before = score(hub, qset, entries, [])
    assert {r["evidence_reached_paper"] for r in before["rows"]} == {True}
    adjudication = [{"row_id": "g-cp-03", "paper_sha256": OTHER, "decision": "accept", "reason": "r",
                     "decided_at": "2026-10-02"}]
    after = score(hub, qset, entries, adjudication)
    assert [r["evidence_reached_paper"] for r in after["rows"]] == [False, False, False]
    rejected = score(hub, qset, entries, [adjudication[0] | {"decision": "reject"}])
    assert {r["evidence_reached_paper"] for r in rejected["rows"]} == {True}


def test_load_adjudication_validates_rows_and_stamps_the_file_sha(tmp_path):
    qset = _set(tmp_path, [row("g-cp-03", "G", "cross_paper")])
    path = tmp_path / "adj.json"
    good = {"row_id": "g-cp-03", "paper_sha256": OTHER, "decision": "accept", "reason": "r", "decided_at": "d"}
    path.write_text(json.dumps([good]), encoding="utf-8")
    rows, sha = load_adjudication(path, qset)
    assert rows == [good] and sha is not None and len(sha) == 64
    assert load_adjudication(tmp_path / "absent.json", qset) == ([], None)
    for bad in ([good, good], [good | {"decision": "maybe"}], [good | {"column": "x"}], [good | {"row_id": "nope"}]):
        path.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(ValueError):
            load_adjudication(path, qset)
