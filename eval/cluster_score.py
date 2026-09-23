"""Per-run, per-paper, per-**label-kind** cluster scorer (D51, D55).

Scores a consolidate run's proposed clusters (its dedupe or merge findings, by their `claim_indices`)
against one gold file's labels, one label kind at a time — `dedupe_candidates` against dedupe
findings, `merge_group` against merge findings, never pooled (D55). A proposed cluster recovers a
labeled one iff it contains >= 2 of its members, mapped hub claim -> gold claim through
`score_recall.py`'s own coverage match. A dedupe label may also be recovered by a merge finding,
because D58 routes a number-divergent dedupe to merge (D59). See docs/06-evaluation.md.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from eval.score_recall import (
    GoldClaim,
    HubRecord,
    coverage_status,
    load_gold,
    pick_anchor,
)
from src.ingest.anchor import locate, normalize_with_map

DEDUPE = "dedupe"
MERGE = "merge"


@dataclass(frozen=True)
class ClusterScore:
    label_kind: str  # "dedupe" | "merge"
    labeled_total: int
    recovered: int
    spurious: int
    split: int
    unjudgeable: int
    gold_version: str | None


def load_labeled_clusters(gold_path, adjudications: frozenset[str] | None) -> tuple[
    list[GoldClaim], dict[str, list[str]], dict[str, list[str]], str | None
]:
    """The gold claims plus two label-kind cluster maps: `dedupe_candidates` as given, and
    `merge_group` co-membership folded into one cluster per group id. Never unioned (D55)."""
    import json

    gold, dedupe_candidates = load_gold(gold_path, adjudications)
    dedupe_clusters = {f"dc{i}": d.members for i, d in enumerate(dedupe_candidates)}

    merge_groups: dict[str, list[str]] = {}
    for claim in gold:
        if claim.merge_group:
            merge_groups.setdefault(claim.merge_group, []).append(claim.gold_id)
    merge_clusters = {g: members for g, members in merge_groups.items() if len(members) >= 2}

    gold_version = json.loads(gold_path.read_text(encoding="utf-8")).get("gold_version")
    return gold, dedupe_clusters, merge_clusters, gold_version


def _hub_cluster_to_gold_ids(
    indices: list[int], claim_texts: list[str], doc_text: str, gold: list[GoldClaim],
    source_format: str, paper_sha256: str,
) -> set[str]:
    """Every gold_id this proposed cluster's members land on, via `score_recall`'s own coverage
    match (a hub claim's own extent, located exactly as ingest anchored it, against each gold
    claim's anchor for this (paper, format))."""
    normalized, offsets = normalize_with_map(doc_text)
    hub = HubRecord(paper_sha256=paper_sha256, source_format=source_format, doc_text=doc_text, claim_texts=[])
    hits: set[str] = set()
    for i in indices:
        found = locate(claim_texts[i], doc_text, offsets, normalized)
        if found is None:
            continue
        for claim in gold:
            anchor = pick_anchor(claim, hub)
            if coverage_status(anchor, [found]) is not None:
                hits.add(claim.gold_id)
    return hits


def score(
    proposed: list[list[int]], labeled_clusters: dict[str, list[str]], *, label_kind: str,
    claim_texts: list[str], doc_text: str, gold: list[GoldClaim], source_format: str,
    paper_sha256: str, gold_version: str | None, routed: list[list[int]] | None = None,
) -> ClusterScore:
    """`proposed`: each consolidate finding's `claim_indices` of the matching kind. `routed`: the
    other kind's findings, which may recover a label but are never counted spurious here (D59)."""
    def hits(indices: list[int]) -> set[str]:
        return _hub_cluster_to_gold_ids(indices, claim_texts, doc_text, gold, source_format, paper_sha256)

    hits_per_proposal = [hits(indices) for indices in proposed]
    routed_hits = [hits(indices) for indices in routed or []]

    recovered_labels: set[str] = set()
    spurious = 0
    unjudgeable = 0
    for hits in hits_per_proposal:
        if not hits:
            unjudgeable += 1
            continue
        matched = False
        for label, members in labeled_clusters.items():
            if len(hits & set(members)) >= 2:
                recovered_labels.add(label)
                matched = True
        if not matched:
            spurious += 1

    for found in routed_hits:
        for label, members in labeled_clusters.items():
            if len(found & set(members)) >= 2:
                recovered_labels.add(label)

    split = 0
    for label, members in labeled_clusters.items():
        if label in recovered_labels:
            continue
        proposals_touching = sum(1 for hits in hits_per_proposal if hits & set(members))
        if proposals_touching >= 2:
            split += 1

    return ClusterScore(
        label_kind=label_kind, labeled_total=len(labeled_clusters), recovered=len(recovered_labels),
        spurious=spurious, split=split, unjudgeable=unjudgeable, gold_version=gold_version,
    )


def _hub_paper(conn: sqlite3.Connection, paper_id: int) -> tuple[str, str, str, list[str]]:
    """sha256, source_format, doc_text, and claim texts in `claim.id` order: the local-index order a
    consolidate-entry run numbered them in (`load_consolidate_entry`)."""
    paper = conn.execute("SELECT sha256, source_format FROM paper WHERE id = ?", (paper_id,)).fetchone()
    doc = conn.execute("SELECT text FROM doc_text WHERE paper_id = ?", (paper_id,)).fetchone()
    claims = [r[0] for r in conn.execute("SELECT text FROM claim WHERE paper_id = ? ORDER BY id", (paper_id,))]
    return paper[0], paper[1], doc[0], claims


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cluster_score", description="score a consolidation sweep")
    parser.add_argument("sweep", type=Path, help="the harness's --out file")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--gold", action="append", required=True,
                        help="PAPER_ID=PATH:ADJUDICATIONS, e.g. 10=eval/gold/g1/test-time-compute.json:blind")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    golds = {}
    for spec in args.gold:
        paper_id, rest = spec.split("=", 1)
        path, classes = rest.rsplit(":", 1)
        golds[int(paper_id)] = load_labeled_clusters(Path(path), frozenset(classes.split(",")))

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    rows = []
    for run in json.loads(args.sweep.read_text(encoding="utf-8")):
        if run["paper_id"] not in golds or run["run_id"] is None:
            continue
        gold, dedupe_labels, merge_labels, gold_version = golds[run["paper_id"]]
        sha, fmt, doc_text, claim_texts = _hub_paper(conn, run["paper_id"])
        output = json.loads(conn.execute("SELECT output_json FROM run WHERE id = ?", (run["run_id"],)).fetchone()[0])
        dedupes = [f["claim_indices"] for f in output["findings"] if f["kind"] == DEDUPE]
        merges = [f["claim_indices"] for f in output["findings"] if f["kind"] == MERGE]
        common = {"claim_texts": claim_texts, "doc_text": doc_text, "gold": gold, "source_format": fmt,
                      "paper_sha256": sha, "gold_version": gold_version}
        for result in (
            score(dedupes, dedupe_labels, label_kind=DEDUPE, routed=merges, **common),
            score(merges, merge_labels, label_kind=MERGE, **common),
        ):
            rows.append({"paper_id": run["paper_id"], "arm": run["arm"], "replicate": run["replicate"],
                         "run_id": run["run_id"], **asdict(result)})
    conn.close()

    if args.out:
        args.out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print("paper arm         r  kind    labeled recovered spurious split unjudgeable gold")
    for r in rows:
        print(f"{r['paper_id']:>5} {r['arm']:11s} {r['replicate']}  {r['label_kind']:7s} {r['labeled_total']:>7} "
              f"{r['recovered']:>9} {r['spurious']:>8} {r['split']:>5} {r['unjudgeable']:>11} {r['gold_version']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
