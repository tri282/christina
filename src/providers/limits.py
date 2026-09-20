"""Sliding-window rate limiter, one per (provider, model).

Vendored from `../mitya/src/limits.py:25-165` (D16), sync `acquire` dropped — every caller here is
async. `rpm`/`tpm`/`rpd` are required, never defaulted: mitya took an incident on a shared limiter
whose no-argument default meant one caller silently spent another's quota.

A paid key is not exempt (D37). On a free tier `rpd` mirrors a published quota; on a paid key there
is no 429 to stop a runaway loop, so `rpd` is a spend ceiling wearing a request count.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60.0


class LimitError(RuntimeError):
    """Call failed and should not be retried by the caller."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class QuotaExhausted(LimitError):
    """Daily request budget spent. Completed work is already on disk and is skipped on resume."""


def quota_scope(provider: str, model: str) -> tuple[str, str]:
    """The key a limiter's window belongs to.

    Per (provider, model), measured on the wire rather than read off a docs page: Groq's rate-limit
    page says limits apply at the organization level, which reads like one shared bucket, but
    `x-ratelimit-remaining-requests` decrements per model. A tuple, so a provider name can never
    collide with a model id that happens to equal it.
    """
    return (provider, model)


class RateLimiter:
    """Sliding window over requests/min, tokens/min and requests/day.

    `clock`/`sleep` are injectable so the window logic is testable without burning real time.
    """

    def __init__(
        self,
        *,
        rpm: int,
        tpm: int,
        rpd: int,
        bills_reservation: bool,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], object] | None = None,
    ) -> None:
        for name, value in (("rpm", rpm), ("tpm", tpm), ("rpd", rpd)):
            if value <= 0:
                raise ValueError(f"{name} must be positive, got {value}")
        self.rpm, self.tpm, self.rpd = rpm, tpm, rpd
        self.bills_reservation = bills_reservation
        self._clock = clock
        self._sleep = sleep
        self._window: deque[list[float]] = deque()
        self.requests_today = 0

    def _evict(self, now: float) -> None:
        while self._window and now - self._window[0][0] >= WINDOW_SECONDS:
            self._window.popleft()

    def _tokens_in_window(self) -> int:
        return int(sum(entry[1] for entry in self._window))

    def _check_capacity(self, tokens: int) -> None:
        """The two instant failures: neither is a window wait, so there is nothing to wait for."""
        if tokens > self.tpm:
            raise LimitError(
                f"single request needs ~{tokens} tokens, over the {self.tpm} tokens/min limit; "
                "it can never be scheduled"
            )
        if self.requests_today >= self.rpd:
            raise QuotaExhausted(f"daily limit of {self.rpd} requests reached")

    def _try_reserve(self, tokens: int) -> float | None:
        """One attempt to fit `tokens`. Reserves and returns None, or returns seconds to wait.

        The one place the window and the daily counter are mutated, so every caller shares state by
        construction rather than by convention.
        """
        now = self._clock()
        self._evict(now)
        if len(self._window) < self.rpm and self._tokens_in_window() + tokens <= self.tpm:
            self._window.append([now, float(tokens)])
            self.requests_today += 1
            return None
        return WINDOW_SECONDS - (now - self._window[0][0]) + 0.05

    async def acquire(self, tokens: int) -> None:
        """Wait until a request of `tokens` fits inside every limit."""
        self._check_capacity(tokens)
        while True:
            wait = self._try_reserve(tokens)
            if wait is None:
                return
            logger.debug(
                "rate limit: %d/%d req, %d/%d tok in window; waiting %.1fs",
                len(self._window),
                self.rpm,
                self._tokens_in_window(),
                self.tpm,
                wait,
            )
            delay = max(wait, 0.05)
            if self._sleep is None:
                await asyncio.sleep(delay)
            else:
                self._sleep(delay)

    def true_up(self, actual_tokens: int) -> None:
        """Settle the last reservation against what the call really used.

        Where the provider bills the window on `prompt + max_tokens` this may only raise: lowering it
        drifts optimistic against the provider's window and the drift accumulates until every call
        429s (Groq, `D43`, `P0-F39`). Where the provider bills actual usage, holding the ceiling
        throttles for nothing and costs concurrency (Baseten, `P1-F8`). Which one it is comes from the
        binding, because `D43` says to revisit it per binding rather than globally.
        """
        if not self._window:
            return
        reserved = self._window[-1][1]
        self._window[-1][1] = (
            max(reserved, float(actual_tokens)) if self.bills_reservation else float(actual_tokens)
        )

    def remaining_today(self) -> int:
        return max(0, self.rpd - self.requests_today)
