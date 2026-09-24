"""The consult degradation ladder: a pure function over a readiness snapshot (design.md §VIII.2).

Same construction as `../mitya/src/gateway/ladder.py`, different rungs. The rung is written to the
response and to `run.degradation_rung` - never inferred from the answer's shape (D24 precedent: an
unbuilt or unreachable branch stays visible rather than silently absent).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Rung = Literal["FULL", "CHEAP_SYNTH", "EXTRACTIVE", "GAP", "UNAVAILABLE"]

#: CHEAP_SYNTH and EXTRACTIVE fire on a deep-tier outage; both branches are live here even before a
#: caller drives one, so the function reads complete rather than silently missing a rung (D24's
#: "visible, not built" rule applied to a pure function rather than a check).


@dataclass(frozen=True)
class Readiness:
    hub_readable: bool
    deep_available: bool
    cheap_available: bool
    budget_remaining: bool


def rung(r: Readiness, *, judge_sufficient: bool) -> Rung:
    if not r.hub_readable:
        return "UNAVAILABLE"
    if not r.budget_remaining:
        return "GAP"
    if not judge_sufficient:
        return "GAP"
    if r.deep_available:
        return "FULL"
    if r.cheap_available:
        return "CHEAP_SYNTH"
    return "EXTRACTIVE"
