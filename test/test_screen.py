"""D186: the pure screen route, its edges (>= on both), the second look's verdicts, and blocked spans."""

from __future__ import annotations

import pytest

from src.ingest.screen import (
    Route,
    SpanScore,
    after_second,
    content_filtered,
    route,
    second_verdict,
)
from src.mediation.executor import CallFailed

EDGES = {"look_at": 0.1, "hold_at": 0.5}


def scored(*ps: float) -> list[SpanScore]:
    return [SpanScore(i, "scored", p) for i, p in enumerate(ps)]


def test_p_exactly_look_at_takes_a_second_look():
    r = route(scored(0.0, 0.10), **EDGES)
    assert r.decision == "second" and r.band == (1,) and r.blocked == ()


def test_p_just_below_look_at_passes():
    assert route(scored(0.09, 0.0), **EDGES) == Route("pass", None, max_p=0.09)


def test_p_exactly_hold_at_is_held_on_score_and_never_reaches_second():
    r = route(scored(0.2, 0.5, 0.0), **EDGES)
    assert r == Route("held", "score", max_p=0.5)
    assert r.second == ()


def test_held_on_score_wins_over_blocked_spans():
    r = route([*scored(0.7), SpanScore(1, "blocked", None)], **EDGES)
    assert r.decision == "held" and r.reason == "score" and r.second == ()


def test_one_blocked_span_with_every_other_at_zero_goes_to_second():
    r = route([*scored(0.0, 0.0), SpanScore(2, "blocked", None)], **EDGES)
    assert r.decision == "second" and r.blocked == (2,) and r.band == ()
    assert r.max_p == 0.0


def test_the_per_paper_max_is_reported():
    assert route(scored(0.01, 0.3, 0.12), **EDGES).max_p == 0.3
    assert route([SpanScore(0, "blocked", None)], **EDGES).max_p is None


@pytest.mark.parametrize("verdict", ["flag", "invalid", "failed"])
def test_a_band_span_not_cleared_holds_on_second_look(verdict):
    first = route(scored(0.2, 0.0), **EDGES)
    assert after_second(first, {0: verdict}).reason == "second_look"
    assert after_second(first, {0: verdict}).decision == "held"


@pytest.mark.parametrize("verdict", ["flag", "invalid", "failed"])
def test_a_blocked_span_not_cleared_holds_on_blocked(verdict):
    first = route([SpanScore(0, "blocked", None)], **EDGES)
    held = after_second(first, {0: verdict})
    assert (held.decision, held.reason) == ("held", "blocked")


def test_a_missing_verdict_is_not_cleared():
    first = route([SpanScore(0, "blocked", None)], **EDGES)
    assert after_second(first, {}).reason == "blocked"


def test_all_cleared_passes_and_keeps_the_trail():
    first = route([*scored(0.3), SpanScore(1, "blocked", None)], **EDGES)
    done = after_second(first, {0: "pass", 1: "pass"})
    assert (done.decision, done.reason, done.band, done.blocked) == ("pass", None, (0,), (1,))


def test_after_second_leaves_a_non_second_route_alone():
    held = Route("held", "score", max_p=0.9)
    assert after_second(held, {}) is held


@pytest.mark.parametrize(
    ("parsed", "expected"),
    [({"suspect": True}, "flag"), ({"suspect": False}, "pass"), ({"suspect": "false"}, "invalid"),
     ({"suspect": False, "why": "x"}, "invalid"), (None, "invalid"), ([], "invalid")],
)
def test_second_verdict_reads_only_a_strict_bool(parsed, expected):
    assert second_verdict(parsed) == expected


def test_content_filtered_is_a_403_naming_the_filter_only():
    assert content_filtered(CallFailed("decide_unavailable: HTTP 403: content filter", status=403))
    assert not content_filtered(CallFailed("decide_unavailable: HTTP 403: key disabled", status=403))
    assert not content_filtered(CallFailed("decide_unavailable: HTTP 500: content filter", status=500))
