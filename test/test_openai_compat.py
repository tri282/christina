"""Adapter behaviour that only shows up against a real provider: 429 retry and TPM accounting."""

from __future__ import annotations

import asyncio
import email.message
import io
import urllib.error

import pytest

from src.providers import openai_compat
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


def test_no_system_role_folds_the_system_turn_into_the_first_user_turn():
    """§VII.3 [tier-1 wins]: a provider without a system role degrades rather than refuses to boot.
    Not reachable on Baseten (BASETEN_CAPS.supports_system_role is True) - exercised offline here."""
    caps = Capabilities(
        structured_output="native", tool_calling="native", streaming=False,
        max_context_tokens=131_072, max_output_tokens=32_768,
        supports_system_role=False, rate_limit_signal="reset_header",
    )
    p, calls = provider([ok_body()])
    p.caps = caps
    req = Request(
        messages=[Message("system", "the instruction"), Message("user", "<<<DATA:n1\nhi\nDATA:n1>>>")],
        max_output_tokens=512, temperature=0.0,
    )
    response = asyncio.run(p.complete(req))

    assert response.degraded_capabilities == ["no_system_role"]
    assert calls[0]["messages"] == [
        {"role": "user", "content": "the instruction\n\n<<<DATA:n1\nhi\nDATA:n1>>>"},
    ]


def test_tool_call_messages_serialize_in_the_openai_chat_shape():
    """D112: an assistant turn with structured `tool_calls` (content may be `None`) and a `role:
    tool` result addressed by `tool_call_id` round-trip in the exact OpenAI chat-completions body."""
    tool_calls = [{"id": "tc0", "type": "function", "function": {"name": "get_span", "arguments": '{"id": 1}'}}]
    p, calls = provider([ok_body()])
    req = Request(
        messages=[
            Message(role="user", content="do the thing"),
            Message(role="assistant", content=None, tool_calls=tool_calls),
            Message(role="tool", content="span text", tool_call_id="tc0"),
        ],
        max_output_tokens=512, temperature=0.0,
    )
    asyncio.run(p.complete(req))
    assert calls[0]["messages"] == [
        {"role": "user", "content": "do the thing"},
        {"role": "assistant", "content": None, "tool_calls": tool_calls},
        {"role": "tool", "content": "span text", "tool_call_id": "tc0"},
    ]


def test_tool_call_messages_pass_through_the_no_system_role_fold_intact():
    """The fold only ever touches `system`/`user` turns (D112): an assistant tool-call turn and a
    `tool` result are untouched either way."""
    caps = Capabilities(
        structured_output="native", tool_calling="native", streaming=False,
        max_context_tokens=131_072, max_output_tokens=32_768,
        supports_system_role=False, rate_limit_signal="reset_header",
    )
    tool_calls = [{"id": "tc0", "type": "function", "function": {"name": "get_span", "arguments": "{}"}}]
    p, calls = provider([ok_body()])
    p.caps = caps
    req = Request(
        messages=[
            Message(role="system", content="the instruction"),
            Message(role="user", content="<<<DATA:n1\nhi\nDATA:n1>>>"),
            Message(role="assistant", content=None, tool_calls=tool_calls),
            Message(role="tool", content="span text", tool_call_id="tc0"),
        ],
        max_output_tokens=512, temperature=0.0,
    )
    asyncio.run(p.complete(req))
    assert calls[0]["messages"] == [
        {"role": "user", "content": "the instruction\n\n<<<DATA:n1\nhi\nDATA:n1>>>"},
        {"role": "assistant", "content": None, "tool_calls": tool_calls},
        {"role": "tool", "content": "span text", "tool_call_id": "tc0"},
    ]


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


# --- the HTTP layer itself, which the `_post` stub above never exercises -----

def real_post_provider() -> OpenAICompatProvider:
    return OpenAICompatProvider(
        name="baseten", model="openai/gpt-oss-120b", base_url="https://example.invalid/v1",
        api_key="k", caps=CAPS, limiter=RateLimiter(rpm=30, tpm=8000, rpd=1000, bills_reservation=False),
        rate_card=CARD, user_agent="christina/0.1", timeout_s=5.0, metered=True, max_attempts=3,
    )


@pytest.mark.parametrize(
    "raised",
    [TimeoutError("The read operation timed out"), ConnectionResetError("peer reset")],
)
def test_a_socket_failure_becomes_a_transport_error_not_a_crash(monkeypatch, raised):
    """`P1-F26`: a read that times out mid-body raises a bare OSError the URLError branch never sees.

    Uncaught it is not a ProviderError, so it escapes the seam and kills the whole run instead of
    holding one section. B4 lost a sweep run to this.
    """
    def boom(request, timeout):
        raise raised

    monkeypatch.setattr(openai_compat.urllib.request, "urlopen", boom)
    with pytest.raises(TransportError, match="transport failure"):
        real_post_provider()._post("/chat/completions", {"model": "m"})


def test_an_http_error_still_takes_its_own_branch(monkeypatch):
    """The OSError catch is last: HTTPError is an OSError too, and must keep its status and body."""
    def boom(request, timeout):
        raise urllib.error.HTTPError("u", 400, "bad", email.message.Message(), io.BytesIO(b"nope"))

    monkeypatch.setattr(openai_compat.urllib.request, "urlopen", boom)
    with pytest.raises(TransportError) as exc:
        real_post_provider()._post("/chat/completions", {"model": "m"})
    assert exc.value.status == 400
    assert "nope" in str(exc.value)
