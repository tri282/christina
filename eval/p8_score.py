"""P8 grid scorer: refuses to pool a column that disagrees on its own stamps, then the mechanical
Tier-1 rows per column (`P8-D12`) - reuses `eval.ab_score`'s `mechanical_row`/`classify_arm_a`/
`scored_run_ids`. See plans/christina/04-plan/phase-8f-grid.md steps 3 and 8; `P8-F7..F11` (the
scored numbers themselves) are written from an actual grid run, out of this module's code-only
scope (no grid has been run yet).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from eval.ab_score import MechanicalRow, classify_arm_a, mechanical_row, scored_run_ids
from src.hub.runs import get_run, get_steps

#: `D161` iv/`D163`: a run's own stamp columns that must agree across every row pooled into one
#: column - a column mixing two values on any of these is not one experiment, it is two wearing one
#: name (CLAUDE.md's versioned-artifacts rule).
STAMP_KEYS: tuple[str, ...] = ("config_version", "prompt_set_version", "retriever", "rate_card", "code_rev")


class ScorerRefusal(ValueError):
    """P8-D13: raised instead of silently pooling a column with more than one value on a stamp key
    or more than one `upstream`."""


def _upstreams(conn: sqlite3.Connection, run_id: str) -> set[str | None]:
    """NULL counts as the one value on a Baseten column (`D161` iv: no router, no `upstream`
    stamped) - a column of all-NULL upstreams is one value, not "unknown"."""
    return {s["upstream"] for s in get_steps(conn, run_id)}


@dataclass(frozen=True)
class ScoredColumn:
    label: str
    run_ids: tuple[str, ...]
    stamps: dict[str, str]
    upstream: str | None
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

    all_upstreams: set[str | None] = set()
    for rid in run_ids:
        all_upstreams |= _upstreams(conn, rid)
    if len(all_upstreams) > 1:
        raise ScorerRefusal(f"column {label!r} has {len(all_upstreams)} upstreams: {sorted(str(u) for u in all_upstreams)}")
    upstream = next(iter(all_upstreams)) if all_upstreams else None

    classes = {rid: classify_arm_a(row, get_steps(conn, rid)) for rid, row in zip(run_ids, rows, strict=True)}
    scored = tuple(scored_run_ids(classes))
    return ScoredColumn(
        label=label, run_ids=tuple(run_ids), stamps=stamps, upstream=upstream, classes=classes,
        scored_run_ids=scored, rows=tuple(mechanical_row(conn, rid) for rid in scored),
    )


def score_columns(conn: sqlite3.Connection, run_ids_by_column: dict[str, list[str]]) -> dict[str, ScoredColumn]:
    """Every column scored independently; one column's refusal does not hide another's result -
    the caller sees every raised `ScorerRefusal` it triggers, one column at a time, by calling this
    per column rather than swallowing the first."""
    return {label: score_column(conn, label, run_ids) for label, run_ids in run_ids_by_column.items()}


#: `D154`'s slices: H = every `p8-*` non-Sonnet id (30 nh + the sp/cp split), C = the 30 P5 slice-C
#: ids, A = H | C = every id in the set. Membership is read off the question ids the caller passes,
#: never guessed from a count.
def slice_membership(question_ids: list[str], *, slice_c_ids: frozenset[str]) -> dict[str, frozenset[str]]:
    ids = frozenset(question_ids)
    c = ids & slice_c_ids
    h = ids - slice_c_ids
    return {"A": ids, "C": c, "H": h}


def valid_citation_rate(conn: sqlite3.Connection, run_ids: list[str]) -> dict[str, Any]:
    """`P8-F7`'s citation-validity term: valid citations over every citation the run scored (D109's
    `output.citations`), summed across the run ids given. Unscored (a run with no `output_json`, or
    a rung that never reached the scorer) is reported beside, never folded into the denominator."""

    valid = total = unscored = 0
    for rid in run_ids:
        row = get_run(conn, rid)
        if row is None or row["output_json"] is None:
            unscored += 1
            continue
        citations = json.loads(row["output_json"]).get("citations", [])
        total += len(citations)
        valid += sum(1 for c in citations if c.get("valid"))
    rate = valid / total if total else None
    return {"valid": valid, "total": total, "rate": rate, "unscored_runs": unscored, "n": len(run_ids)}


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
