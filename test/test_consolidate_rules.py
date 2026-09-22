"""Tier 1 (D50) and the D52 mechanical finding checks, offline.

`b21a`/`b21b` and the "4x" cluster's texts come from `eval/gold/g1/test-time-compute.json`, jq'd
out and embedded here rather than imported (`eval/` is gitignored, CLAUDE.md).
"""

from __future__ import annotations

from src.ingest.consolidate_rules import (
    CONSOLIDATION_RULES_VERSION,
    extract_numbers,
    near_verbatim,
    number_containment_ok,
    polarity_drift,
    tier1_clusters,
    validate_support,
)

B21A = "As shown in Figure 3 (left), with smaller generation budgets, beam search significantly outperforms best-of-N."
B21B = (
    "However, as the budget is scaled up, these improvements greatly diminish, with beam search "
    "often underperforming the best-of-N baseline."
)

FOUR_X_CLUSTER = [
    (
        "By appropriately allocating test-time compute in this way, we are able to greatly improve "
        "test-time compute scaling, surpassing the performance of a best-of-N baseline while only using "
        "about 4x less computation with both revisions and search (Sections 5 and 6"
    ),
    (
        "Moreover, by selecting the best search setting for a given question difficulty and test-time "
        "compute budget, we can nearly outperform best-of-N using up to 4x less test-time compute."
    ),
    (
        "For both oracle and predicted difficulty bins, we see that compute-optimal scaling can "
        "outperform best-of-N using up to 4x less test-time compute (e.g. 64 samples verses 256"
    ),
    (
        "By applying such a compute-optimal scaling strategy, we find that can improve the efficiency "
        "of test-time compute scaling by a factor of 2 − 4×."
    ),
    (
        "Using this compute-optimal strategy, we can improve the efficiency of test-time compute "
        "scaling by more than 4× compared to a best-of-N baseline."
    ),
]


def test_cr1_is_the_rules_version():
    assert CONSOLIDATION_RULES_VERSION == "cr1"


# --- near_verbatim (D50) ---------------------------------------------------

def test_b21a_and_b21b_stay_apart():
    assert near_verbatim(B21A, B21B) is False


def test_exact_duplicate_joins():
    assert near_verbatim("Compute-optimal scaling beats best-of-N with 4x less compute.",
                          "Compute-optimal scaling beats best-of-N with 4x less compute.") is True


def test_contiguous_subsequence_joins():
    whole = "We show that compute-optimal scaling beats best-of-N with 4x less compute overall."
    part = "compute-optimal scaling beats best-of-N with 4x less compute"
    assert near_verbatim(whole, part) is True


def test_a_pair_differing_only_in_a_number_stays_apart():
    a = "Compute-optimal scaling beats best-of-N with 4x less compute."
    b = "Compute-optimal scaling beats best-of-N with 8x less compute."
    assert near_verbatim(a, b) is False


def test_a_pair_differing_only_in_polarity_stays_apart():
    a = "Beam search outperforms best-of-N with 4x less compute."
    b = "Beam search does not outperform best-of-N with 4x less compute."
    assert near_verbatim(a, b) is False


def test_four_x_cluster_is_left_to_tier_2():
    """D50: reworded restatements fall to tier 2. Pins `cr1`'s catch on the five "4x" claims at 0;
    a rule change that moves it is a new rules version."""
    assert tier1_clusters(FOUR_X_CLUSTER) == []


# --- extract_numbers (shared with D52 item 2) -------------------------------

def test_extract_numbers_reads_x_and_times_sign_multipliers():
    assert extract_numbers("up to 4x less compute") == frozenset({"4x"})
    assert extract_numbers("a factor of 2 − 4×") == frozenset({"2", "4×"})


# --- D52 mechanical checks ---------------------------------------------------

def test_validate_support_rejects_out_of_range_index():
    assert validate_support([0, 5], 3, kind="merge", canonical_index=None) == "unresolved_support"


def test_validate_support_rejects_duplicate_index():
    assert validate_support([0, 0], 3, kind="merge", canonical_index=None) == "unresolved_support"


def test_validate_support_rejects_fewer_than_two():
    assert validate_support([0], 3, kind="merge", canonical_index=None) == "unresolved_support"


def test_validate_support_rejects_a_canonical_outside_the_support_set():
    assert validate_support([0, 1], 3, kind="dedupe", canonical_index=2) == "unresolved_support"


def test_validate_support_accepts_a_resolved_dedupe():
    assert validate_support([0, 1], 3, kind="dedupe", canonical_index=0) is None


def test_number_containment_rejects_a_foreign_number():
    ok = number_containment_ok("improves accuracy by 4x", ["improves accuracy", "by a wide margin"])
    assert ok is False


def test_number_containment_accepts_numbers_present_in_support():
    ok = number_containment_ok("improves accuracy by 4x", ["accuracy improves 4x over baseline"])
    assert ok is True


def test_polarity_drift_is_reported_not_gated():
    drift = polarity_drift("the method fails to generalize", ["the method generalizes well"])
    assert "fails" in drift
    assert isinstance(drift, frozenset)


def test_polarity_drift_is_empty_when_support_carries_the_marker():
    drift = polarity_drift("the method does not generalize", ["the method does not generalize well"])
    assert drift == frozenset()
