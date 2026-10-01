"""P9 grid scorer: refuses a column that disagrees on its stamps or batch, then every metric of
`eval/p9_rules.md` per column x slice x repeat and per family on G, the blind adjudication listing
and the adjudicated rescoring (D184, D214, index Gaps (patch 2) Q3, Q8). Read-only.
See plans/christina/04-plan/phase-9j-modes-hybrid.md (9j-a step 6).
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sqlite3
import statistics
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from eval.ab_score import classify_arm_a, scored_run_ids
from eval.ab_set import QuestionSet, load_set, snapshot_hash
from eval.p8_score import STAMP_KEYS, ScorerRefusal, _last_attempts, upstreams_by_route
from eval.p8_verdicts import FAMILIES, consult_row, table
from eval.p9_run import BATCH_ARM, base_label
from src.hub.db import connect
from src.hub.runs import get_run, get_steps

logger = logging.getLogger(__name__)

ADJUDICATION_KEYS = frozenset({"row_id", "paper_sha256", "decision", "reason", "decided_at"})
DECISIONS = frozenset({"accept", "reject"})


def score_column(conn: sqlite3.Connection, label: str, run_ids: list[str]) -> dict[str, Any]:
    """One label's stamps, batch and classes; refuses rather than pools a disagreement on the X5 key
    (`eval_arm` is the label itself) or on the parents' `(set_version, hub_base_sha256)` (D184)."""
    if not run_ids:
        raise ScorerRefusal(f"column {label!r} has no runs to score")
    rows = [get_run(conn, rid) for rid in run_ids]
    if any(r is None for r in rows):
        raise ScorerRefusal(f"column {label!r}: a run id has no row")
    stamps: dict[str, Any] = {}
    for key in STAMP_KEYS:
        values = {r[key] for r in rows}  # type: ignore[index]
        if len(values) > 1:
            raise ScorerRefusal(f"column {label!r} has {len(values)} values on {key!r}: {sorted(map(str, values))}")
        stamps[key] = next(iter(values))
    batches: set[tuple[str, str]] = set()
    for r in rows:
        parent = get_run(conn, r["parent_run_id"]) if r["parent_run_id"] else None  # type: ignore[index]
        if parent is None or parent["eval_arm"] != BATCH_ARM or parent["output_json"] is None:
            raise ScorerRefusal(f"column {label!r}: run {r['id']!r} has no {BATCH_ARM} parent")  # type: ignore[index]
        stamped = json.loads(parent["output_json"])
        batches.add((stamped["set_version"], stamped["hub_base_sha256"]))
    if len(batches) > 1:
        raise ScorerRefusal(f"column {label!r} mixes (set_version, hub_base_sha256): {sorted(batches)}")
    for route, seen in upstreams_by_route(s for rid in run_ids for s in get_steps(conn, rid)).items():
        if len(seen) > 1:
            raise ScorerRefusal(f"column {label!r} has {len(seen)} {route} upstreams: {sorted(map(str, seen))}")
    classes = {rid: classify_arm_a(r, get_steps(conn, rid)) for rid, r in zip(run_ids, rows, strict=True)}  # type: ignore[arg-type]
    return {"stamps": stamps, "batch": list(next(iter(batches))), "classes": classes,
            "scored": scored_run_ids(classes)}


def load_adjudication(path: str | Path | None, qset: QuestionSet) -> tuple[list[dict[str, Any]], str | None]:
    """`eval/p9_adjudication.json` (index Q3): append-only rows of exactly the five keys; one decision
    per `(row_id, paper_sha256)`. Absent file: no adjudication, sha None."""
    if path is None or not Path(path).exists():
        return [], None
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    ids = set(qset.ids())
    seen: set[tuple[str, str]] = set()
    for r in rows:
        if set(r) != ADJUDICATION_KEYS:
            raise ValueError(f"adjudication row needs exactly {sorted(ADJUDICATION_KEYS)}: {r}")
        if r["decision"] not in DECISIONS or r["row_id"] not in ids:
            raise ValueError(f"adjudication row has an unknown decision or row id: {r}")
        key = (r["row_id"], r["paper_sha256"])
        if key in seen:
            raise ValueError(f"second decision for {key}")
        seen.add(key)
    return rows, snapshot_hash(path)


def effective_question(q: dict[str, Any], accepted: dict[str, set[str]], paper_ids: dict[str, int]) -> dict[str, Any]:
    """A row's expectations plus its accepted papers (all columns, both repeats alike)."""
    extra = sorted(accepted.get(q["id"], set()) - set(q["expected_paper_sha256"]))
    missing = [sha for sha in extra if sha not in paper_ids]
    if missing:
        raise ValueError(f"{q['id']}: accepted paper(s) not in the hub: {missing}")
    return q | {"expected_paper_sha256": q["expected_paper_sha256"] + extra,
                "expected_papers": q["expected_papers"] + [paper_ids[sha] for sha in extra]}


def blind_listing(
    conn: sqlite3.Connection, run_ids_by_qid: dict[str, list[str]], qset: QuestionSet,
    decided: set[tuple[str, str]],
) -> list[dict[str, Any]]:
    """Per G cross-paper row, every cited paper outside its expectations, undecided, pooled over every
    column and repeat and carrying no column (the operator's blind input, `p9_rules.md`)."""
    papers = {r["id"]: (r["sha256"], r["title"]) for r in conn.execute("SELECT id, sha256, title FROM paper")}
    out: list[dict[str, Any]] = []
    for q in qset.questions:
        if q["slice"] != "G" or q["family"] != "cross_paper":
            continue
        cited: set[int] = set()
        for rid in run_ids_by_qid.get(q["id"], []):
            row = get_run(conn, rid)
            if row is None or row["output_json"] is None:
                continue
            cited |= {c["paper_id"] for c in json.loads(row["output_json"]).get("citations", [])
                      if c.get("paper_id") is not None and c.get("resolves")}
        for pid in sorted(cited):
            sha, title = papers.get(pid, (None, None))
            if sha is None or sha in q["expected_paper_sha256"] or (q["id"], sha) in decided:
                continue
            out.append({"row_id": q["id"], "question": q["question"], "paper_sha256": sha, "title": title})
    return sorted(out, key=lambda e: (e["row_id"], e["paper_sha256"]))


def p95(values: Sequence[float]) -> float | None:
    """Nearest-rank 95th percentile."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def metrics(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """`p9_rules.md` "Metrics" over one cell: P8's table plus nh declined, USD per consult and the
    runner-clock latency (index Q8); `wall_p50`/`wall_max` are the run-row timestamps, beside it."""
    latency = [r["latency_s"] for r in rows if r.get("latency_s") is not None]
    nh = [r for r in rows if r["family"] == "not_in_hub"]
    return table(rows) | {
        "nh_declined": [sum(r["declined"] for r in nh), len(nh)],
        "usd_per_consult": sum(r["usd_actual"] for r in rows) / len(rows) if rows else None,
        "latency_median_s": statistics.median(latency) if latency else None,
        "latency_p95_s": p95(latency),
    }


def cells(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """column -> slice -> repeat -> metrics, with per-family rows on G."""
    out: dict[str, Any] = {}
    for col in sorted({r["column"] for r in rows}):
        for sl in ("G", "R"):
            for rep in ("r1", "r2"):
                cell = [r for r in rows if r["column"] == col and r["slice"] == sl and r["repeat"] == rep]
                if not cell:
                    continue
                m = metrics(cell)
                if sl == "G":
                    m["families"] = {f: metrics([r for r in cell if r["family"] == f]) for f in FAMILIES}
                out.setdefault(col, {}).setdefault(sl, {})[rep] = m
    return out


def batch_wall_s(segments: list[list[str]]) -> float:
    return sum((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() for a, b in segments)


def score(
    conn: sqlite3.Connection, qset: QuestionSet, entries: list[dict[str, Any]],
    adjudication: list[dict[str, Any]],
) -> dict[str, Any]:
    by_id = {q["id"]: q for q in qset.questions}
    standing = _last_attempts(entries)
    accepted: dict[str, set[str]] = {}
    for a in adjudication:
        if a["decision"] == "accept":
            accepted.setdefault(a["row_id"], set()).add(a["paper_sha256"])
    paper_ids = {r["sha256"]: r["id"] for r in conn.execute("SELECT id, sha256 FROM paper")}
    report: dict[str, Any] = {"columns": {}, "refused": {}, "rows": []}
    parents: set[str] = set()
    for label in sorted({col for _qid, col in standing}):
        by_qid = {qid: e for (qid, col), e in standing.items() if col == label}
        try:
            scored = score_column(conn, label, [e["run_id"] for e in by_qid.values()])
        except ScorerRefusal as exc:
            report["refused"][label] = str(exc)
            logger.error("%s", exc)
            continue
        report["columns"][label] = {k: scored[k] for k in ("stamps", "batch", "classes")} | {
            "scored_n": len(scored["scored"])}
        keep = set(scored["scored"])
        for qid, e in sorted(by_qid.items()):
            if e["run_id"] not in keep:
                continue
            run = get_run(conn, e["run_id"])
            assert run is not None
            parents.add(run["parent_run_id"])
            q = effective_question(by_id[qid], accepted, paper_ids)
            report["rows"].append(consult_row(conn, e["run_id"], q) | {
                "column": base_label(label), "repeat": "r2" if label.endswith("-r2") else "r1",
                "slice": q["slice"], "latency_s": e.get("wall_s"),
            })
    report["cells"] = cells(report["rows"])
    walls = []
    for pid in sorted(parents):
        parent = get_run(conn, pid)
        assert parent is not None
        walls.append({"parent_run_id": pid, "batch_wall_s": batch_wall_s(json.loads(parent["output_json"])["batch_wall"])})
    report["batches"] = walls
    run_ids_by_qid: dict[str, list[str]] = {}
    for (qid, _col), e in standing.items():
        run_ids_by_qid.setdefault(qid, []).append(e["run_id"])
    decided = {(a["row_id"], a["paper_sha256"]) for a in adjudication}
    report["adjudication_pending"] = blind_listing(conn, run_ids_by_qid, qset, decided)
    return report


def main(argv: list[str] | None = None) -> int:
    """`python -m eval.p9_score` over the grid work copy, read-only."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, help="the grid work copy (opened read-only)")
    parser.add_argument("--set", required=True)
    parser.add_argument("--attempts", nargs="+", required=True, help="the runner's attempts.jsonl file(s)")
    parser.add_argument("--adjudication", help="eval/p9_adjudication.json, once the operator has written it")
    parser.add_argument("--busy-timeout-ms", type=int, required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    qset = load_set(args.set)
    adjudication, adjudication_sha = load_adjudication(args.adjudication, qset)
    entries = [json.loads(line) for path in args.attempts
               for line in Path(path).read_text(encoding="utf-8").splitlines() if line]
    conn = connect(args.work, busy_timeout_ms=args.busy_timeout_ms, read_only=True)
    try:
        report = score(conn, qset, entries, adjudication)
    finally:
        conn.close()
    report = {"set_version": qset.set_version, "adjudication_sha256": adjudication_sha,
              "latency_source": "runner monotonic clock around each consult call (attempt log wall_s); "
                                "run-row timestamps beside it as wall_p50/wall_max"} | report
    Path(args.out).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    logger.info("scored %d label(s), refused %d, %d paper(s) pending adjudication; report %s",
                len(report["columns"]), len(report["refused"]), len(report["adjudication_pending"]), args.out)
    return 0 if not report["refused"] else 1


if __name__ == "__main__":
    sys.exit(main())
