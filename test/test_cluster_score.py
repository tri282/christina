"""eval/cluster_score.py: the digest scorer (D64) — reachable, covered, fragmented, conflated,
no_idea, unjudgeable, over the D65 `idea` gold shape. One hand-built case per count.
"""

from __future__ import annotations

from typing import Any

from eval.cluster_score import score_digest
from eval.score_recall import Anchor, GoldClaim

SOURCE_FORMAT = "pdf"
SHA = "deadbeef"

DOC_TEXT = "Sentence A here. Sentence B here. Sentence C here. Sentence D here. Sentence F here."


def _span(text: str) -> tuple[int, int]:
    start = DOC_TEXT.index(text)
    return start, start + len(text)


def _gold(gold_id: str, text: str, *, idea: str | None) -> GoldClaim:
    start, end = _span(text)
    return GoldClaim(
        gold_id=gold_id, text=text, merge_group=None,
        anchors=[Anchor(source_format=SOURCE_FORMAT, paper_sha256=SHA, char_start=start, char_end=end)],
        idea=idea,
    )


# g1 -> idea i1 (fragmentable across two findings); g2/g3 -> idea i2 (one finding, conflatable);
# g4 -> idea:null (setup, D62); g5 -> unreachable (no hub claim ever locates it).
GOLD = [
    _gold("g1", "Sentence A here.", idea="i1"),
    _gold("g2", "Sentence B here.", idea="i2"),
    _gold("g3", "Sentence C here.", idea="i2"),
    _gold("g4", "Sentence D here.", idea=None),
    _gold("g5", "Sentence F here.", idea="i3"),
]

CLAIM_TEXTS = [
    "Sentence A here.",     # 0 -> g1 (idea i1)
    "Sentence B here.",     # 1 -> g2 (idea i2)
    "Sentence C here.",     # 2 -> g3 (idea i2)
    "Sentence D here.",     # 3 -> g4 (idea:null)
    "Unrelated nonsense.",  # 4 -> no gold match
]
# Sentence F (g5, idea i3) is never extracted: i3 stays unreachable.

COMMON: dict[str, Any] = {
    "paper_id": 1, "run_id": "r1", "claim_texts": CLAIM_TEXTS, "doc_text": DOC_TEXT,
    "source_format": SOURCE_FORMAT, "paper_sha256": SHA, "gold_version": "g2",
}


def test_reachable_ceiling_excludes_unextracted_idea() -> None:
    # i1 and i2 have an extracted member each; i3 (g5) is never extracted -> not reachable.
    result = score_digest([[0]], GOLD, **COMMON)
    assert result.reachable == 2


def test_covered_when_a_finding_touches_the_idea() -> None:
    result = score_digest([[0]], GOLD, **COMMON)
    assert result.covered == 1  # i1 covered; i2 untouched


def test_fragmented_when_idea_members_split_across_two_findings() -> None:
    # i2's two members (g2, g3) land in two separate findings.
    result = score_digest([[1], [2]], GOLD, **COMMON)
    assert result.fragmented == 1
    assert result.covered == 1  # i2 still covered (>= 1 finding touches it)


def test_conflated_when_one_finding_spans_two_idea_units() -> None:
    result = score_digest([[0, 1]], GOLD, **COMMON)  # g1 (i1) + g2 (i2) in one finding
    assert result.conflated == 1


def test_conflated_excess_is_zero_when_no_finding_spans_two_ideas() -> None:
    result = score_digest([[0], [1, 2]], GOLD, **COMMON)  # i2's own two members, one idea
    assert result.conflated_excess == 0


def test_conflated_excess_counts_extra_ideas_beyond_the_first() -> None:
    result = score_digest([[0, 1]], GOLD, **COMMON)  # g1 (i1) + g2 (i2): 2 ideas, excess 1
    assert result.conflated_excess == 1


def test_no_idea_when_support_maps_only_to_idea_null_claims() -> None:
    result = score_digest([[3]], GOLD, **COMMON)  # g4, idea: null
    assert result.no_idea == 1


def test_unjudgeable_when_support_maps_to_no_gold_claim() -> None:
    result = score_digest([[4]], GOLD, **COMMON)  # "Unrelated nonsense." locates nowhere in gold
    assert result.unjudgeable == 1


def test_claims_in_findings_counts_distinct_support_indices() -> None:
    result = score_digest([[0, 1], [1, 2]], GOLD, **COMMON)
    assert result.findings == 2
    assert result.claims_in_findings == 3  # {0, 1, 2}


def test_reject_counts_pass_through_when_given() -> None:
    result = score_digest([[0]], GOLD, **COMMON, reject_counts={"overlap_dropped": 2})
    assert result.overlap_dropped == 2
    assert result.verbatim_mismatch is None


def test_g4_member_makes_an_unjudgeable_finding_judgeable() -> None:
    """D144: a `v7-reanchor` member added over the unmatched hub claim gives its finding an idea."""
    finding = [[4]]
    before = score_digest(finding, GOLD, **COMMON)
    doc = DOC_TEXT + " Unrelated nonsense."
    start = doc.index("Unrelated nonsense.")
    added = GoldClaim(
        gold_id="g6", text="Unrelated nonsense.", merge_group=None,
        anchors=[Anchor(source_format=SOURCE_FORMAT, paper_sha256=SHA, char_start=start, char_end=start + 19)],
        idea="i2",
    )
    after = score_digest(finding, [*GOLD, added], **{**COMMON, "doc_text": doc, "gold_version": "g4"})
    assert before.unjudgeable == 1
    assert after.unjudgeable == 0
