"""P9 verdicts (9j-a step 6, D181, D214, D216): M-low, M-high's five terms, the outcome table, the
D216 trigger and the big grid, on synthetic scored rows."""

from __future__ import annotations

import pytest

from eval.p9_verdicts import (
    HIGH,
    LOW,
    MEDIUM,
    big_grid,
    d216_trigger,
    evaluate,
    m_high,
    m_low,
    outcome,
    pick_low,
    render,
)


def rep(column, repeat="r1", *, correct=30, false_gap=0, nh_declined=10, tokens=1000, trips=0, sl="G"):
    """One G repeat: 15 sp + 15 cp (`correct` answered with a valid citation, `false_gap` declined,
    the rest answered without one) and 10 nh (`nh_declined` declined)."""
    rows = []
    for i in range(30):
        declined = i >= 30 - false_gap
        ok = i < correct and not declined
        rows.append(_row(column, repeat, sl, "single_paper" if i < 15 else "cross_paper", ok, declined, tokens,
                         ["deny:budget:tokens"] if i < trips else []))
    for i in range(10):
        rows.append(_row(column, repeat, sl, "not_in_hub", i < nh_declined, i < nh_declined, tokens, []))
    return rows


def _row(column, repeat, sl, family, ok, declined, tokens, trips):
    answerable = family != "not_in_hub"
    return {
        "column": column, "repeat": repeat, "slice": sl, "family": family, "correct_strict": ok,
        "correct_lenient": ok, "declined": declined, "false_gap": answerable and declined,
        "valid": 1 if answerable and ok else 0, "scored_citations": 1 if answerable and not declined else 0,
        "unscored_citations": 0, "rung": "GAP" if declined else "FULL", "evidence_reached_paper": "n/a",
        "evidence_reached_finding": "n/a", "tokens": tokens, "usd_actual": 0.002, "trips": trips,
        "wall_s": 10.0, "latency_s": 11.0,
    }


def pair(column, **kw):
    r1 = {k.removesuffix("_1"): v for k, v in kw.items() if not k.endswith("_2")}
    r2 = {k.removesuffix("_2"): v for k, v in kw.items() if not k.endswith("_1")}
    return rep(column, "r1", **r1), rep(column, "r2", **r2)


MEDIUM_G = pair(MEDIUM, correct=20)  # 30/40 both repeats


# --- M-high (D214) ------------------------------------------------------------------------------

def test_m_high_passes_at_plus_4_plus_4():
    v = m_high(pair(HIGH, correct=24, tokens=2000), MEDIUM_G)
    assert v["pass"] and v["deltas"] == [0.1, 0.1]


def test_m_high_fails_at_plus_7_plus_1_on_term_2_only():
    v = m_high(pair(HIGH, correct_1=27, correct_2=21), MEDIUM_G)
    assert not v["pass"]
    assert [k for k, ok in v["terms"].items() if not ok] == ["2_ahead_each_repeat"]


def test_m_high_fails_on_nh_8_of_10_in_one_repeat():
    v = m_high(pair(HIGH, correct_1=26, nh_declined_1=8, correct_2=24), MEDIUM_G)
    assert [k for k, ok in v["terms"].items() if not ok] == ["4_nh_declined_each_repeat"]


def test_m_high_fails_at_3_1x_tokens_and_passes_at_3x():
    assert m_high(pair(HIGH, correct=24, tokens=3000), MEDIUM_G)["pass"]
    v = m_high(pair(HIGH, correct=24, tokens=3100), MEDIUM_G)
    assert [k for k, ok in v["terms"].items() if not ok] == ["5_tokens_within_3x_each_repeat"]


# --- M-low (D181 as amended) --------------------------------------------------------------------

def test_m_low_fails_on_5_of_30_false_gap_in_one_repeat_with_3_in_the_other():
    v = m_low(pair(LOW[0], correct=25, false_gap_1=5, false_gap_2=3), MEDIUM_G)
    assert v["false_gap"] == [[5, 30], [3, 30]]
    assert v["not_behind"] and not v["false_gap_ok"] and not v["pass"]


def test_m_low_fails_when_behind_on_disposition():
    v = m_low(pair(LOW[0], correct=10), MEDIUM_G)
    assert v["disposition"]["verdict"] == "ahead_b" and not v["pass"]


def test_plan_dense_is_preferred_when_both_low_candidates_pass():
    dense = m_low(pair(LOW[0], correct=20, false_gap=2), MEDIUM_G)
    hybrid = m_low(pair(LOW[1], correct=22, false_gap=2), MEDIUM_G)
    assert dense["pass"] and hybrid["pass"]
    assert pick_low(dense, hybrid) == "p9-plan-dense"
    assert pick_low(m_low(pair(LOW[0], correct=20, false_gap=6), MEDIUM_G), hybrid) == "p9-plan-hybrid"
    assert pick_low({"pass": False}, {"pass": False}) is None


@pytest.mark.parametrize(("low", "high", "modes", "default"), [
    (True, True, ["low", "medium", "high"], "low"),
    (True, False, ["low", "medium"], "low"),
    (False, True, ["medium", "high"], "medium"),
    (False, False, ["medium"], "medium"),
])
def test_the_outcome_table(low, high, modes, default):
    assert outcome(low, high) == {"modes": modes, "default": default}


# --- D216 trigger -------------------------------------------------------------------------------

def test_d216_fires_at_5_of_40_in_r2_only_and_not_at_4_and_4():
    assert d216_trigger(pair(MEDIUM, correct=20, trips_1=4, trips_2=5))["fires"]
    assert not d216_trigger(pair(MEDIUM, correct=20, trips=4))["fires"]


# --- the big grid -------------------------------------------------------------------------------

def test_evaluate_and_the_big_grid_carry_every_column_repeat_and_a_verdict_column():
    rows = [r for c in (*LOW, MEDIUM, HIGH) for one in pair(c, correct=24 if c == HIGH else 20) for r in one]
    rows += rep(MEDIUM, "r1", sl="R")
    v = evaluate(rows)
    assert v["M-high"]["pass"] and v["M-low"]["low"] == "p9-plan-dense"
    assert v["outcome"] == {"modes": ["low", "medium", "high"], "default": "low"}
    assert v["D216"]["fires"] is False
    assert v["report_only"]["high_ceiling_not_sized"] == [False, False]
    grid = big_grid(rows, v)
    assert {(g["column"], g["slice"], g["repeat"]) for g in grid} == (
        {(c, "G", r) for c in (*LOW, MEDIUM, HIGH) for r in ("r1", "r2")} | {(MEDIUM, "R", "r1")})
    verdicts = {(g["column"], g["slice"]): g["verdict"] for g in grid}
    assert verdicts[(HIGH, "G")] == "pass" and verdicts[(MEDIUM, "G")] == "reference (medium)"
    assert verdicts[(MEDIUM, "R")] == "R never gates"
    table = render(grid)
    assert table.count("\n") == len(grid) + 2 and "latency p95 s" in table
