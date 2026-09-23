"""D84's pre-registered, zero-token measurement: does `method.description` carry gold content a
`claim` extent does not. Read-only (`mode=ro`). Scratch producer per D84 — moves into
`eval/cluster_score.py` as a report row only if the `D82` (3) trigger is pulled.

Uses the scorer's own coverage match (`eval/score_recall.coverage_status`) against `method`'s own
extent, the same way `eval/cluster_score.py` does against `claim`'s.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from eval.cluster_score import idea_units
from eval.score_recall import (
    GoldClaim,
    HubRecord,
    coverage_status,
    load_gold,
    pick_anchor,
)
from src.hub.db import connect

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MethodVsGoldRow:
    paper_id: int
    method_only_members: int
    gold_members_with_idea: int
    method_only_ideas: int
    ideas_total: int
    method_dup: int
    method_rows: int


def _extents(rows: list[tuple[int | None, int | None]]) -> list[tuple[int, int]]:
    return [(s, e) for s, e in rows if s is not None and e is not None]


def score_paper(conn, paper_id: int, gold: list[GoldClaim]) -> MethodVsGoldRow:
    paper = conn.execute("SELECT sha256, source_format FROM paper WHERE id = ?", (paper_id,)).fetchone()
    hub = HubRecord(paper_sha256=paper[0], source_format=paper[1], doc_text="", claim_texts=[])

    claim_extents = _extents(
        conn.execute("SELECT char_start, char_end FROM claim WHERE paper_id = ?", (paper_id,)).fetchall()
    )
    method_extents = _extents(
        conn.execute("SELECT char_start, char_end FROM method WHERE paper_id = ?", (paper_id,)).fetchall()
    )
    method_rows = len(method_extents)

    # "Duplicates a claim extent" is the scorer's own either-contains match (coverage_status),
    # not bare tuple equality: a method and a claim quoting the same sentence do not always trim to
    # byte-identical offsets.
    method_dup = sum(
        1
        for ms, me in method_extents
        if any((ms == cs and me == ce) or (ms >= cs and me <= ce) or (cs >= ms and ce <= me)
               for cs, ce in claim_extents)
    )

    with_idea = [c for c in gold if c.idea]
    method_only: set[str] = set()
    claim_covered: set[str] = set()
    method_covered: set[str] = set()
    for claim in with_idea:
        anchor = pick_anchor(claim, hub)
        if anchor is None:
            continue
        if coverage_status(anchor, claim_extents) is not None:
            claim_covered.add(claim.gold_id)
        if coverage_status(anchor, method_extents) is not None:
            method_covered.add(claim.gold_id)
    method_only = method_covered - claim_covered

    # D84: an idea unit counts only if it has >= 1 member covered by a method AND 0 members
    # covered by a claim -- not merely "one member is method-only", which a claim-covered sibling
    # member of the same idea would already make reachable through `claim`.
    units = idea_units(gold)
    method_only_ideas = sum(
        1
        for members in units.values()
        if any(m in method_covered for m in members) and not any(m in claim_covered for m in members)
    )

    return MethodVsGoldRow(
        paper_id=paper_id,
        method_only_members=len(method_only), gold_members_with_idea=len(with_idea),
        method_only_ideas=method_only_ideas, ideas_total=len(units),
        method_dup=method_dup, method_rows=method_rows,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="methods_vs_gold", description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument(
        "--gold", action="append", required=True,
        help="PAPER_ID=PATH[:ADJUDICATIONS], 'all' or omitted scores every claim in the file",
    )
    parser.add_argument("--out", type=Path, default=None, help="scored rows as JSON")
    args = parser.parse_args(argv)

    conn = connect(args.db, busy_timeout_ms=5000, read_only=True)
    rows: list[MethodVsGoldRow] = []
    for spec in args.gold:
        paper_id, rest = spec.split("=", 1)
        path, _, classes = rest.partition(":")
        wanted = frozenset() if not classes or classes == "all" else frozenset(classes.split(","))
        gold, _dedupe = load_gold(Path(path), wanted)
        rows.append(score_paper(conn, int(paper_id), gold))
    conn.close()

    if args.out:
        args.out.write_text(json.dumps([asdict(r) for r in rows], indent=2), encoding="utf-8")
    print("paper method_only_members/gold_with_idea  method_only_ideas/ideas_total  method_dup/method_rows")
    for r in rows:
        print(
            f"{r.paper_id:>5}   {r.method_only_members:>2}/{r.gold_members_with_idea:<3}"
            f"                       {r.method_only_ideas}/{r.ideas_total}"
            f"                          {r.method_dup}/{r.method_rows}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
