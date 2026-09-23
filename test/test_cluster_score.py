"""eval/cluster_score.py: per-label-kind cluster recovery (D51, D55) — recovered, spurious, split,
unjudgeable, never pooled across dedupe_candidates and merge_group.
"""

from __future__ import annotations

import json

from eval.cluster_score import load_labeled_clusters, score
from eval.score_recall import Anchor, GoldClaim

SOURCE_FORMAT = "pdf"
SHA = "deadbeef"

DOC_TEXT = "Sentence A here. Sentence B here. Sentence C here. Sentence D here. Sentence F here."


def _span(text: str) -> tuple[int, int]:
    start = DOC_TEXT.index(text)
    return start, start + len(text)


def _gold_claim(gold_id: str, text: str, *, merge_group: str | None = None) -> GoldClaim:
    start, end = _span(text)
    return GoldClaim(
        gold_id=gold_id, text=text, merge_group=merge_group,
        anchors=[Anchor(source_format=SOURCE_FORMAT, paper_sha256=SHA, char_start=start, char_end=end)],
    )


GOLD = [
    _gold_claim("g1", "Sentence A here."),
    _gold_claim("g2", "Sentence B here.", merge_group="m1"),
    _gold_claim("g3", "Sentence C here.", merge_group="m1"),
    _gold_claim("g4", "Sentence D here."),
    _gold_claim("g5", "Sentence F here."),
]
DEDUPE_CLUSTERS = {"d1": ["g1", "g4"], "d2": ["g1", "g5"]}
MERGE_CLUSTERS = {"m1": ["g2", "g3"]}

CLAIM_TEXTS = [
    "Sentence A here.",     # 0 -> g1
    "Sentence D here.",     # 1 -> g4
    "Sentence B here.",     # 2 -> g2
    "Sentence C here.",     # 3 -> g3
    "Unrelated nonsense.",  # 4 -> no match
    "Sentence F here.",     # 5 -> g5
    "Also unrelated junk.", # 6 -> no match
]


def test_dedupe_recovered_spurious_split_unjudgeable():
    proposed = [[0, 1], [3, 5], [4, 6]]
    result = score(
        proposed, DEDUPE_CLUSTERS, label_kind="dedupe", claim_texts=CLAIM_TEXTS, doc_text=DOC_TEXT,
        gold=GOLD, source_format=SOURCE_FORMAT, paper_sha256=SHA, gold_version="g1",
    )
    assert result.labeled_total == 2
    assert result.recovered == 1  # d1: [0, 1] -> g1, g4, both members
    assert result.spurious == 1  # [3, 5] -> g3, g5: no label has both
    assert result.split == 1  # d2 (g1, g5): touched by two separate proposals, never together
    assert result.unjudgeable == 1  # [4, 6]: neither claim locates in doc_text


def test_merge_never_pools_with_dedupe_labels():
    proposed = [[2, 3], [0, 2]]
    result = score(
        proposed, MERGE_CLUSTERS, label_kind="merge", claim_texts=CLAIM_TEXTS, doc_text=DOC_TEXT,
        gold=GOLD, source_format=SOURCE_FORMAT, paper_sha256=SHA, gold_version="g1",
    )
    assert result.labeled_total == 1
    assert result.recovered == 1  # [2, 3] -> g2, g3, m1's whole membership
    assert result.spurious == 1  # [0, 2] -> g1, g2: not 2 members of any labeled merge group
    assert result.split == 0
    assert result.unjudgeable == 0


def test_load_labeled_clusters_keeps_dedupe_and_merge_apart(tmp_path):
    gold_path = tmp_path / "g.json"
    gold_path.write_text(
        json.dumps(
            {
                "gold_version": "g3",
                "claims": [
                    {"gold_id": "g1", "text": "x", "adjudication": "blind", "merge_group": "m1", "anchors": []},
                    {"gold_id": "g2", "text": "y", "adjudication": "blind", "merge_group": "m1", "anchors": []},
                    {"gold_id": "g3", "text": "z", "adjudication": "blind", "merge_group": None, "anchors": []},
                ],
                "dedupe_candidates": [{"idea": "d1", "members": ["g1", "g3"]}],
            }
        ),
        encoding="utf-8",
    )
    gold, dedupe_clusters, merge_clusters, gold_version = load_labeled_clusters(gold_path, None)
    assert dedupe_clusters == {"dc0": ["g1", "g3"]}
    assert merge_clusters == {"m1": ["g1", "g2"]}
    assert gold_version == "g3"
    assert {c.gold_id for c in gold} == {"g1", "g2", "g3"}


def test_a_merge_finding_recovers_a_dedupe_label_and_is_never_spurious_there():
    """D59: D58 routes a number-divergent dedupe to merge, so a merge over >= 2 of a dedupe label's
    members recovers it; a routed merge that matches no dedupe label is not a dedupe false positive."""
    result = score(
        [], DEDUPE_CLUSTERS, label_kind="dedupe", claim_texts=CLAIM_TEXTS, doc_text=DOC_TEXT,
        gold=GOLD, source_format=SOURCE_FORMAT, paper_sha256=SHA, gold_version="g1",
        routed=[[0, 1], [3, 5]],
    )
    assert (result.recovered, result.spurious, result.unjudgeable) == (1, 0, 0)
