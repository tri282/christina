"""Tests for eval/score_recall.py: fidelity (text) and coverage (extent) matching, D44 clusters."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval.score_recall import (
    Anchor,
    DedupeCandidate,
    GoldClaim,
    build_clusters,
    coverage_status,
    fidelity_status,
    load_gold,
)


def test_fidelity_exact_match_after_normalization() -> None:
    # Typographic hyphen (U+2011) in the gold text, ASCII hyphen in the extracted claim,
    # plus a casing/whitespace difference (P0-F47).
    gold = "Beam search under‑performs   best-of-N"
    extracted = ["beam search under-performs best-of-N"]
    assert fidelity_status(gold, extracted) == "exact"


def test_fidelity_containment_match_either_direction() -> None:
    gold = "compute-optimal scaling beats best-of-N with roughly 4x less compute"
    extracted = ["Figure 3 shows compute-optimal scaling beats best-of-N with roughly 4x less compute overall."]
    assert fidelity_status(gold, extracted) == "partial"

    gold_superset = "This paragraph restates that compute-optimal scaling beats best-of-N overall."
    extracted_subset = ["compute-optimal scaling beats best-of-N"]
    assert fidelity_status(gold_superset, extracted_subset) == "partial"


def test_fidelity_no_match_returns_none() -> None:
    assert fidelity_status("beam search wins at low budget", ["completely unrelated sentence"]) is None


def test_coverage_exact_and_partial_extent() -> None:
    anchor = Anchor(source_format="pdf", paper_sha256="sha", char_start=100, char_end=150)
    assert coverage_status(anchor, extents=[(100, 150)]) == "exact"
    assert coverage_status(anchor, extents=[(90, 160)]) == "partial"  # hub extent contains gold
    assert coverage_status(anchor, extents=[(120, 140)]) == "partial"  # gold extent contains hub
    assert coverage_status(anchor, extents=[(500, 600)]) is None


def test_coverage_none_when_no_matching_anchor() -> None:
    assert coverage_status(None, extents=[(0, 10)]) is None


def test_found_by_extent_not_by_text() -> None:
    # A light edit (typo fix / elision, P0-F56) keeps the hub claim anchored to the same
    # location as the gold quote, but the normalized text no longer contains/matches it.
    gold_text = "beam search significantly outperforms best-of-N at small generation budgets"
    hub_text = "beam search outperforms best of N at small budgets, per Figure 3"  # edited, unrelated wrapper

    anchor = Anchor(source_format="pdf", paper_sha256="sha", char_start=1000, char_end=1080)
    hub_extents = [(1000, 1080)]

    assert coverage_status(anchor, hub_extents) == "exact"
    assert fidelity_status(gold_text, [hub_text]) is None


def test_cluster_found_via_single_member() -> None:
    blind = [
        GoldClaim(gold_id="a1", text="idea stated in the abstract", merge_group=None, anchors=[]),
        GoldClaim(
            gold_id="a2", text="same idea restated in the results section", merge_group=None, anchors=[]
        ),
    ]
    dedupe = [DedupeCandidate(idea="one idea, two claims", members=["a1", "a2"])]
    clusters = build_clusters(blind, dedupe)
    assert len(clusters) == 1


def test_cluster_genuinely_missed() -> None:
    blind = [
        GoldClaim(
            gold_id="b1", text="beam search underperforms at high budget", merge_group="m1", anchors=[]
        ),
        GoldClaim(gold_id="b2", text="lookahead search underperforms too", merge_group="m1", anchors=[]),
    ]
    clusters = build_clusters(blind, dedupe_candidates=[])
    assert len(clusters) == 1
    assert set(clusters[0]) == {"b1", "b2"}


def test_build_clusters_reads_idea_partition_for_g2_plus() -> None:
    # D65 shape: no merge_group/dedupe_candidates, one `idea` id per claim, idea:null its own class.
    blind = [
        GoldClaim(gold_id="a1", text="idea one, restated", merge_group=None, anchors=[], idea="i1"),
        GoldClaim(gold_id="a2", text="idea one, again", merge_group=None, anchors=[], idea="i1"),
        GoldClaim(gold_id="a3", text="a setup fact", merge_group=None, anchors=[], idea=None),
    ]
    clusters = build_clusters(blind, dedupe_candidates=[])
    assert {frozenset(c) for c in clusters} == {frozenset({"a1", "a2"}), frozenset({"a3"})}


def test_load_gold_parses_idea_field_and_leaves_it_none_on_g1_shape() -> None:
    assert GoldClaim(gold_id="x", text="t", merge_group=None, anchors=[]).idea is None


def test_merge_group_and_dedupe_candidate_union() -> None:
    # b25c/b30 share a merge_group; the dedupe cluster also links b25c to b04 and b32 (as in
    # the real gold set) — union-find must merge all four into one idea unit.
    blind = [
        GoldClaim(gold_id="b04", text="4x less compute, headline", merge_group=None, anchors=[]),
        GoldClaim(
            gold_id="b25c", text="4x less compute, results section", merge_group="m25", anchors=[]
        ),
        GoldClaim(gold_id="b30", text="4x less compute, discussion", merge_group="m25", anchors=[]),
        GoldClaim(gold_id="b32", text="4x less compute, conclusion", merge_group=None, anchors=[]),
    ]
    dedupe = [DedupeCandidate(idea="4x less compute", members=["b04", "b25c", "b30", "b32"])]
    clusters = build_clusters(blind, dedupe)
    assert len(clusters) == 1
    assert set(clusters[0]) == {"b04", "b25c", "b30", "b32"}


def _gold_file(tmp_path: Path, **header: str) -> Path:
    path = tmp_path / "gold.json"
    path.write_text(json.dumps({"gold_version": "g4", **header, "claims": []}), encoding="utf-8")
    return path


def test_load_gold_refuses_cluster_only_gold_by_default(tmp_path: Path) -> None:
    path = _gold_file(tmp_path, consumer="cluster_score only; never a score_recall / D76 term (D144)")
    with pytest.raises(ValueError, match="cluster_score-only"):
        load_gold(path)
    assert load_gold(path, cluster_only_ok=True) == ([], [])


def test_load_gold_accepts_gold_without_a_consumer_restriction(tmp_path: Path) -> None:
    assert load_gold(_gold_file(tmp_path)) == ([], [])
