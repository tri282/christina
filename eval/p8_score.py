"""P8 grid scorer: refuses to pool a column that disagrees on its own stamps, then the mechanical
Tier-1 rows per column (`P8-D12`) - reuses `eval.ab_score`'s `mechanical_row`/`classify_arm_a`/
`scored_run_ids`. See plans/christina/04-plan/phase-8f-grid.md steps 3 and 8; `P8-F7..F11` (the
scored numbers themselves) are written from an actual grid run, out of this module's code-only
scope (no grid has been run yet).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sqlite3
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eval.ab_score import MechanicalRow, classify_arm_a, mechanical_row, scored_run_ids
from eval.ab_set import load_set
from src.hub.db import connect
from src.hub.runs import get_run, get_steps

logger = logging.getLogger(__name__)

#: `D161` iv/`D163`: a run's own stamp columns that must agree across every row pooled into one
#: column - a column mixing two values on any of these is not one experiment, it is two wearing one
#: name (CLAUDE.md's versioned-artifacts rule).
STAMP_KEYS: tuple[str, ...] = ("config_version", "prompt_set_version", "retriever", "rate_card", "code_rev")


class ScorerRefusal(ValueError):
    """P8-D13: raised instead of silently pooling a column with more than one value on a stamp key
    or more than one `upstream`."""


#: The routes the one-upstream rule is applied to, one at a time (P2, operator 2026-09-28): a dense
#: Baseten column has an unrouted chat route and a routed embed route by design.
_ROUTES = {"model.complete": "complete", "model.embed": "embed"}


def upstreams_by_route(steps: Iterable[Any]) -> dict[str, set[str | None]]:
    """Distinct `upstream` per route over `model.complete*` and `model.embed` rows only; tool rows
    are never routed. NULL counts as one value (`D161` iv: an unrouted Baseten route stamps none).
    Only calls that reached a provider count: a denied or failed row never had an upstream."""
    out: dict[str, set[str | None]] = {}
    for s in steps:
        route = _ROUTES.get(s["tool"].partition(":")[0])
        if route is not None and s["decision"].startswith("allow") and s["error"] is None:
            out.setdefault(route, set()).add(s["upstream"])
    return out


@dataclass(frozen=True)
class ScoredColumn:
    label: str
    run_ids: tuple[str, ...]
    stamps: dict[str, str]
    #: The one upstream per route (`"complete"`, `"embed"`); a route the column never used is absent.
    upstreams: dict[str, str | None]
    #: The batch parents' shared `(set_version, hub_base_hash)` (8f step 3).
    batch: tuple[str, str]
    classes: dict[str, str]  # run_id -> arm-A class
    scored_run_ids: tuple[str, ...]
    rows: tuple[MechanicalRow, ...]


def score_column(conn: sqlite3.Connection, label: str, run_ids: list[str]) -> ScoredColumn:
    """One column's rows, refusing outright rather than pooling a disagreement (`P8-D13`)."""
    if not run_ids:
        raise ScorerRefusal(f"column {label!r} has no runs to score")

    maybe_rows = [get_run(conn, rid) for rid in run_ids]
    missing = [rid for rid, row in zip(run_ids, maybe_rows, strict=True) if row is None]
    if missing:
        raise ScorerRefusal(f"column {label!r}: no run row for {missing}")
    rows = [row for row in maybe_rows if row is not None]

    stamps: dict[str, str] = {}
    for key in STAMP_KEYS:
        values = {row[key] for row in rows}  # type: ignore[index]
        if len(values) > 1:
            raise ScorerRefusal(f"column {label!r} has {len(values)} values on {key!r}: {sorted(values)}")
        stamps[key] = next(iter(values))

    batches: set[tuple[str, str]] = set()
    for row in rows:
        parent = get_run(conn, row["parent_run_id"]) if row["parent_run_id"] else None
        if parent is None or parent["eval_arm"] != "p8-batch" or parent["output_json"] is None:
            raise ScorerRefusal(f"column {label!r}: run {row['id']!r} has no p8-batch parent")
        stamped = json.loads(parent["output_json"])
        batches.add((stamped["set_version"], stamped["hub_base_hash"]))
    if len(batches) > 1:
        raise ScorerRefusal(f"column {label!r} mixes batch parents' (set_version, hub_base_hash): {sorted(batches)}")

    by_route = upstreams_by_route(s for rid in run_ids for s in get_steps(conn, rid))
    for route, seen in by_route.items():
        if len(seen) > 1:
            raise ScorerRefusal(f"column {label!r} has {len(seen)} {route} upstreams: {sorted(str(u) for u in seen)}")

    classes = {rid: classify_arm_a(row, get_steps(conn, rid)) for rid, row in zip(run_ids, rows, strict=True)}
    scored = tuple(scored_run_ids(classes))
    return ScoredColumn(
        label=label, run_ids=tuple(run_ids), stamps=stamps,
        upstreams={route: next(iter(seen)) for route, seen in by_route.items()}, batch=next(iter(batches)),
        classes=classes,
        scored_run_ids=scored, rows=tuple(mechanical_row(conn, rid) for rid in scored),
    )


def score_columns(conn: sqlite3.Connection, run_ids_by_column: dict[str, list[str]]) -> dict[str, ScoredColumn]:
    """Every column scored independently; one column's refusal does not hide another's result -
    the caller sees every raised `ScorerRefusal` it triggers, one column at a time, by calling this
    per column rather than swallowing the first."""
    return {label: score_column(conn, label, run_ids) for label, run_ids in run_ids_by_column.items()}


def slice_c_ids(question_ids: Iterable[str]) -> frozenset[str]:
    """Slice C (`D154`): the 30 rows carried from P5's set, every id without the `p8-` prefix."""
    return frozenset(i for i in question_ids if not i.startswith("p8-"))


#: `D164`'s slices: H = the 20 new `p8-*` ids + the 10 `nh` ids (30), C = the 30 P5 slice-C ids,
#: A = every id in the set (50). `nh` is in both H and C. Membership is read off the ids and
#: families the caller passes, never guessed from a count.
def slice_membership(
    question_ids: list[str], *, slice_c_ids: frozenset[str], nh_ids: frozenset[str],
) -> dict[str, frozenset[str]]:
    ids = frozenset(question_ids)
    c = ids & slice_c_ids
    h = (ids - slice_c_ids) | (ids & nh_ids)
    return {"A": ids, "C": c, "H": h}


def valid_citation_rate(conn: sqlite3.Connection, run_ids: list[str]) -> dict[str, Any]:
    """`P8-F7`'s citation-validity term: valid citations over every citation the run scored (D109's
    `output.citations`), summed across the run ids given. Unscored (a run with no `output_json`, or
    an `EXTRACTIVE` rung, whose citations never reached the scorer, `P5-F8`) is reported beside,
    never folded into the denominator."""

    valid = total = unscored = unscored_citations = 0
    for rid in run_ids:
        row = get_run(conn, rid)
        if row is None or row["output_json"] is None:
            unscored += 1
            continue
        citations = json.loads(row["output_json"]).get("citations", [])
        if row["degradation_rung"] == "EXTRACTIVE":
            unscored += 1
            unscored_citations += len(citations)
            continue
        total += len(citations)
        valid += sum(1 for c in citations if c.get("valid"))
    rate = valid / total if total else None
    return {"valid": valid, "total": total, "rate": rate, "unscored_runs": unscored,
            "unscored_citations": unscored_citations, "n": len(run_ids)}


def embed_unavailable_rate(conn: sqlite3.Connection, run_ids: list[str]) -> dict[str, Any]:
    """`D156`: the fraction of a dense column's `search_hub`/`retrieve`-or-`worker` calls that
    failed `embed_unavailable`, over every `search_hub` attempt in the given runs (allowed or
    denied - a denial still attempted the call)."""
    hits = attempts = 0
    for rid in run_ids:
        for s in get_steps(conn, rid):
            if s["tool"] != "search_hub":
                continue
            attempts += 1
            if s["error"] and str(s["error"]).startswith("embed_unavailable"):
                hits += 1
    return {"embed_unavailable": hits, "search_hub_attempts": attempts,
            "rate": hits / attempts if attempts else None}


def _last_attempts(entries: Sequence[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """The attempt that stands per `(question, column)`: the last one logged (a retry supersedes)."""
    last: dict[tuple[str, str], dict[str, Any]] = {}
    for e in entries:
        if e.get("run_id") is not None:
            last[(e["qid"], e["column"])] = e
    return last


def main(argv: list[str] | None = None) -> int:
    """8f step 8: `python -m eval.p8_score` over the grid working copy, read-only. Every column is
    scored on its own; a refusal is reported for that column, never pooled around."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, help="the grid working copy (opened read-only)")
    parser.add_argument("--set", required=True)
    parser.add_argument("--attempts", nargs="+", required=True, help="the runner's attempts.jsonl file(s)")
    parser.add_argument("--busy-timeout-ms", type=int, required=True)
    parser.add_argument("--out", required=True, help="report JSON path")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    qset = load_set(args.set)
    c_ids = slice_c_ids(qset.ids())
    nh_ids = frozenset(qset.ids_by_family().get("not_in_hub", ()))
    families = {q["id"]: q["family"] for q in qset.questions}
    entries = [
        json.loads(line) for path in args.attempts
        for line in Path(path).read_text(encoding="utf-8").splitlines() if line
    ]
    standing = _last_attempts(entries)
    conn = connect(args.work, busy_timeout_ms=args.busy_timeout_ms, read_only=True)
    report: dict[str, Any] = {"set_version": qset.set_version, "columns": {}, "refused": {}}
    try:
        for label in sorted({col for _qid, col in standing}):
            by_qid = {qid: e["run_id"] for (qid, col), e in standing.items() if col == label}
            # Every attempt, superseded ones included: an embed failure that was retried still counts.
            attempted = [e["run_id"] for e in entries if e["column"] == label and e.get("run_id")]
            try:
                scored = score_column(conn, label, list(by_qid.values()))
            except ScorerRefusal as exc:
                report["refused"][label] = str(exc)
                logger.error("%s", exc)
                continue
            slices = slice_membership(list(by_qid), slice_c_ids=c_ids, nh_ids=nh_ids)
            report["columns"][label] = {
                "stamps": scored.stamps, "upstreams": scored.upstreams, "batch": list(scored.batch),
                "classes": scored.classes, "scored_n": len(scored.scored_run_ids),
                "embed_unavailable": embed_unavailable_rate(conn, attempted),
                "slices": {
                    name: {
                        "n": len(ids),
                        "valid_citation": valid_citation_rate(conn, [by_qid[q] for q in sorted(ids)]),
                        "families": {
                            fam: valid_citation_rate(conn, [by_qid[q] for q in sorted(ids) if families[q] == fam])
                            for fam in sorted({families[q] for q in ids})
                        } if name == "H" else None,
                    }
                    for name, ids in slices.items()
                },
                "rows": [dataclasses.asdict(r) for r in scored.rows],
            }
    finally:
        conn.close()
    Path(args.out).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    logger.info("scored %d column(s), refused %d; report %s", len(report["columns"]), len(report["refused"]), args.out)
    return 0 if not report["refused"] else 1


if __name__ == "__main__":
    sys.exit(main())
