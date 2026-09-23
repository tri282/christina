"""D76's pre-registered extract acceptance report: reachable idea units, gold claims matched (all
adjudications), `missed-*` gold claims matched, and `unresolvable_span / proposed`, per labeled
paper, off any hub path. Read-only (`mode=ro`); no write path exists in this module.

`missed-*` claims are the gold rows whose `gold_id` contains `-missed-` (the labels added to name
what the superseded extract prompt dropped). `unresolvable_span` is counted directly off
`rejects.paper_id` (the kind is raised only in `validate`/`_collect`, extraction's own path, so no
run join is needed for it); `proposed` sums `run.proposed_claims` over the ingest run_id(s) that
left a `rejects` row for this paper — a paper ingested with zero rejects of any kind has no run_id
to find this way, and `proposed` is reported as `None` rather than guessed. See D76, D64.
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
from src.ingest.anchor import locate, normalize_with_map

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AcceptanceRow:
    paper_id: int
    reachable_ideas: int
    ideas_total: int
    gold_matched: int
    gold_total: int
    missed_matched: int
    missed_total: int
    unresolvable_span: int
    proposed_claims: int | None


def _paper_claims(conn, paper_id: int) -> tuple[str, str, str, list[str]]:
    paper = conn.execute("SELECT sha256, source_format FROM paper WHERE id = ?", (paper_id,)).fetchone()
    doc = conn.execute("SELECT text FROM doc_text WHERE paper_id = ?", (paper_id,)).fetchone()
    claim_texts = [
        r[0] for r in conn.execute("SELECT text FROM claim WHERE paper_id = ? ORDER BY id", (paper_id,))
    ]
    return paper[0], paper[1], doc[0], claim_texts


def _matched(gold: list[GoldClaim], hub: HubRecord, doc_text: str) -> set[str]:
    """gold_ids whose anchor is covered ('exact' or 'partial') by some hub claim's own extent,
    the same coverage match `cluster_score`'s reachability uses."""
    normalized, offsets = normalize_with_map(doc_text)
    extents = [
        found for text in hub.claim_texts if (found := locate(text, doc_text, offsets, normalized)) is not None
    ]
    matched: set[str] = set()
    for claim in gold:
        anchor = pick_anchor(claim, hub)
        if coverage_status(anchor, extents) is not None:
            matched.add(claim.gold_id)
    return matched


def _proposed_claims(conn, paper_id: int) -> int | None:
    """Sum `run.proposed_claims` over the ingest run_id(s) that left a rejects row for this paper.
    None when the paper has zero rejects: there is then no run_id to trace back to (residual, D76)."""
    run_ids = [
        r[0] for r in conn.execute("SELECT DISTINCT run_id FROM rejects WHERE paper_id = ?", (paper_id,))
    ]
    if not run_ids:
        return None
    placeholders = ",".join("?" * len(run_ids))
    total = conn.execute(
        f"SELECT COALESCE(SUM(proposed_claims), 0) FROM run WHERE kind = 'ingest' AND id IN ({placeholders})",
        run_ids,
    ).fetchone()[0]
    return int(total)


def score_paper(conn, paper_id: int, gold: list[GoldClaim]) -> AcceptanceRow:
    sha, fmt, doc_text, claim_texts = _paper_claims(conn, paper_id)
    hub = HubRecord(paper_sha256=sha, source_format=fmt, doc_text=doc_text, claim_texts=claim_texts)

    matched = _matched(gold, hub, doc_text)
    missed = [c for c in gold if "-missed-" in c.gold_id]

    units = idea_units(gold)
    reachable = sum(1 for members in units.values() if any(m in matched for m in members))

    unresolvable_span = conn.execute(
        "SELECT COUNT(*) FROM rejects WHERE paper_id = ? AND kind = 'unresolvable_span'", (paper_id,)
    ).fetchone()[0]

    return AcceptanceRow(
        paper_id=paper_id,
        reachable_ideas=reachable, ideas_total=len(units),
        gold_matched=len(matched), gold_total=len(gold),
        missed_matched=sum(1 for c in missed if c.gold_id in matched), missed_total=len(missed),
        unresolvable_span=int(unresolvable_span),
        proposed_claims=_proposed_claims(conn, paper_id),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="extract_acceptance", description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument(
        "--gold", action="append", required=True,
        help="PAPER_ID=PATH[:ADJUDICATIONS], 'all' or omitted scores every claim in the file",
    )
    parser.add_argument("--out", type=Path, default=None, help="scored rows as JSON")
    args = parser.parse_args(argv)

    conn = connect(args.db, busy_timeout_ms=5000, read_only=True)
    rows: list[AcceptanceRow] = []
    for spec in args.gold:
        paper_id, rest = spec.split("=", 1)
        path, _, classes = rest.partition(":")
        wanted = frozenset() if not classes or classes == "all" else frozenset(classes.split(","))
        gold, _dedupe = load_gold(Path(path), wanted)
        rows.append(score_paper(conn, int(paper_id), gold))
    conn.close()

    if args.out:
        args.out.write_text(json.dumps([asdict(r) for r in rows], indent=2), encoding="utf-8")
    print("paper reachable/ideas  gold_matched/total  missed_matched/total  unresolvable_span  proposed")
    for r in rows:
        print(
            f"{r.paper_id:>5}   {r.reachable_ideas:>2}/{r.ideas_total:<2}          "
            f"{r.gold_matched:>3}/{r.gold_total:<3}            {r.missed_matched:>2}/{r.missed_total:<2}"
            f"                 {r.unresolvable_span:>4}             {r.proposed_claims}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
