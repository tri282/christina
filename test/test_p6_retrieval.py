"""P6 bakeoff scorer metrics (schedule-p6 C2)."""

from __future__ import annotations

from eval.p6_retrieval import score_query, summarize
from src.hub.models import Hit


def _hit(kind: str, ref_id: int, paper_id: int) -> Hit:
    return Hit(kind=kind, ref_id=str(ref_id), paper_id=paper_id, span_id=None, text="", locator=None,
               locator_kind=None, score=0.0)


def test_score_query_ranks_first_target_claim_and_caps_recall():
    hits = [_hit("prose", 1, 7), _hit("claim", 5, 7), _hit("claim", 9, 8), _hit("claim", 3, 7)]
    s = score_query(hits, target_claims={3, 9}, target_papers={7, 9}, k=10, finding_support={1: {3}, 2: {9}})
    assert s == {"hit": 1.0, "claim_recall": 1.0, "paper_coverage": 0.5, "rr": 1 / 3,
                 "finding_hit": 1.0, "finding_recall": 1.0, "finding_rr": 1 / 3}


def test_score_query_counts_only_top_k_and_claim_kind():
    hits = [_hit("method", 3, 7), _hit("claim", 4, 7), _hit("claim", 3, 7)]
    s = score_query(hits, target_claims={3}, target_papers={7}, k=2, finding_support={1: {3}})
    assert (s["hit"], s["claim_recall"], s["paper_coverage"], s["rr"], s["finding_hit"]) == (0.0, 0.0, 1.0, 0.0, 0.0)


def test_score_query_recall_denominator_is_min_of_targets_and_k():
    hits = [_hit("claim", i, 1) for i in range(1, 3)]
    assert score_query(hits, target_claims=set(range(1, 21)), target_papers={1}, k=2,
                       finding_support={1: {1}})["claim_recall"] == 1.0


def test_summarize_zero_hits_and_percentiles():
    rows = [{"hit": h, "claim_recall": 0.0, "paper_coverage": 0.0, "rr": 0.0, "finding_hit": 0.0,
             "finding_recall": 0.0, "finding_rr": 0.0, "n_hits": h, "latency_ms": float(i)}
            for i, h in enumerate([1, 0, 0, 1])]
    s = summarize(rows)
    assert (s["n"], s["hit"], s["zero_hit_queries"], s["latency_ms_p50"], s["latency_ms_p95"]) == (4, 0.5, 2, 1.5, 3.0)


def test_a_finding_is_found_by_itself_or_by_a_support_claim_once():
    hits = [_hit("prose", 1, 7), _hit("finding", 2, 7), _hit("claim", 5, 7), _hit("claim", 6, 7)]
    s = score_query(hits, target_claims={5, 6}, target_papers={7}, k=10, finding_support={1: {5, 6}, 2: {8}, 3: {9}})
    assert (s["finding_hit"], s["finding_recall"], s["finding_rr"]) == (1.0, 2 / 3, 1 / 2)
