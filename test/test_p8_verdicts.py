"""P8 rule evaluation: M1 ruling (ahead, cost clause, structural gate), M3 (not behind, embed rate,
capability gate), P8-D10/D11 triggers, and the Tier-1 table's EXTRACTIVE handling."""

from __future__ import annotations

from eval.p8_verdicts import compare, m1, m3, table, triggers


def _row(qid="q", family="single_paper", *, correct=True, tokens=100, valid=1, scored=1, unscored=0,
         false_gap=False, finding=None, rung="FULL"):
    return {"qid": qid, "family": family, "correct_strict": correct, "correct_lenient": correct,
            "tokens": tokens, "valid": valid, "scored_citations": scored, "unscored_citations": unscored,
            "false_gap": false_gap, "evidence_reached_finding": finding, "evidence_reached_paper": True,
            "rung": rung, "declined": rung == "GAP", "usd_actual": 0.0, "trips": [], "wall_s": 1.0,
            "steps": 1}


def _col(k, n=20, **kw):
    return [_row(f"q{i}", correct=i < k, **kw) for i in range(n)]


def test_compare_uses_the_mean_of_repeats_and_the_reference_spread():
    out = compare(_col(18), _col(18), _col(10), _col(12), spread_from="b")
    assert out["rate_a"] == 0.9 and out["rate_b"] == 0.55
    assert abs(out["S"] - 0.1) < 1e-9 and out["verdict"] == "ahead_a"


def test_m1_plan_wins_on_the_cost_clause_only_when_not_separated_and_cheap():
    plan = [_col(15, tokens=50), _col(15, tokens=50)]
    loop = [_col(15, tokens=100), _col(16, tokens=100)]
    assert m1(plan, loop, structural_green=True)["ruling"] == "plan-driven becomes the default graph"
    pricey = [_col(15, tokens=70), _col(15, tokens=70)]
    assert m1(pricey, loop, structural_green=True)["ruling"] == "plan-driven stays an eval arm"
    assert m1(plan, loop, structural_green=False)["ruling"] == "plan-driven stays an eval arm"


def test_m1_plan_behind_stays_an_eval_arm_however_cheap():
    plan = [_col(5, tokens=10), _col(5, tokens=10)]
    loop = [_col(18), _col(18)]
    out = m1(plan, loop, structural_green=True)
    assert out["verdict"] == "ahead_b" and out["ruling"] == "plan-driven stays an eval arm"


def test_m3_needs_not_behind_on_both_terms_and_the_embed_rate():
    dense = [_col(15), _col(15)]
    fts5 = [_col(15), _col(14)]
    assert m3(dense, fts5, embed_unavailable=0.0, capability_green=True)["ruling"] == "dense becomes the live default"
    assert m3(dense, fts5, embed_unavailable=0.02, capability_green=True)["ruling"].startswith("FTS5 stays")
    weak = [_col(15, valid=0, scored=4), _col(15, valid=0, scored=4)]
    assert m3(weak, fts5, embed_unavailable=0.0, capability_green=True)["validity"]["verdict"] == "ahead_b"


def test_table_counts_extractive_citations_apart_from_the_validity_denominator():
    rows = [_row(valid=2, scored=3), _row(valid=0, scored=0, unscored=40, rung="EXTRACTIVE", correct=False)]
    t = table(rows)
    assert t["citation_validity"] == [2, 3] and t["unscored_citations"] == 40 and t["strict"] == [1, 2]


def test_triggers_fire_on_either_repeat():
    h = frozenset({"a", "b", "c"})
    quiet = [_row("a", "single_paper", finding=0.9), _row("b", "cross_paper", finding=0.8)]
    loud = [_row("a", "single_paper", finding=0.9), _row("b", "cross_paper", finding=0.5),
            _row("c", "cross_paper", finding=0.5, false_gap=True, rung="GAP"),
            _row("x", "cross_paper", false_gap=True, rung="GAP")]
    out = triggers([quiet, loud], h)
    assert out["P8-D10"]["repeats"][0]["fires"] is False and out["P8-D10"]["fires"] is True
    assert out["P8-D11"]["repeats"][1]["cp_false_gap_A"] == [2, 3] and out["P8-D11"]["fires"] is True
