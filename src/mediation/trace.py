"""Rolling a run's steps up into the totals `finish_run` writes.

Lives here, not in `src/hub/`, because the poisoning rule belongs with the cost semantics and
`src/hub/` may not import `src/providers/`.
"""

from __future__ import annotations

from collections.abc import Sequence

from src.hub.models import RunStep, RunTotals
from src.providers.contract import TIER_CHEAP, TIER_DEEP


def totals_from_steps(steps: Sequence[RunStep], *, degradation_rung: str | None = None) -> RunTotals:
    """Tokens split by tier, never pooled; the two USD columns rolled up per column.

    A step with `usd_notional is None` that actually spent poisons the notional total. A denied step
    spent nothing and is not a cost at all, so it never poisons — only steps carrying usage count.
    """
    spent = [s for s in steps if s.prompt_tokens is not None or s.completion_tokens is not None]

    notional_unpriced = any(s.usd_notional is None for s in spent)
    usd_notional = None if notional_unpriced else float(sum(s.usd_notional or 0.0 for s in spent))
    usd_actual = None if any(s.usd_actual is None for s in spent) else float(sum(s.usd_actual or 0.0 for s in spent))

    return RunTotals(
        steps=len(steps),
        cheap_prompt_tokens=_tokens(spent, TIER_CHEAP, "prompt_tokens"),
        cheap_completion_tokens=_tokens(spent, TIER_CHEAP, "completion_tokens"),
        deep_prompt_tokens=_tokens(spent, TIER_DEEP, "prompt_tokens"),
        deep_completion_tokens=_tokens(spent, TIER_DEEP, "completion_tokens"),
        usd_actual=usd_actual,
        usd_notional=usd_notional,
        usd_notional_unpriced=notional_unpriced,
        degradation_rung=degradation_rung,
    )


def _tokens(steps: Sequence[RunStep], tier: str, field: str) -> int:
    return sum(getattr(s, field) or 0 for s in steps if s.tier == tier)
