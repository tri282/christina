"""P8 rule evaluation over the scored grid: per-consult rows, column x slice tables, and the
pre-registered M1-M3 verdicts and deferral triggers of `eval/p8_rules.md`. Read-only.
See plans/christina/04-plan/phase-8f-grid.md step 3.
"""

from __future__ import annotations

import argparse
import json
import logging
import statistics
from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from eval.ab_score import ahead_verdict, disposition_correct, evidence_reached
from eval.ab_set import load_set
from eval.p8_score import (
    _last_attempts,
    embed_unavailable_rate,
    slice_c_ids,
    slice_membership,
)
from src.hub.db import connect
from src.hub.runs import get_run, get_steps

logger = logging.getLogger(__name__)

ANSWERABLE = ("single_paper", "cross_paper")
FAMILIES = ("single_paper", "cross_paper", "not_in_hub")

#: M1 and M3 require the structural / capability tests green; recorded pass in `P8-F12` at a
#: `code_rev` the grid's `9d9e7ad` descends from.
STRUCTURAL_TEST_GREEN = True


def consult_row(conn: Any, run_id: str, question: dict[str, Any]) -> dict[str, Any]:
    """One scored consult (D138/D139 terms). An `EXTRACTIVE` rung is a scored answer whose
    citations never reached the citation scorer: 0 valid, its citations counted unscored (`P5-F8`)."""
    row = get_run(conn, run_id)
    assert row is not None
    out = json.loads(row["output_json"] or "{}")
    rung = row["degradation_rung"]
    citations = out.get("citations", [])
    extractive = rung == "EXTRACTIVE"
    valid = 0 if extractive else sum(1 for c in citations if c.get("valid"))
    grounded = sum(1 for a in out.get("assertions", []) if a.get("tag") == "hub-grounded")
    declined = rung == "GAP"
    issued = json.loads(row["issued_ids"]) if row["issued_ids"] else None
    trips = sorted({s["decision"] for s in get_steps(conn, run_id) if s["decision"].startswith("deny:budget:")})
    started, ended = row["started_at"], row["ended_at"]
    wall = (datetime.fromisoformat(ended) - datetime.fromisoformat(started)).total_seconds() if ended else None
    return {
        "qid": question["id"], "family": question["family"], "run_id": run_id, "rung": rung,
        "declined": declined, "valid": valid, "scored_citations": 0 if extractive else len(citations),
        "unscored_citations": len(citations) if extractive else 0, "hub_grounded": grounded,
        "correct_strict": disposition_correct(family=question["family"], declined=declined,
                                              valid_citations=valid, hub_grounded_assertions=grounded),
        "correct_lenient": disposition_correct(family=question["family"], declined=declined, valid_citations=valid,
                                               hub_grounded_assertions=grounded, strict=False),
        "false_gap": question["family"] in ANSWERABLE and declined,
        "tokens": sum((row[k] or 0) for k in ("cheap_prompt_tokens", "cheap_completion_tokens",
                                              "deep_prompt_tokens", "deep_completion_tokens")),
        "usd_actual": row["usd_actual"] or 0.0, "trips": trips, "wall_s": wall, "steps": row["steps"],
        **evidence_reached(issued, expected_papers=question["expected_papers"],
                           expected_findings=question["expected_findings"]),
    }


def _frac(k: int, n: int) -> float | None:
    return k / n if n else None


def table(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """A column x slice Tier-1 row (P8-D12), `n` stated on every rate."""
    ev = [r["evidence_reached_paper"] for r in rows if isinstance(r["evidence_reached_paper"], bool)]
    fin = [r["evidence_reached_finding"] for r in rows if isinstance(r["evidence_reached_finding"], float | int)
           and not isinstance(r["evidence_reached_finding"], bool)]
    walls = [r["wall_s"] for r in rows if r["wall_s"] is not None]
    return {
        "n": len(rows),
        "strict": [sum(r["correct_strict"] for r in rows), len(rows)],
        "lenient": [sum(r["correct_lenient"] for r in rows), len(rows)],
        "by_family": {f: [sum(r["correct_strict"] for r in rows if r["family"] == f),
                          sum(1 for r in rows if r["family"] == f)] for f in FAMILIES},
        "false_gap": [sum(r["false_gap"] for r in rows), sum(1 for r in rows if r["family"] in ANSWERABLE)],
        "citation_validity": [sum(r["valid"] for r in rows), sum(r["scored_citations"] for r in rows)],
        "unscored_citations": sum(r["unscored_citations"] for r in rows),
        "rungs": dict(Counter(r["rung"] for r in rows)),
        "evidence_reached_paper": [sum(ev), len(ev)],
        "evidence_reached_finding_mean": statistics.fmean(fin) if fin else None,
        "tokens_median": statistics.median(r["tokens"] for r in rows) if rows else None,
        "usd_actual": sum(r["usd_actual"] for r in rows),
        "trips": dict(Counter(t for r in rows for t in r["trips"])),
        "wall_p50": statistics.median(walls) if walls else None, "wall_max": max(walls) if walls else None,
    }


def _rate(rows: Sequence[dict[str, Any]]) -> tuple[float, int]:
    return sum(r["correct_strict"] for r in rows) / len(rows), len(rows)


def compare(a_r1: Sequence[dict], a_r2: Sequence[dict] | None, b_r1: Sequence[dict],
            b_r2: Sequence[dict] | None, *, spread_from: str) -> dict[str, Any]:
    """`disposition_correct` a vs b by `ahead_verdict` (D138), the P5 form: a repeated column's rate
    is the mean of r1 and r2, its S the r1/r2 gap. `spread_from` names whose S is used: 'b' (the
    loop reference), 'max' (both repeat, the larger, `C2`)."""
    ra1, na1 = _rate(a_r1)
    rb1, nb1 = _rate(b_r1)
    ra2, na2 = _rate(a_r2) if a_r2 else (ra1, na1)
    rb2, nb2 = _rate(b_r2) if b_r2 else (rb1, nb1)
    rate_a, rate_b = (ra1 + ra2) / 2, (rb1 + rb2) / 2
    s_a, s_b = abs(ra1 - ra2), abs(rb1 - rb2)
    spread = s_b if spread_from == "b" else max(s_a, s_b)
    n_a, n_b = min(na1, na2), min(nb1, nb2)
    return {"rate_a": rate_a, "rate_b": rate_b, "a_r1_r2": [ra1, ra2], "b_r1_r2": [rb1, rb2],
            "delta": rate_a - rate_b, "S": spread, "n_a": n_a, "n_b": n_b,
            "verdict": ahead_verdict(rate_a=rate_a, rate_b=rate_b, spread=spread, n_a=n_a, n_b=n_b)}


def compare_validity(a: Sequence[Sequence[dict]], b: Sequence[Sequence[dict]]) -> dict[str, Any]:
    """Valid-citation rate a vs b, each over its r1 and r2 (scored citations only); S the larger
    r1/r2 gap; `n` the smaller scored-citation count."""
    def rates(reps: Sequence[Sequence[dict]]) -> tuple[list[float], int]:
        out, ns = [], []
        for rows in reps:
            k, n = sum(r["valid"] for r in rows), sum(r["scored_citations"] for r in rows)
            out.append(k / n if n else 0.0)
            ns.append(n)
        return out, min(ns)
    ra, na = rates(a)
    rb, nb = rates(b)
    rate_a, rate_b = statistics.fmean(ra), statistics.fmean(rb)
    spread = max(abs(ra[0] - ra[-1]), abs(rb[0] - rb[-1]))
    return {"rate_a": rate_a, "rate_b": rate_b, "a_r1_r2": ra, "b_r1_r2": rb, "delta": rate_a - rate_b,
            "S": spread, "n_a": na, "n_b": nb,
            "verdict": ahead_verdict(rate_a=rate_a, rate_b=rate_b, spread=spread, n_a=na, n_b=nb)}


def m1(plan: Sequence[Sequence[dict]], loop: Sequence[Sequence[dict]], *, structural_green: bool) -> dict[str, Any]:
    """M1 per retriever, slice A: plan becomes the default iff ahead, or not separated with median
    tokens <= 0.6 x loop, and the structural test is green."""
    cmp = compare(plan[0], plan[1], loop[0], loop[1], spread_from="b")
    med_plan = statistics.median(r["tokens"] for rows in plan for r in rows)
    med_loop = statistics.median(r["tokens"] for rows in loop for r in rows)
    cheaper = med_plan <= 0.6 * med_loop
    default = structural_green and (cmp["verdict"] == "ahead_a" or (cmp["verdict"] == "not separated at n" and cheaper))
    return cmp | {"tokens_median_plan": med_plan, "tokens_median_loop": med_loop,
                  "tokens_ratio": med_plan / med_loop if med_loop else None, "structural_green": structural_green,
                  "ruling": "plan-driven becomes the default graph" if default else "plan-driven stays an eval arm"}


def m3(dense: Sequence[Sequence[dict]], fts5: Sequence[Sequence[dict]], *, embed_unavailable: float | None,
       capability_green: bool) -> dict[str, Any]:
    """M3 on slice H, loop column: dense not behind FTS5 on disposition and on valid-citation rate,
    `embed_unavailable` <= 1%, capability test green."""
    disp = compare(dense[0], dense[1], fts5[0], fts5[1], spread_from="max")
    val = compare_validity(dense, fts5)
    ok = (disp["verdict"] != "ahead_b" and val["verdict"] != "ahead_b"
          and embed_unavailable is not None and embed_unavailable <= 0.01 and capability_green)
    return {"disposition": disp, "validity": val, "embed_unavailable": embed_unavailable,
            "capability_green": capability_green,
            "ruling": "dense becomes the live default" if ok else "FTS5 stays the default; dense stays behind the switch"}


def triggers(loop_dense: Sequence[Sequence[dict]], h_ids: frozenset[str]) -> dict[str, Any]:
    """P8-D10 and P8-D11, evaluated on each repeat of the dense loop column; fired if either fires."""
    out: dict[str, Any] = {"P8-D10": [], "P8-D11": []}
    for rows in loop_dense:
        h = [r for r in rows if r["qid"] in h_ids]
        fin = {f: [r["evidence_reached_finding"] for r in h if r["family"] == f
                   and isinstance(r["evidence_reached_finding"], float | int)] for f in ANSWERABLE}
        sp, cp = (statistics.fmean(fin[f]) if fin[f] else None for f in ANSWERABLE)
        cp_gap_h = sum(r["false_gap"] for r in h if r["family"] == "cross_paper")
        d10 = (sp is not None and cp is not None and sp - cp > 0.20) or cp_gap_h >= 2
        out["P8-D10"].append({"finding_sp": sp, "finding_cp": cp, "cp_false_gap_H": cp_gap_h, "fires": d10})
        cp_a = [r for r in rows if r["family"] == "cross_paper"]
        n_gap = sum(r["false_gap"] for r in cp_a)
        out["P8-D11"].append({"cp_false_gap_A": [n_gap, len(cp_a)], "fires": n_gap >= 2})
    for k in ("P8-D10", "P8-D11"):
        out[k] = {"repeats": out[k], "fires": any(x["fires"] for x in out[k])}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, help="the grid working copy (opened read-only)")
    parser.add_argument("--set", required=True)
    parser.add_argument("--attempts", required=True)
    parser.add_argument("--p5-scores", required=True, help="P5 B4 scores.json (arm B rows, M2 side by side)")
    parser.add_argument("--busy-timeout-ms", type=int, required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    qset = load_set(args.set)
    by_id = {q["id"]: q for q in qset.questions}
    entries = [json.loads(line) for line in Path(args.attempts).read_text(encoding="utf-8").splitlines() if line]
    standing = _last_attempts(entries)
    c_ids = slice_c_ids(qset.ids())
    nh_ids = frozenset(qset.ids_by_family().get("not_in_hub", ()))
    slices = slice_membership(list(qset.ids()), slice_c_ids=c_ids, nh_ids=nh_ids)

    conn = connect(args.work, busy_timeout_ms=args.busy_timeout_ms, read_only=True)
    try:
        rows: dict[str, list[dict[str, Any]]] = {}
        for (qid, col), e in sorted(standing.items()):
            rows.setdefault(col, []).append(consult_row(conn, e["run_id"], by_id[qid]))
        dense_attempts = [e["run_id"] for e in entries if e["column"] == "p8-loop-dense" and e.get("run_id")]
        dense_attempts += [e["run_id"] for e in entries if e["column"] == "p8-loop-dense-r2" and e.get("run_id")]
        embed_unav = embed_unavailable_rate(conn, dense_attempts)["rate"]
    finally:
        conn.close()

    def sl(col: str, name: str) -> list[dict[str, Any]]:
        return [r for r in rows[col] if r["qid"] in slices[name]]

    tables = {col: {name: table(sl(col, name)) for name in ("A", "H", "C") if sl(col, name)} for col in sorted(rows)}
    for col, by_slice in tables.items():
        if "H" in by_slice:
            by_slice["H"]["family_rows"] = {
                f: table([r for r in sl(col, "H") if r["family"] == f]) for f in FAMILIES
            }
    steps_trips = {col: [r["qid"] for r in rows[col] if "deny:budget:steps" in r["trips"]]
                   for col in rows if col.startswith("p8-") and "dense" in col}

    verdicts: dict[str, Any] = {"M1": {}, "M2": {}, "M3": {}}
    for ret in ("fts5", "dense"):
        verdicts["M1"][ret] = m1(
            [sl(f"p8-plan-{ret}", "A"), sl(f"p8-plan-{ret}-r2", "A")],
            [sl(f"p8-loop-{ret}", "A"), sl(f"p8-loop-{ret}-r2", "A")], structural_green=STRUCTURAL_TEST_GREEN,
        )
    verdicts["M1"]["dense_deny_budget_steps"] = steps_trips
    verdicts["M2"]["model_effect"] = compare(
        sl("p8-sonnet-fts5", "C"), None, sl("p8-loop-fts5", "C"), sl("p8-loop-fts5-r2", "C"), spread_from="b",
    )
    p5 = json.loads(Path(args.p5_scores).read_text(encoding="utf-8"))
    p5_b = [r for r in p5["rows"] if r["column"] == "B" and r["qid"] in slices["C"]]
    verdicts["M2"]["orchestration_side_by_side_no_verdict"] = {
        "p8-sonnet-fts5": tables["p8-sonnet-fts5"]["C"],
        "p5-arm-B": {
            "n": len(p5_b), "strict": [sum(bool(r.get("correct_strict")) for r in p5_b), len(p5_b)],
            "by_family": {f: [sum(bool(r.get("correct_strict")) for r in p5_b if r["family"] == f),
                              sum(1 for r in p5_b if r["family"] == f)] for f in FAMILIES},
            "citation_validity": p5["summary"]["columns"]["B"]["citation_validity"],
            "classes": p5["summary"]["columns"]["B"]["classes"],
        },
    }
    verdicts["M3"] = m3([sl("p8-loop-dense", "H"), sl("p8-loop-dense-r2", "H")],
                        [sl("p8-loop-fts5", "H"), sl("p8-loop-fts5-r2", "H")],
                        embed_unavailable=embed_unav, capability_green=STRUCTURAL_TEST_GREEN)
    verdicts["triggers"] = triggers([rows["p8-loop-dense"], rows["p8-loop-dense-r2"]], slices["H"])

    report = {"set_version": qset.set_version, "tables": tables, "verdicts": verdicts, "rows": rows}
    Path(args.out).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    logger.info("verdicts written to %s", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
