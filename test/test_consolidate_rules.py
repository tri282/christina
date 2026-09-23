"""The disjointness guard (D63) and the D52 mechanical finding checks, offline."""

from __future__ import annotations

from src.ingest.consolidate_rules import (
    CONSOLIDATION_RULES_VERSION,
    disjointness_guard,
    extract_numbers,
    number_containment_ok,
    polarity_drift,
    validate_finding_indices,
)


def test_cr5_is_the_rules_version():
    assert CONSOLIDATION_RULES_VERSION == "cr5"


def test_a_digit_group_comma_is_formatting_not_two_numbers():
    """A merge that writes "8000" for a claim's "8,000" carries no foreign number."""
    assert extract_numbers("an 8,000 dimensional state") == extract_numbers("an 8000-dimensional state")
    assert extract_numbers("rerank 1,000 hypotheses") == frozenset({"1000"})
    assert extract_numbers("scores of 3,4 and 5") == frozenset({"3", "4", "5"})


# --- extract_numbers (shared with D52 item 2 and D58) -----------------------

def test_extract_numbers_reads_x_and_times_sign_multipliers():
    assert extract_numbers("up to 4x less compute") == frozenset({"4x"})
    assert extract_numbers("a factor of 2 − 4×") == frozenset({"2", "4×"})


# --- validate_finding_indices (D61) -----------------------------------------

def test_validate_finding_indices_rejects_out_of_range_index():
    assert validate_finding_indices([0, 5], 3) == "unresolved_support"


def test_validate_finding_indices_rejects_duplicate_index():
    assert validate_finding_indices([0, 0], 3) == "unresolved_support"


def test_validate_finding_indices_rejects_empty():
    assert validate_finding_indices([], 3) == "unresolved_support"


def test_validate_finding_indices_accepts_a_single_index():
    """D61: the support floor drops to 1 for a would-be verbatim finding."""
    assert validate_finding_indices([0], 3) is None


def test_validate_finding_indices_accepts_a_resolved_set():
    assert validate_finding_indices([0, 1], 3) is None


# --- disjointness_guard (D63) -----------------------------------------------

def test_first_wins_keeps_the_earlier_finding_and_drops_the_later_membership():
    kept, dropped = disjointness_guard([[0, 1], [1, 2]])
    assert kept == [[0, 1], [2]]
    assert dropped == 1


def test_no_overlap_drops_nothing():
    kept, dropped = disjointness_guard([[0, 1], [2, 3]])
    assert kept == [[0, 1], [2, 3]]
    assert dropped == 0


def test_a_finding_left_with_zero_claims_is_an_empty_list_not_an_error():
    kept, dropped = disjointness_guard([[0, 1], [0, 1]])
    assert kept == [[0, 1], []]
    assert dropped == 2


def test_order_is_listing_order_not_sorted():
    kept, dropped = disjointness_guard([[5], [5, 6]])
    assert kept == [[5], [6]]
    assert dropped == 1


# --- D52 mechanical checks ---------------------------------------------------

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
