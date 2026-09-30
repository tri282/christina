"""The trajectory budget: one run's ceilings, leased before a call and settled after.

Every ceiling is required, never defaulted (D12). `max_usd` is enforced on `usd_notional`, because on
a free-tier key `usd_actual` is a real zero no ceiling can bite on; an unpriced estimate under a
non-None ceiling is a deny, not a pass. Reserve input plus the output ceiling, never input alone —
mitya measured a 24% overshoot from reserving prompt-only. Never reconciled after the call: mediation
holds the ceiling, the seam only reports the actual.

`rpd` on the rate limiter is the other half and does not overlap: this bounds one run, that bounds a
retry storm across many (D37). `SpendCeiling` bounds every run in one process on `usd_notional` (D176).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)


class BudgetExceeded(RuntimeError):
    """A ceiling would be crossed. The caller degrades; it never crashes the run."""

    def __init__(self, message: str, ceiling: str) -> None:
        super().__init__(message)
        self.ceiling = ceiling


@dataclass(frozen=True)
class TrajectoryBudget:
    """Ceilings for one run. No defaults: every caller states its own."""

    max_steps: int
    max_wall_s: float
    max_tokens: int
    max_usd: float | None


class SpendCeiling:
    """One process's `usd_notional` ceiling, shared by every ledger in it (D176). Charged under the
    charging ledger's lock; nothing resets it but a restart."""

    def __init__(self, max_usd: float) -> None:
        if max_usd < 0:
            raise ValueError(f"process max_usd must not be negative, got {max_usd}")
        self.max_usd = max_usd
        self.usd_notional = 0.0

    def charge(self, usd_notional: float | None) -> None:
        if usd_notional is None:
            raise BudgetExceeded("unpriced call under the process ceiling", "unpriced")
        if self.usd_notional + usd_notional > self.max_usd:
            raise BudgetExceeded(f"would exceed process max_usd={self.max_usd}", "process_usd")
        self.usd_notional += usd_notional

    def adjust(self, delta_usd: float | None) -> None:
        # An unpriced actual keeps the priced reservation charged: the upper bound is what is known.
        if delta_usd is not None:
            self.usd_notional += delta_usd


@dataclass
class Lease:
    tokens: int
    usd_notional: float | None


class BudgetLedger:
    """Holds one run's spend. One lock across the whole check-and-reserve, so two workers cannot
    both pass a check that only one of them fits inside."""

    def __init__(self, budget: TrajectoryBudget, *, process: SpendCeiling, clock: object = time.monotonic) -> None:
        self._budget = budget
        self._process = process
        self._clock = clock if callable(clock) else time.monotonic
        self._started = self._clock()
        self._lock = asyncio.Lock()
        self.steps = 0
        self.tokens = 0
        self.usd_notional: float | None = 0.0
        self.tripped: str | None = None

    async def reserve(self, *, tokens: int, usd_notional: float | None) -> Lease:
        """Check every ceiling and reserve, atomically. Raises `BudgetExceeded` rather than spending.

        `usd_notional=None` under a non-None `max_usd` is `budget:unpriced`: an unpriced call cannot
        be shown to fit under a dollar ceiling, and passing it would make the ceiling advisory.
        """
        async with self._lock:
            if self.tripped:
                raise BudgetExceeded(f"budget already tripped on {self.tripped}", self.tripped)

            if self.steps + 1 > self._budget.max_steps:
                raise self._trip("steps", f"would exceed max_steps={self._budget.max_steps}")

            elapsed = self._clock() - self._started
            if elapsed > self._budget.max_wall_s:
                raise self._trip("wall_s", f"elapsed {elapsed:.1f}s over max_wall_s={self._budget.max_wall_s}")

            if self.tokens + tokens > self._budget.max_tokens:
                raise self._trip("tokens", f"would exceed max_tokens={self._budget.max_tokens}")

            if self._budget.max_usd is not None:
                if usd_notional is None:
                    raise self._trip("unpriced", "unpriced call under a max_usd ceiling")
                projected = (self.usd_notional or 0.0) + usd_notional
                if projected > self._budget.max_usd:
                    raise self._trip("usd", f"would exceed max_usd={self._budget.max_usd}")

            try:
                self._process.charge(usd_notional)
            except BudgetExceeded as exc:
                raise self._trip(exc.ceiling, str(exc)) from None

            self.steps += 1
            self.tokens += tokens
            if usd_notional is None:
                self.usd_notional = None
            elif self.usd_notional is not None:
                self.usd_notional += usd_notional
            return Lease(tokens=tokens, usd_notional=usd_notional)

    def settle(self, lease: Lease, *, actual_tokens: int, actual_usd_notional: float | None) -> None:
        """Replace the reservation with what the call actually used.

        A cancelled call settles at its reservation instead (D13) — see `settle_at_reservation`.
        """
        self.tokens += actual_tokens - lease.tokens
        self._process.adjust(
            None if actual_usd_notional is None else actual_usd_notional - (lease.usd_notional or 0.0)
        )
        if actual_usd_notional is None:
            self.usd_notional = None
        elif self.usd_notional is not None:
            self.usd_notional += actual_usd_notional - (lease.usd_notional or 0.0)

    def settle_at_reservation(self, lease: Lease) -> None:
        """A cancelled in-flight call keeps its reservation: cancelling records the upper bound, it
        never forgets a cost (D13)."""
        logger.info("cancelled call settles at its reservation of %d tokens", lease.tokens)

    def _trip(self, ceiling: str, message: str) -> BudgetExceeded:
        self.tripped = ceiling
        logger.warning("budget trip on %s: %s", ceiling, message)
        return BudgetExceeded(message, ceiling)
