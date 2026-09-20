"""Adapter behaviour that only shows up against a real provider: 429 retry and TPM accounting."""

from __future__ import annotations

import asyncio

import pytest

from src.providers.contract import Capabilities, Message, Request, TransportError
from src.providers.limits import QuotaExhausted, RateLimiter
from src.providers.openai_compat import OpenAICompatProvider
from src.providers.pricing import RateCard

CARD = RateCard.load("pricing/2026-09-15.json", warn_after_days=3650)
CAPS = Capabilities(
    structured_output="native", tool_calling="native", streaming=False,
    max_context_tokens=131_072, max_output_tokens=32_768,
    supports_system_role=True, rate_limit_signal="reset_header",
)


def provider(responses, *, max_attempts: int = 3) -> tuple[OpenAICompatProvider, list]:
    """An adapter whose HTTP layer replays `responses`: exceptions are raised, dicts returned."""
    calls: list[dict] = []
    p = OpenAICompatProvider(
        name="groq", model="openai/gpt-oss-120b", base_url="https://example.invalid/v1",
        api_key="k", caps=CAPS, limiter=RateLimiter(rpm=30, tpm=8000, rpd=1000, bills_reservation=True),
        rate_card=CARD, user_agent="christina/0.1", timeout_s=5.0, metered=False,
        max_attempts=max_attempts,
    )

    def fake_post(path: str, payload: dict) -> dict:
        calls.append(payload)
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    p._post = fake_post  # type: ignore[method-assign]
    return p, calls


def ok_body(completion: str = '{"claims": []}') -> dict:
    return {
        "choices": [{"message": {"content": completion}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
    }


def request() -> Request:
    return Request(messages=[Message("user", "hello")], max_output_tokens=512, temperature=0.0)


def test_a_429_is_retried_for_the_interval_the_provider_names(monkeypatch):
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    p, calls = provider([TransportError("429", status=429, retry_after=5.2), ok_body()])
    response = asyncio.run(p.complete(request()))

    assert response.finish_reason == "stop"
    assert len(calls) == 2
    assert 5.2 in slept


def test_retries_are_bounded_and_the_last_failure_propagates(monkeypatch):
    async def fake_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    p, calls = provider([TransportError("429", status=429, retry_after=0.1)] * 3, max_attempts=3)
    with pytest.raises(TransportError):
        asyncio.run(p.complete(request()))
    assert len(calls) == 3


def test_a_429_naming_a_daily_wait_fails_instead_of_sleeping(monkeypatch):
    """Groq TPD answers `try again in 20m56s`; sleeping that out outlives the run's wall budget."""
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    p, calls = provider([TransportError("429 TPD", status=429, retry_after=1256.7), ok_body()])
    with pytest.raises(QuotaExhausted):
        asyncio.run(p.complete(request()))
    assert len(calls) == 1
    assert slept == []


def test_a_400_is_not_retried():
    """A schema error says the same thing however long you wait."""
    p, calls = provider([TransportError("400 bad schema", status=400)])
    with pytest.raises(TransportError, match="bad schema"):
        asyncio.run(p.complete(request()))
    assert len(calls) == 1


def test_max_attempts_is_required_and_must_be_positive():
    with pytest.raises(TypeError):
        OpenAICompatProvider(
            name="groq", model="m", base_url="u", api_key="k", caps=CAPS,
            limiter=RateLimiter(rpm=1, tpm=1000, rpd=1, bills_reservation=True), rate_card=CARD,
            user_agent="ua", timeout_s=1.0, metered=False,
        )  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="max_attempts"):
        OpenAICompatProvider(
            name="groq", model="m", base_url="u", api_key="k", caps=CAPS,
            limiter=RateLimiter(rpm=1, tpm=1000, rpd=1, bills_reservation=True), rate_card=CARD,
            user_agent="ua", timeout_s=1.0, metered=False, max_attempts=0,
        )


def test_the_reservation_counts_the_output_ceiling_not_the_completion():
    """What Groq charges the window: prompt + max_tokens (P0-F39)."""
    p, _ = provider([ok_body()])
    asyncio.run(p.complete(request()))
    assert p._limiter._tokens_in_window() >= 512
