"""B5 mechanical scoring of an A/B batch: one final attempt per (question, column), D138 verdict.

Promoted from `data/hub/p5/b4-out/score_b4.py` (D146), no logic change; run as
`python -m eval.ab_batch_score`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from eval.ab_run import COLUMNS
from eval.ab_score import (
    P5_AXIS_VERSION,
    ahead_verdict,
    disposition_correct,
    evidence_reached,
    mechanical_row,
    score_arm_b,
)
from src.mediation.wiring import spend_ceiling

SCORED_CLASSES = {"answer", "is_error", "timeout", "bound:turns", "unparseable_output"}


async def main(*, work: Path, attempts_path: Path, set_path: Path, out: Path, process_max_usd: float) -> None:
    questions = {q["id"]: q for q in json.loads(set_path.read_text())}
    attempts = [json.loads(line) for line in attempts_path.read_text().splitlines() if line]
    final: dict[tuple[str, str], dict] = {}
    for a in attempts:
        final[(a["qid"], a["column"])] = a  # later attempts supersede earlier ones
    conn = sqlite3.connect(work)
    conn.row_factory = sqlite3.Row

    rows: list[dict] = []
    for (qid, column), a in sorted(final.items()):
        q = questions[qid]
        row = conn.execute("SELECT * FROM run WHERE id = ?", (a["run_id"],)).fetchone()
        out_json = json.loads(row["output_json"]) if row["output_json"] else {}
        issued = json.loads(row["issued_ids"]) if row["issued_ids"] else None
        mech = mechanical_row(conn, a["run_id"])
        entry = {"qid": qid, "family": q["family"], "column": column, "class": a["class"],
                 "run_id": a["run_id"], "steps": mech.steps, "cheap_tokens": mech.cheap_tokens,
                 "deep_tokens": mech.deep_tokens, "external_tokens": mech.external_tokens,
                 "usd_notional": mech.usd_notional, "usd_actual": row["usd_actual"],
                 "wall_s": mech.wall_clock_s}
        if a["class"] not in SCORED_CLASSES:
            entry["scored"] = False
            rows.append(entry)
            continue
        if column == "B":
            if a["class"] == "answer":
                scores = await score_arm_b(conn, a["run_id"], process=spend_ceiling(process_max_usd))
                valid = sum(1 for s in scores if s.valid) if isinstance(scores, list) else 0
                n_cites = len(scores) if isinstance(scores, list) else 0
            else:
                valid, n_cites = 0, 0
            declined = out_json.get("degradation_rung") == "GAP"
            wall = (out_json.get("arm_b") or {}).get("duration_api_ms")
            entry["wall_s"] = wall / 1000 if wall else entry["wall_s"]
        else:
            cites = out_json.get("citations", [])
            valid, n_cites = sum(1 for c in cites if c.get("valid")), len(cites)
            declined = row["degradation_rung"] == "GAP"
        grounded = sum(1 for x in out_json.get("assertions", []) if x.get("tag") == "hub-grounded")
        entry |= {
            "scored": True, "declined": declined, "citations": n_cites, "valid": valid,
            "hub_grounded": grounded,
            "correct_strict": disposition_correct(family=q["family"], declined=declined,
                                                  valid_citations=valid, hub_grounded_assertions=grounded),
            "correct_lenient": disposition_correct(family=q["family"], declined=declined, valid_citations=valid,
                                                   hub_grounded_assertions=grounded, strict=False),
            **evidence_reached(issued, expected_papers=q["expected_papers"],
                               expected_findings=q["expected_findings"]),
        }
        rows.append(entry)
    conn.commit()
    conn.close()

    by_col = defaultdict(list)
    for r in rows:
        by_col[r["column"]].append(r)

    def rate(col: str, key: str = "correct_strict", family: str | None = None) -> tuple[int, int]:
        scored = [r for r in by_col[col] if r.get("scored") and (family is None or r["family"] == family)]
        return sum(1 for r in scored if r[key]), len(scored)

    summary: dict = {"axis_version": P5_AXIS_VERSION, "columns": {}}
    for col in COLUMNS:
        k, n = rate(col)
        kl, _ = rate(col, "correct_lenient")
        fam = {f: rate(col, family=f) for f in ("single_paper", "cross_paper", "not_in_hub")}
        scored = [r for r in by_col[col] if r.get("scored")]
        cites = sum(r["citations"] for r in scored)
        valid = sum(r["valid"] for r in scored)
        ev = [r["evidence_reached_paper"] for r in scored if isinstance(r.get("evidence_reached_paper"), bool)]
        walls = [r["wall_s"] for r in scored if r.get("wall_s")]
        summary["columns"][col] = {
            "strict": [k, n], "lenient": [kl, n], "by_family": fam,
            "citation_validity": [valid, cites], "evidence_reached_paper": [sum(ev), len(ev)],
            "classes": dict(Counter(r["class"] for r in by_col[col])),
            "steps_median": statistics.median(r["steps"] for r in scored) if scored else None,
            "tokens_median": statistics.median(
                (r["external_tokens"] or 0) if col == "B" else r["cheap_tokens"] + r["deep_tokens"]
                for r in scored) if scored else None,
            "usd_total": sum((r["usd_notional"] if col == "B" else r["usd_actual"]) or 0 for r in scored),
            "wall_p50": statistics.median(walls) if walls else None, "wall_max": max(walls) if walls else None,
        }
    (a1k, a1n), (a2k, a2n), (bk, bn) = rate("A1"), rate("A2"), rate("B")
    rate_a1, rate_a2 = a1k / a1n, a2k / a2n
    rate_a, rate_b = (rate_a1 + rate_a2) / 2, bk / bn
    spread = abs(rate_a1 - rate_a2)
    summary["primary"] = {
        "rate_a": rate_a, "rate_a1": rate_a1, "rate_a2": rate_a2, "rate_b": rate_b, "spread_S": spread,
        "delta": rate_a - rate_b, "n_a": min(a1n, a2n), "n_b": bn,
        "verdict": ahead_verdict(rate_a=rate_a, rate_b=rate_b, spread=spread, n_a=min(a1n, a2n), n_b=bn),
    }
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, default=str))
    print(json.dumps(summary, indent=1, default=str))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path, help="working copy of the batch hub")
    parser.add_argument("--attempts", required=True, type=Path, help="attempts.jsonl for the batch")
    parser.add_argument("--set", required=True, type=Path, help="frozen question set (questions.json shape)")
    parser.add_argument("--out", required=True, type=Path, help="scores.json output path")
    parser.add_argument("--process-max-usd", required=True, type=float, help="this process's spend ceiling (D176)")
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    asyncio.run(main(work=args.work, attempts_path=args.attempts, set_path=args.set, out=args.out,
                     process_max_usd=args.process_max_usd))
