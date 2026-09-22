"""Per-run, per-paper, per-**label-kind** cluster scorer (D51, D55).

Scores a consolidate run's proposed clusters (its dedupe or merge findings, by their `claim_indices`)
against one gold file's labels, one label kind at a time — `dedupe_candidates` against dedupe
findings, `merge_group` against merge findings, never pooled (D55). A proposed cluster recovers a
labeled one iff it contains >= 2 of its members, mapped hub claim -> gold claim through
`score_recall.py`'s own coverage match. See docs/06-evaluation.md.
"""

from __future__ import annotations

from dataclasses import dataclass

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
    paper_sha256: str, gold_version: str | None,
) -> ClusterScore:
    """`proposed`: each consolidate finding's `claim_indices` of the matching kind."""
    hits_per_proposal = [
        _hub_cluster_to_gold_ids(indices, claim_texts, doc_text, gold, source_format, paper_sha256)
        for indices in proposed
    ]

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
