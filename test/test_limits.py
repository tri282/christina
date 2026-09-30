"""Rate limiter: limits are required, the window holds, and a paid key is not exempt (D37)."""

from __future__ import annotations

import asyncio
from datetime import date

import pytest

from src.providers.limits import (
    WINDOW_SECONDS,
    LimitError,
    QuotaExhausted,
    RateLimiter,
    quota_scope,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeDay:
    def __init__(self) -> None:
        self.today = date(2026, 9, 30)

    def __call__(self) -> date:
        return self.today


def limiter(**overrides: int | bool) -> tuple[RateLimiter, FakeClock]:
    clock = FakeClock()
    kwargs = {"rpm": 3, "tpm": 1000, "rpd": 10, "bills_reservation": True} | overrides
    return RateLimiter(clock=clock, sleep=clock.advance, **kwargs), clock


def dated_limiter(**overrides: int | bool) -> tuple[RateLimiter, FakeClock, FakeDay]:
    clock, day = FakeClock(), FakeDay()
    kwargs = {"rpm": 3, "tpm": 1000, "rpd": 10, "bills_reservation": True} | overrides
    return RateLimiter(clock=clock, day_clock=day, sleep=clock.advance, **kwargs), clock, day


@pytest.mark.parametrize("missing", ["rpm", "tpm", "rpd", "bills_reservation"])
def test_every_limit_is_required(missing):
    kwargs = {"rpm": 1, "tpm": 1, "rpd": 1, "bills_reservation": True}
    del kwargs[missing]
    with pytest.raises(TypeError):
        RateLimiter(**kwargs)


@pytest.mark.parametrize("field", ["rpm", "tpm", "rpd"])
def test_a_zero_limit_is_refused_rather_than_treated_as_unlimited(field):
    with pytest.raises(ValueError, match=field):
        RateLimiter(**({"rpm": 1, "tpm": 1, "rpd": 1, "bills_reservation": True} | {field: 0}))


def test_requests_inside_the_window_do_not_wait():
    rl, clock = limiter()
    asyncio.run(rl.acquire(10))
    asyncio.run(rl.acquire(10))
    assert clock.now == 0.0


def test_the_rpm_ceiling_waits_for_the_window_to_roll():
    rl, clock = limiter(rpm=2)
    asyncio.run(rl.acquire(10))
    asyncio.run(rl.acquire(10))
    asyncio.run(rl.acquire(10))
    assert clock.now >= WINDOW_SECONDS


def test_a_request_larger_than_tpm_can_never_be_scheduled():
    rl, _ = limiter(tpm=100)
    with pytest.raises(LimitError, match="never be scheduled"):
        asyncio.run(rl.acquire(101))


def test_the_daily_ceiling_raises_rather_than_waiting():
    rl, _ = limiter(rpd=2)
    asyncio.run(rl.acquire(1))
    asyncio.run(rl.acquire(1))
    with pytest.raises(QuotaExhausted):
        asyncio.run(rl.acquire(1))
    assert rl.remaining_today() == 0


def test_true_up_replaces_the_estimate():
    rl, _ = limiter(tpm=100)
    entry = asyncio.run(rl.acquire(10))
    rl.true_up(entry, 90)
    with pytest.raises(LimitError):
        asyncio.run(rl.acquire(101))
    assert rl._tokens_in_window() == 90


def test_quota_scope_is_per_provider_and_model():
    assert quota_scope("groq", "openai/gpt-oss-20b") != quota_scope("groq", "openai/gpt-oss-120b")
    assert quota_scope("groq", "x") != quota_scope("x", "groq")


def test_true_up_lowers_to_actual_where_the_provider_bills_usage():
    """Baseten bills the window on tokens used (P1-F8), so holding the ceiling costs concurrency."""
    rl, _ = limiter(tpm=10_000, bills_reservation=False)
    entry = asyncio.run(rl.acquire(5_000))
    rl.true_up(entry, 1_200)
    assert rl._tokens_in_window() == 1_200


def test_true_up_never_lowers_a_reservation():
    """Groq bills the TPM window by `prompt + max_tokens`, not by tokens used (P0-F39).

    Lowering the reservation to actual usage makes the local window drift optimistic against the
    provider's, and the drift accumulates until every call 429s.
    """
    rl, _ = limiter(tpm=10_000)
    entry = asyncio.run(rl.acquire(5_000))
    rl.true_up(entry, 1_200)
    assert rl._tokens_in_window() == 5_000


def test_true_up_still_raises_when_the_call_used_more():
    rl, _ = limiter(tpm=10_000)
    entry = asyncio.run(rl.acquire(5_000))
    rl.true_up(entry, 6_400)
    assert rl._tokens_in_window() == 6_400


def test_the_daily_count_rolls_over_at_utc_midnight():
    rl, _, day = dated_limiter()
    asyncio.run(rl.acquire(1))
    asyncio.run(rl.acquire(1))
    day.today = date(2026, 10, 1)
    asyncio.run(rl.acquire(1))
    assert rl.requests_today == 1


def test_no_reset_inside_one_day():
    rl, clock, _ = dated_limiter()
    asyncio.run(rl.acquire(1))
    clock.advance(20 * 3600)
    asyncio.run(rl.acquire(1))
    assert rl.requests_today == 2


def test_quota_exhausted_on_one_day_clears_on_the_next():
    rl, _, day = dated_limiter(rpd=1)
    asyncio.run(rl.acquire(1))
    with pytest.raises(QuotaExhausted):
        asyncio.run(rl.acquire(1))
    day.today = date(2026, 10, 1)
    asyncio.run(rl.acquire(1))
    assert rl.remaining_today() == 0


def test_interleaved_reservations_each_settle_their_own_entry():
    rl, _ = limiter(tpm=10_000, bills_reservation=False)
    first = asyncio.run(rl.acquire(4_000))
    second = asyncio.run(rl.acquire(3_000))
    rl.true_up(first, 500)
    rl.true_up(second, 700)
    assert rl._tokens_in_window() == 1_200


def test_settling_an_evicted_entry_changes_nothing():
    rl, clock = limiter(tpm=10_000, bills_reservation=False)
    old = asyncio.run(rl.acquire(4_000))
    clock.advance(WINDOW_SECONDS)
    new = asyncio.run(rl.acquire(1_000))
    rl.true_up(old, 9_000)
    assert rl._tokens_in_window() == 1_000
    rl.true_up(new, 800)
    assert rl._tokens_in_window() == 800
