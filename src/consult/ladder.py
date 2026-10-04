"""The consult degradation ladder: a pure function over a readiness snapshot (docs/05-failure-and-recovery.md §II).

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
    #: At least one span id was issued to a worker this run (D113): the input that tells a budget
    #: trip or a total tier outage apart from a hub with nothing to say. Unused by the early
    #: `hub_readable` check `run_consult` makes before any worker runs.
    evidence: bool = False


def rung(r: Readiness, *, judge_sufficient: bool) -> Rung:
    """D113's winner: a tripped budget or a dead deep-and-cheap tier reports what was gathered
    (`EXTRACTIVE`) rather than pooling into `GAP`, whenever a worker actually issued a span."""
    if not r.hub_readable:
        return "UNAVAILABLE"
    if not r.budget_remaining:
        return "EXTRACTIVE" if r.evidence else "GAP"
    if not judge_sufficient:
        return "GAP"
    if r.deep_available:
        return "FULL"
    if r.cheap_available:
        return "CHEAP_SYNTH"
    return "EXTRACTIVE" if r.evidence else "GAP"
