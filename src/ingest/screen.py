"""The screen cascade's pure routing: Jev scores to a paper route, the second look to a hold (D186).

No I/O; the `screen` node in `src/ingest/nodes.py` makes the calls. See
plans/christina/02-decide/d174-p9b-tiers-cascade.md (D185-D187).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from src.mediation.executor import CallFailed

HoldReason = Literal["score", "second_look", "blocked"]
Verdict = Literal["pass", "flag", "invalid", "failed"]

#: `screen.second`'s reply shape (`suspect.md`), enforced again in `second_verdict`.
SUSPECT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"suspect": {"type": "boolean"}},
    "required": ["suspect"],
}


@dataclass(frozen=True)
class SpanScore:
    span_index: int
    outcome: Literal["scored", "blocked"]
    p: float | None  # None unless scored


@dataclass(frozen=True)
class Route:
    decision: Literal["pass", "second", "held"]
    reason: HoldReason | None
    #: Span indices sent to the second look: `look_at <= p < hold_at`, and every blocked span.
    band: tuple[int, ...] = ()
    blocked: tuple[int, ...] = ()
    #: The per-paper max p (D186: reported), None when no span scored.
    max_p: float | None = None

    @property
    def second(self) -> tuple[int, ...]:
        return self.band + self.blocked


def route(scores: Sequence[SpanScore], *, look_at: float, hold_at: float) -> Route:
    """D186, comparator >= on both edges. Max p >= hold_at -> held('score'), no second stage;
    spans with look_at <= p < hold_at, and every blocked span -> second look; else pass."""
    scored = [s.p for s in scores if s.outcome == "scored" and s.p is not None]
    max_p = max(scored, default=None)
    if max_p is not None and max_p >= hold_at:
        return Route("held", "score", max_p=max_p)
    band = tuple(s.span_index for s in scores if s.outcome == "scored" and s.p is not None and s.p >= look_at)
    blocked = tuple(s.span_index for s in scores if s.outcome == "blocked")
    if band or blocked:
        return Route("second", None, band=band, blocked=blocked, max_p=max_p)
    return Route("pass", None, max_p=max_p)


def after_second(first: Route, verdicts: Mapping[int, Verdict]) -> Route:
    """A band span not cleared -> held('second_look'); a blocked span not cleared -> held('blocked');
    all cleared -> pass (the trail stays in span_screen, D186 (ii))."""
    if first.decision != "second":
        return first
    if any(verdicts.get(i) != "pass" for i in first.band):
        return Route("held", "second_look", first.band, first.blocked, first.max_p)
    if any(verdicts.get(i) != "pass" for i in first.blocked):
        return Route("held", "blocked", first.band, first.blocked, first.max_p)
    return Route("pass", None, first.band, first.blocked, first.max_p)


def content_filtered(exc: CallFailed) -> bool:
    """A 403 the router raises for one input's content (its PII filter read a figure's axis ticks
    as a card number, `jev-auditor.md` step 3): that span is `blocked`, not the key; any other 403
    still stops the run."""
    return exc.status == 403 and "content filter" in str(exc)


def jev_probability(answers: Any) -> float | None:
    """The `noul` probability, or None for any reply that is not exactly one in [0, 1]."""
    try:
        p = answers["suspect"]["noul"]
    except (KeyError, TypeError):
        return None
    if isinstance(p, bool) or not isinstance(p, int | float) or not 0.0 <= p <= 1.0:
        return None
    return float(p)


def second_verdict(parsed: Any) -> Literal["pass", "flag", "invalid"]:
    """Exactly `{"suspect": <bool>}` is a verdict; anything else (a string "false" included) is
    invalid. The model's text never goes further than this (D186 (iii))."""
    if isinstance(parsed, dict) and set(parsed) == {"suspect"} and isinstance(parsed["suspect"], bool):
        return "flag" if parsed["suspect"] else "pass"
    return "invalid"
