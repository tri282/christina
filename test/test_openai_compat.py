"""Adapter behaviour that only shows up against a real provider: 429 retry and TPM accounting."""

from __future__ import annotations

import asyncio
import email.message
import io
import json
import urllib.error

import pytest

from src.providers import openai_compat
from src.providers.contract import (
    AuthorityRole,
    Capabilities,
    Message,
    Request,
    TransportError,
)
from src.providers.limits import QuotaExhausted, RateLimiter
from src.providers.openai_compat import OpenAICompatProvider
from src.providers.pricing import RateCard

CARD = RateCard.load("pricing/2026-09-15.json", warn_after_days=3650)
CAPS = Capabilities(
    structured_output="native", tool_calling="native", streaming=False,
    max_context_tokens=131_072, max_output_tokens=32_768, rate_limit_signal="reset_header",
)


def provider(
    responses, *, max_attempts: int = 3, authority_role: AuthorityRole = "system",
) -> tuple[OpenAICompatProvider, list]:
    """An adapter whose HTTP layer replays `responses`: exceptions are raised, dicts returned."""
    calls: list[dict] = []
    p = OpenAICompatProvider(
        name="groq", model="openai/gpt-oss-120b", base_url="https://example.invalid/v1",
        api_key="k", caps=CAPS, authority_role=authority_role,
        limiter=RateLimiter(rpm=30, tpm=8000, rpd=1000, bills_reservation=True),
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


DATA = "<<<DATA:n1\nhi\nDATA:n1>>>"
TOOL_CALLS = [{"id": "tc0", "type": "function", "function": {"name": "get_span", "arguments": "{}"}}]
TOOL_TURNS = [
    {"role": "assistant", "content": None, "tool_calls": TOOL_CALLS},
    {"role": "tool", "content": "span text", "tool_call_id": "tc0"},
]


def boundary_request() -> Request:
    return Request(
        messages=[
            Message(role="system", content="the instruction"),
            Message(role="user", content=DATA),
            Message(role="assistant", content=None, tool_calls=TOOL_CALLS),
            Message(role="tool", content="span text", tool_call_id="tc0"),
        ],
        max_output_tokens=512, temperature=0.0,
    )


@pytest.mark.parametrize(
    ("role", "head", "degraded"),
    [
        ("system", [{"role": "system", "content": "the instruction"}, {"role": "user", "content": DATA}], []),
        # P4pre-F5: a wire-level rename only; `Message.role` never carries `developer`.
        ("developer", [{"role": "developer", "content": "the instruction"}, {"role": "user", "content": DATA}], []),
        # §VII.3: a binding folded to `user` degrades rather than refuses to boot, and says so.
        ("user", [{"role": "user", "content": f"the instruction\n\n{DATA}"}], ["no_system_role"]),
    ],
)
def test_the_authority_turn_goes_on_the_wire_in_the_bound_role(role, head, degraded):
    """Tool turns pass through unchanged under every role (D112)."""
    p, calls = provider([ok_body()], authority_role=role)
    response = asyncio.run(p.complete(boundary_request()))

    assert response.degraded_capabilities == degraded
    assert calls[0]["messages"] == head + TOOL_TURNS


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
            name="groq", model="m", base_url="u", api_key="k", caps=CAPS, authority_role="system",
            limiter=RateLimiter(rpm=1, tpm=1000, rpd=1, bills_reservation=True), rate_card=CARD,
            user_agent="ua", timeout_s=1.0, metered=False,
        )  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="max_attempts"):
        OpenAICompatProvider(
            name="groq", model="m", base_url="u", api_key="k", caps=CAPS, authority_role="system",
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
        api_key="k", caps=CAPS, authority_role="system",
        limiter=RateLimiter(rpm=30, tpm=8000, rpd=1000, bills_reservation=False),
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


def test_embed_posts_to_embeddings_and_restores_input_order():
    p, calls = provider([{
        "data": [{"index": 1, "embedding": [0.0, 1.0]}, {"index": 0, "embedding": [1.0, 0.0]}],
        "usage": {"prompt_tokens": 6}, "provider": "Nvidia",
    }])
    e = asyncio.run(p.embed(["a", "b"]))
    assert calls == [{"model": "openai/gpt-oss-120b", "input": ["a", "b"]}]
    assert e.vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert (e.usage.prompt_tokens, e.upstream) == (6, "Nvidia")


def test_embed_refuses_a_short_batch():
    p, _ = provider([{"data": [{"index": 0, "embedding": [1.0]}], "usage": {"prompt_tokens": 1}}])
    with pytest.raises(TransportError, match="1 embeddings for 2 inputs"):
        asyncio.run(p.embed(["a", "b"]))


def test_embed_sends_routing_only_when_given():
    p, calls = provider([{"data": [{"index": 0, "embedding": [1.0]}], "usage": {"prompt_tokens": 1}}] * 2)
    asyncio.run(p.embed(["a"]))
    asyncio.run(p.embed(["a"], routing={"order": ["deepinfra"], "allow_fallbacks": False, "zdr": True}))
    assert "provider" not in calls[0]
    assert calls[1]["provider"] == {"order": ["deepinfra"], "allow_fallbacks": False, "zdr": True}


def _routed(routing, body) -> tuple[OpenAICompatProvider, list]:
    calls: list[dict] = []
    p = OpenAICompatProvider(
        name="openrouter", model="openai/gpt-oss-120b", base_url="https://example.invalid/v1",
        api_key="k", caps=CAPS, authority_role="system",
        limiter=RateLimiter(rpm=30, tpm=8000, rpd=1000, bills_reservation=True),
        rate_card=CARD, user_agent="christina/0.1", timeout_s=5.0, metered=False, max_attempts=1,
        routing=routing,
    )

    def fake_post(path: str, payload: dict) -> dict:
        calls.append(json.dumps(payload).encode("utf-8"))
        return body

    p._post = fake_post  # type: ignore[method-assign]
    return p, calls


def test_complete_at_empty_routing_sends_the_byte_identical_request():
    """V2 / D161 i: `routing=''`/None sends no `provider` field, byte-identical to an unrouted
    binding's request (8b step 1's exit gate)."""
    bytes_by_routing = {}
    for routing in (None, {}):
        p, calls = _routed(routing, ok_body())
        asyncio.run(p.complete(request()))
        bytes_by_routing[repr(routing)] = calls[0]
    unrouted, _ = provider([ok_body()])
    sent: list[bytes] = []
    unrouted._post = lambda path, payload: sent.append(json.dumps(payload).encode("utf-8")) or ok_body()  # type: ignore[method-assign]
    asyncio.run(unrouted.complete(request()))
    assert bytes_by_routing["None"] == bytes_by_routing["{}"] == sent[0]
    assert b'"provider"' not in sent[0]


def test_complete_sends_routing_when_set_and_reads_the_upstream():
    routing = {"order": ["anthropic"], "allow_fallbacks": False}
    p, calls = _routed(routing, ok_body() | {"provider": "Anthropic"})
    response = asyncio.run(p.complete(request()))
    assert json.loads(calls[0])["provider"] == routing
    assert response.upstream == "Anthropic"


def test_complete_with_no_router_upstream_reports_none():
    p, _ = _routed(None, ok_body())
    assert asyncio.run(p.complete(request())).upstream is None


def test_decide_posts_state_and_questions_and_prices_input_only():
    """D173: the decision endpoint's shape (P8 Jev step 1): `state` + `questions`, routing sent as
    `provider`, usage read from `input_tokens`/`output_tokens`."""
    p, calls = provider([{
        "answers": {"suspect": {"type": "noul", "noul": 0.03}},
        "usage": {"input_tokens": 300, "output_tokens": 21, "cost": 0.0000126}, "provider": "TypeSafe",
    }])
    p._routing = {"zdr": True}
    questions = {"suspect": {"type": "noul", "instructions": "q?"}}
    out = asyncio.run(p.decide("some text", questions))
    assert calls == [{"model": "openai/gpt-oss-120b", "state": "some text", "questions": questions,
                      "provider": {"zdr": True}}]
    assert out.answers == {"suspect": {"type": "noul", "noul": 0.03}}
    assert (out.usage.prompt_tokens, out.usage.completion_tokens, out.upstream) == (300, 21, "TypeSafe")


def test_decide_refuses_answers_that_do_not_match_the_questions():
    p, _ = provider([{"answers": {"other": {"type": "noul", "noul": 0.5}}, "usage": {}}])
    with pytest.raises(TransportError, match="answers"):
        asyncio.run(p.decide("t", {"suspect": {"type": "noul", "instructions": "q?"}}))


#: D200: the only keys a chat request may carry; no provider-side tool field (`plugins`,
#: `web_search_options`, `tool_choice`) can be produced by this adapter.
PAYLOAD_KEYS = {
    "model", "messages", "max_tokens", "temperature", "response_format", "tools", "provider",
    "reasoning_effort",
}


def test_a_request_without_tools_sends_only_known_keys_and_no_tools():
    p, calls = provider([ok_body()])
    p._routing = {"order": ["deepinfra"], "allow_fallbacks": False, "zdr": True}
    req = Request(
        messages=[Message("user", "hello")], max_output_tokens=512, temperature=0.0,
        output_schema={"type": "object"}, reasoning_effort="medium",
    )
    asyncio.run(p.complete(req))
    assert set(calls[0]) <= PAYLOAD_KEYS
    assert "tools" not in calls[0]
