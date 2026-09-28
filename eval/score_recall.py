"""Per-claim and per-idea-cluster recall of an ingested hub record against a frozen gold file.

Two matching modes, reported side by side:

- **coverage** (extent-based): did the extractor capture this claim's *location* in the
  document? Compares the gold anchor's `(char_start, char_end)` to the hub claim's own extent,
  recovered by re-running `anchor.locate()` on the persisted `claim.text` against `doc_text` —
  the same lookup ingest itself does to anchor a claim, not the containing (page-sized) span.
- **fidelity** (text-based): did it reproduce the *sentence* verbatim, after normalization?
  Compares `claim.text` itself to the gold claim's text.

Coverage generally exceeds fidelity: the gap is largely the extractor paraphrasing or eliding a
source sentence while still anchoring to the right place in the document (`P0-F56`). Cluster
scoring implements D44's rule (`P0-F57`): a cluster counts as found if any member claim was
found, so an extractor that only caught the abstract's copy of an idea is not scored as missing
four claims. See `plans/christina/04-plan/phase-0/findings.md`, P0-F52/P0-F54/P0-F56/P0-F57.
"""

from __future__ import annotations

import argparse
import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path

from src.hub.db import connect
from src.ingest.anchor import locate, normalize_with_map

logger = logging.getLogger(__name__)

_TRUNCATE = 80


@dataclass(frozen=True)
class Anchor:
    source_format: str
    paper_sha256: str
    char_start: int
    char_end: int


@dataclass(frozen=True)
class GoldClaim:
    gold_id: str
    text: str
    merge_group: str | None
    anchors: list[Anchor]
    idea: str | None = None  # D65: idea-unit id, g2+ only; absent (None) on g1 files


@dataclass(frozen=True)
class DedupeCandidate:
    idea: str
    members: list[str]


@dataclass(frozen=True)
class HubRecord:
    paper_sha256: str
    source_format: str
    doc_text: str
    claim_texts: list[str]


@dataclass(frozen=True)
class ModeResult:
    claims_total: int
    claims_exact: int
    claims_partial: int
    claims_found: int
    clusters_total: int
    clusters_found: int
    missed_clusters: list[list[str]]
    unmatched_anchors: int = 0


def _norm(text: str) -> str:
    # Reuses anchor.normalize_with_map (whitespace collapse, casefold, typographic-hyphen fold)
    # rather than parse.dehyphenate, which needs a whole-document wordlist/haystack that a pair
    # of short claim strings does not have.
    folded, _ = normalize_with_map(text)
    return folded


def load_gold(
    path: Path, adjudications: frozenset[str] | None = None, *, cluster_only_ok: bool = False
) -> tuple[list[GoldClaim], list[DedupeCandidate]]:
    """Gold claims in the requested adjudication classes, plus the `dedupe_candidates` clusters.

    Defaults to `blind` (P0-F52: test-time-compute's recall is against the 55 blind claims, not the
    11 added in adjudication). palimpzest carries no blind claims at all - it is the adjudicated
    paper, 48 `accept` plus 1 `edit` - so scoring it needs the class named explicitly.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    # D144: `g4` credits v7 extraction by construction, so it may never feed a recall/D76 term.
    if data.get("consumer", "").startswith("cluster_score only") and not cluster_only_ok:
        raise ValueError(f"{path}: gold {data.get('gold_version')} is cluster_score-only (D144)")
    wanted = adjudications if adjudications is not None else frozenset({"blind"})
    blind = [
        GoldClaim(
            gold_id=c["gold_id"],
            text=c["text"],
            merge_group=c.get("merge_group"),
            anchors=[
                Anchor(
                    source_format=a["source_format"],
                    paper_sha256=a["paper_sha256"],
                    char_start=a["char_start"],
                    char_end=a["char_end"],
                )
                for a in c["anchors"]
            ],
            idea=c.get("idea"),
        )
        for c in data["claims"]
        if c["adjudication"] in wanted or not wanted
    ]
    dedupe = [
        DedupeCandidate(idea=d["idea"], members=d["members"])
        for d in data.get("dedupe_candidates", [])
    ]
    return blind, dedupe


def build_clusters(
    blind: list[GoldClaim], dedupe_candidates: list[DedupeCandidate]
) -> list[list[str]]:
    """Union merge_group co-membership with dedupe_candidates co-membership (blind members
    only) via union-find; each connected component is one idea unit (D44).

    g2+ files carry no `merge_group`/`dedupe_candidates` (retired, D65) but populate `idea`
    instead — unioned here too, so this one function serves both shapes; g1 files have no `idea`
    and are unaffected. A claim with `idea: null` stays its own singleton, per D65.
    """
    blind_ids = {c.gold_id for c in blind}
    parent = {gid: gid for gid in blind_ids}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    idea_groups: dict[str, list[str]] = {}
    for c in blind:
        if c.idea:
            idea_groups.setdefault(c.idea, []).append(c.gold_id)
    for ids in idea_groups.values():
        for gid in ids[1:]:
            union(ids[0], gid)

    groups: dict[str, list[str]] = {}
    for c in blind:
        if c.merge_group:
            groups.setdefault(c.merge_group, []).append(c.gold_id)
    for ids in groups.values():
        for gid in ids[1:]:
            union(ids[0], gid)

    for cluster in dedupe_candidates:
        members = [m for m in cluster.members if m in blind_ids]
        for gid in members[1:]:
            union(members[0], gid)

    clusters: dict[str, list[str]] = {}
    for gid in blind_ids:
        clusters.setdefault(find(gid), []).append(gid)
    return list(clusters.values())


def fetch_hub_record(db_path: Path, paper_id: int) -> HubRecord:
    with connect(db_path, busy_timeout_ms=5000, read_only=True) as conn:
        paper_row = conn.execute(
            "SELECT sha256, source_format FROM paper WHERE id = ?", (paper_id,)
        ).fetchone()
        if paper_row is None:
            raise ValueError(f"no paper with id={paper_id} in {db_path}")
        doc_row = conn.execute(
            "SELECT text FROM doc_text WHERE paper_id = ?", (paper_id,)
        ).fetchone()
        if doc_row is None:
            raise ValueError(f"no doc_text for paper_id={paper_id} in {db_path}")
        claim_rows = conn.execute(
            "SELECT text FROM claim WHERE paper_id = ?", (paper_id,)
        ).fetchall()
    return HubRecord(
        paper_sha256=paper_row["sha256"],
        source_format=paper_row["source_format"],
        doc_text=doc_row["text"],
        claim_texts=[row["text"] for row in claim_rows],
    )


def locate_extents(hub: HubRecord) -> list[tuple[int, int]]:
    """Each hub claim's own char extent in `doc_text`, via the same `anchor.locate()` lookup
    ingest used to anchor it. A claim not locatable verbatim (P0-F56: paraphrase/elision, or a
    known hub defect where `claim.text` is not contained in its span) contributes no extent."""
    normalized, offsets = normalize_with_map(hub.doc_text)
    extents: list[tuple[int, int]] = []
    unlocatable = 0
    for text in hub.claim_texts:
        found = locate(text, hub.doc_text, offsets, normalized)
        if found is None:
            unlocatable += 1
            continue
        extents.append(found)
    if unlocatable:
        logger.warning("%d/%d hub claims not locatable in doc_text", unlocatable, len(hub.claim_texts))
    return extents


def pick_anchor(claim: GoldClaim, hub: HubRecord) -> Anchor | None:
    """The anchor entry matching this hub record's identity, or None if the gold file carries
    no anchor for this (paper_sha256, source_format) — logged loudly, never silently skipped."""
    for anchor in claim.anchors:
        if anchor.paper_sha256 == hub.paper_sha256 and anchor.source_format == hub.source_format:
            return anchor
    logger.warning(
        "%s: no anchor for paper_sha256=%s source_format=%s (gold has %d anchor(s))",
        claim.gold_id,
        hub.paper_sha256,
        hub.source_format,
        len(claim.anchors),
    )
    return None


def fidelity_status(gold_text: str, claim_texts: list[str]) -> str | None:
    """Returns 'exact', 'partial' (containment either direction), or None."""
    needle = _norm(gold_text)
    normalized = [_norm(t) for t in claim_texts]
    if needle in normalized:
        return "exact"
    if any(needle in hay or hay in needle for hay in normalized):
        return "partial"
    return None


def coverage_status(anchor: Anchor | None, extents: list[tuple[int, int]]) -> str | None:
    """Returns 'exact', 'partial' (either range contains the other), or None."""
    if anchor is None:
        return None
    gs, ge = anchor.char_start, anchor.char_end
    if any(gs == hs and ge == he for hs, he in extents):
        return "exact"
    if any((gs >= hs and ge <= he) or (hs >= gs and he <= ge) for hs, he in extents):
        return "partial"
    return None


def _aggregate(
    blind: list[GoldClaim],
    clusters: list[list[str]],
    statuses: dict[str, str | None],
    unmatched_anchors: int = 0,
) -> ModeResult:
    by_id = {c.gold_id: c for c in blind}
    exact = sum(1 for v in statuses.values() if v == "exact")
    partial = sum(1 for v in statuses.values() if v == "partial")

    found_clusters = 0
    missed_clusters: list[list[str]] = []
    for cluster in clusters:
        if any(statuses[gid] is not None for gid in cluster):
            found_clusters += 1
        else:
            missed_clusters.append(cluster)

    return ModeResult(
        claims_total=len(blind),
        claims_exact=exact,
        claims_partial=partial,
        claims_found=exact + partial,
        clusters_total=len(clusters),
        clusters_found=found_clusters,
        missed_clusters=[
            [by_id[gid].text[:_TRUNCATE] for gid in cluster] for cluster in missed_clusters
        ],
        unmatched_anchors=unmatched_anchors,
    )


def score_fidelity(
    blind: list[GoldClaim], clusters: list[list[str]], hub: HubRecord
) -> ModeResult:
    statuses = {c.gold_id: fidelity_status(c.text, hub.claim_texts) for c in blind}
    return _aggregate(blind, clusters, statuses)


def score_coverage(
    blind: list[GoldClaim], clusters: list[list[str]], hub: HubRecord
) -> ModeResult:
    extents = locate_extents(hub)
    anchors = {c.gold_id: pick_anchor(c, hub) for c in blind}
    unmatched = sum(1 for a in anchors.values() if a is None)
    statuses = {gid: coverage_status(anchor, extents) for gid, anchor in anchors.items()}
    return _aggregate(blind, clusters, statuses, unmatched_anchors=unmatched)


def _report_mode(label: str, result: ModeResult) -> str:
    lines = [
        f"== {label} ==",
        f"claims exact:   {result.claims_exact} / {result.claims_total}",
        f"claims partial: {result.claims_partial} / {result.claims_total}",
        f"claims found:   {result.claims_found} / {result.claims_total}",
        f"clusters found: {result.clusters_found} / {result.clusters_total}",
    ]
    if result.unmatched_anchors:
        lines.append(f"unmatched anchors: {result.unmatched_anchors} (excluded from found, logged)")
    lines.append("missed clusters:")
    if not result.missed_clusters:
        lines.append("  (none)")
    for cluster in result.missed_clusters:
        lines.append(f"  - {cluster}")
    return "\n".join(lines)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gold_file", type=Path, help="e.g. eval/gold/g1/test-time-compute.json")
    parser.add_argument("--db", type=Path, default=Path("data/hub/hub.db"))
    parser.add_argument("--paper-id", type=int, required=True)
    parser.add_argument("--json", action="store_true", help="dump machine-readable JSON instead")
    parser.add_argument(
        "--adjudication",
        default="blind",
        help="comma-separated gold adjudication classes to score, or 'all' "
             "(blind for test-time-compute; accept,edit for palimpzest)",
    )
    args = parser.parse_args()

    classes = frozenset() if args.adjudication == "all" else frozenset(args.adjudication.split(","))
    blind, dedupe_candidates = load_gold(args.gold_file, classes)
    clusters = build_clusters(blind, dedupe_candidates)
    hub = fetch_hub_record(args.db, args.paper_id)
    logger.info(
        "paper_id=%d: %d extracted claims, %d blind gold claims, %d idea clusters",
        args.paper_id,
        len(hub.claim_texts),
        len(blind),
        len(clusters),
    )

    coverage = score_coverage(blind, clusters, hub)
    fidelity = score_fidelity(blind, clusters, hub)

    if args.json:
        print(json.dumps({"coverage": asdict(coverage), "fidelity": asdict(fidelity)}, indent=2))
    else:
        print(_report_mode("coverage (extent-based)", coverage))
        print()
        print(_report_mode("fidelity (text-based)", fidelity))


if __name__ == "__main__":
    main()
