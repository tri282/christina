"""P9 verdicts over the scored grid: M-low, M-high, the outcome row, the report-only list, the D216
trigger and the big grid, all as frozen in `eval/p9_rules.md` (D181, D214, D216). Reads the
`eval.p9_score` report only. See plans/christina/04-plan/phase-9j-modes-hybrid.md (9j-a step 6).
"""

from __future__ import annotations

import argparse
import json
import logging
import statistics
import sys
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

from eval.p8_verdicts import ANSWERABLE, compare, compare_validity
from eval.p9_score import metrics

logger = logging.getLogger(__name__)

LOW = ("p9-plan-dense", "p9-plan-hybrid")
MEDIUM = "p9-loop-fts5"
HIGH = "p9-loop-hybrid-raised"
CEILING_TRIPS = frozenset({"deny:budget:tokens", "deny:budget:wall_s"})

Rows = Sequence[dict[str, Any]]


def _strict(rows: Rows) -> Fraction:
    return Fraction(sum(r["correct_strict"] for r in rows), len(rows))


def _false_gap(rows: Rows) -> int:
    return sum(r["false_gap"] for r in rows if r["family"] in ANSWERABLE)


def m_low(cand: tuple[Rows, Rows], medium: tuple[Rows, Rows]) -> dict[str, Any]:
    """One low candidate (D181 as M-low): not behind medium on strict disposition by `ahead_verdict`
    (S from medium's r1/r2), and false GAP on G's answerable items <= 4/30 in each repeat."""
    disp = compare(cand[0], cand[1], medium[0], medium[1], spread_from="b")
    gaps = [[_false_gap(rep), sum(r["family"] in ANSWERABLE for r in rep)] for rep in cand]
    not_behind = disp["verdict"] != "ahead_b"
    gap_ok = all(k * 30 <= 4 * n for k, n in gaps)
    return {"disposition": disp, "false_gap": gaps, "not_behind": not_behind, "false_gap_ok": gap_ok,
            "pass": not_behind and gap_ok}


def pick_low(plan_dense: dict[str, Any], plan_hybrid: dict[str, Any]) -> str | None:
    """Both pass: plan-dense (cheaper). One: that one. Neither: no `low` row."""
    if plan_dense["pass"]:
        return LOW[0]
    return LOW[1] if plan_hybrid["pass"] else None


def m_high(high: tuple[Rows, Rows], medium: tuple[Rows, Rows]) -> dict[str, Any]:
    """D214's five terms, all on G; exact fractions so 4/40 meets +0.10 without float drift."""
    deltas = [_strict(h) - _strict(m) for h, m in zip(high, medium, strict=True)]
    validity = compare_validity(list(high), list(medium))
    nh = [[sum(r["declined"] for r in rep if r["family"] == "not_in_hub"),
           sum(r["family"] == "not_in_hub" for r in rep)] for rep in high]
    med_tokens = [[statistics.median(r["tokens"] for r in rep) for rep in pair] for pair in (high, medium)]
    terms = {
        "1_margin_mean": (deltas[0] + deltas[1]) / 2 >= Fraction(1, 10),
        "2_ahead_each_repeat": all(d >= Fraction(1, 20) for d in deltas),
        "3_validity_medium_not_ahead": validity["verdict"] != "ahead_b",
        "4_nh_declined_each_repeat": all(n and k * 10 >= 9 * n for k, n in nh),
        "5_tokens_within_3x_each_repeat": all(h <= 3 * m for h, m in zip(*med_tokens, strict=True)),
    }
    return {"terms": terms, "deltas": [float(d) for d in deltas], "validity": validity, "nh_declined": nh,
            "tokens_median": {"high": med_tokens[0], "medium": med_tokens[1]}, "pass": all(terms.values())}


OUTCOMES: dict[tuple[bool, bool], tuple[tuple[str, ...], str]] = {
    (True, True): (("low", "medium", "high"), "low"),
    (True, False): (("low", "medium"), "low"),
    (False, True): (("medium", "high"), "medium"),
    (False, False): (("medium",), "medium"),
}


def outcome(low_pass: bool, high_pass: bool) -> dict[str, Any]:
    modes, default = OUTCOMES[(low_pass, high_pass)]
    return {"modes": list(modes), "default": default}


def ceiling_trips(rows: Rows) -> int:
    """Consults that tripped tokens or wall (each counted once)."""
    return sum(1 for r in rows if CEILING_TRIPS & set(r["trips"]))


def d216_trigger(medium: tuple[Rows, Rows]) -> dict[str, Any]:
    counts = [[ceiling_trips(rep), len(rep)] for rep in medium]
    return {"trips": counts, "fires": any(k * 40 >= 5 * n for k, n in counts)}


def _cut(rows: Rows, column: str, sl: str, repeat: str) -> list[dict[str, Any]]:
    return [r for r in rows if r["column"] == column and r["slice"] == sl and r["repeat"] == repeat]


def evaluate(rows: Rows) -> dict[str, Any]:
    """Every verdict from the scorer's per-consult rows (G gates; R reported only)."""
    def g(col: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        return _cut(rows, col, "G", "r1"), _cut(rows, col, "G", "r2")

    low = {c: m_low(g(c), g(MEDIUM)) for c in LOW}
    picked = pick_low(low[LOW[0]], low[LOW[1]])
    high = m_high(g(HIGH), g(MEDIUM))
    high_rows = g(HIGH)
    report_only = {
        "false_gap": {c: [_false_gap(rep) for rep in g(c)] for c in (*LOW, MEDIUM, HIGH)},
        "trips": {c: [metrics(rep)["trips"] for rep in g(c)] for c in (*LOW, MEDIUM, HIGH)},
        "high_ceiling_not_sized": [ceiling_trips(rep) * 40 >= 8 * len(rep) for rep in high_rows],
        "plan_hybrid_vs_plan_dense": compare(*g(LOW[1]), *g(LOW[0]), spread_from="max"),
    }
    return {"M-low": low | {"low": picked}, "M-high": high,
            "outcome": outcome(picked is not None, high["pass"]),
            "report_only": report_only, "D216": d216_trigger(g(MEDIUM))}


def big_grid(rows: Rows, verdicts: dict[str, Any]) -> list[dict[str, Any]]:
    """Every column x slice x repeat with every metric and one pass/fail column (9k step 6's input)."""
    verdict_of = {
        LOW[0]: "pass" if verdicts["M-low"][LOW[0]]["pass"] else "fail",
        LOW[1]: "pass" if verdicts["M-low"][LOW[1]]["pass"] else "fail",
        MEDIUM: "reference (medium)",
        HIGH: "pass" if verdicts["M-high"]["pass"] else "fail",
    }
    out = []
    for col in sorted({r["column"] for r in rows}):
        for sl, rep in (("G", "r1"), ("G", "r2"), ("R", "r1")):
            cell = _cut(rows, col, sl, rep)
            if not cell:
                continue
            m = metrics(cell)
            out.append({
                "column": col, "slice": sl, "repeat": rep, "n": m["n"], "strict": m["strict"],
                "false_gap": m["false_gap"], "nh_declined": m["nh_declined"],
                "citation_validity": m["citation_validity"], "unscored_citations": m["unscored_citations"],
                "trips": m["trips"], "tokens_median": m["tokens_median"], "usd_per_consult": m["usd_per_consult"],
                "latency_median_s": m["latency_median_s"], "latency_p95_s": m["latency_p95_s"],
                "verdict": verdict_of.get(col, "report only") if sl == "G" else "R never gates",
            })
    return out


def render(grid: list[dict[str, Any]]) -> str:
    """The big grid as a markdown table, `k/n` on every count."""
    head = ["column", "slice", "repeat", "strict", "false GAP", "nh declined", "valid citations", "unscored",
            "trips", "tokens p50", "USD/consult", "latency p50 s", "latency p95 s", "verdict"]

    def frac(pair: list[int]) -> str:
        return f"{pair[0]}/{pair[1]}"

    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for g in grid:
        cells = [g["column"], g["slice"], g["repeat"], frac(g["strict"]), frac(g["false_gap"]),
                 frac(g["nh_declined"]), frac(g["citation_validity"]), str(g["unscored_citations"]),
                 ", ".join(f"{k.removeprefix('deny:budget:')} {v}" for k, v in sorted(g["trips"].items())) or "-",
                 f"{g['tokens_median']:.0f}" if g["tokens_median"] is not None else "-",
                 f"{g['usd_per_consult']:.5f}" if g["usd_per_consult"] is not None else "-",
                 f"{g['latency_median_s']:.1f}" if g["latency_median_s"] is not None else "-",
                 f"{g['latency_p95_s']:.1f}" if g["latency_p95_s"] is not None else "-", g["verdict"]]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--score", required=True, help="the eval.p9_score report")
    parser.add_argument("--out", required=True, help="verdicts JSON; the big grid lands beside it as .md")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    scored = json.loads(Path(args.score).read_text(encoding="utf-8"))
    if scored["refused"]:
        logger.error("the scorer refused %s; no verdict over a refused column", sorted(scored["refused"]))
        return 1
    rows = scored["rows"]
    verdicts = evaluate(rows)
    grid = big_grid(rows, verdicts)
    report = {"set_version": scored["set_version"], "adjudication_sha256": scored["adjudication_sha256"],
              "verdicts": verdicts, "big_grid": grid}
    out = Path(args.out)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    out.with_suffix(".md").write_text(render(grid), encoding="utf-8")
    logger.info("outcome %s; D216 fires=%s; verdicts %s", verdicts["outcome"], verdicts["D216"]["fires"], out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
