"""The provider seam: what a node may assume about a model, and what a call reports back.

Structural typing, so a fake adapter and a real one satisfy the same Protocol with no shared base.
`usd_actual` and `usd_notional` never render the same, and an unpriced stage poisons the notional
total (rules carried from ../mitya/src/pricing.py:111-134, not the file — D16).
See docs/02-provider-seam.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

StructuredOutput = Literal["native", "emulated", "none"]
ToolCalling = Literal["native", "none"]
RateLimitSignal = Literal["retry_after", "reset_header", "none"]
#: The wire role an instruction turn is sent in, per tier binding (P4pre-F5). `user` folds it into the
#: first user turn and stamps `no_system_role`.
AuthorityRole = Literal["system", "developer", "user"]

TIER_CHEAP = "cheap"
TIER_DEEP = "deep"


class ProviderError(RuntimeError):
    """A call failed in a way the caller should not blindly retry."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class TransportError(ProviderError):
    """A transport-level failure. `retry_after` is the provider's own number when it sent one."""

    def __init__(self, message: str, status: int | None = None, retry_after: float | None = None) -> None:
        super().__init__(message, status)
        self.retry_after = retry_after


@dataclass(frozen=True)
class Capabilities:
    structured_output: StructuredOutput
    tool_calling: ToolCalling
    streaming: bool
    max_context_tokens: int
    max_output_tokens: int
    rate_limit_signal: RateLimitSignal


@dataclass(frozen=True)
class Needs:
    """A node's capability requirement, checked against the bound adapter at build time."""

    structured_output: StructuredOutput | None = None
    tool_calling: ToolCalling | None = None
    #: The node's instruction must reach the model as its own authority turn, not folded.
    authority_turn: bool | None = None
    min_context_tokens: int | None = None

    def unmet(self, caps: Capabilities) -> list[str]:
        """Requirements the adapter cannot satisfy even by degrading. Emulation is not a failure."""
        gaps: list[str] = []
        if self.structured_output == "native" and caps.structured_output == "none":
            gaps.append("structured_output")
        if self.tool_calling == "native" and caps.tool_calling == "none":
            gaps.append("tool_calling")
        if self.min_context_tokens is not None and caps.max_context_tokens < self.min_context_tokens:
            gaps.append(f"max_context_tokens<{self.min_context_tokens}")
        return gaps

    def degradations(self, caps: Capabilities, authority_role: AuthorityRole) -> list[str]:
        """Requirements met only in a weaker form. Stamped on the step, never hidden."""
        weak: list[str] = []
        if self.structured_output == "native" and caps.structured_output == "emulated":
            weak.append("emulated_structured_output")
        if self.authority_turn and authority_role == "user":
            weak.append("no_system_role")
        return weak


@dataclass(frozen=True)
class Cost:
    """Two columns, never conflated. `None` is unpriced; `0.0` is a real zero."""

    usd_actual: float | None
    usd_notional: float | None
    metered: bool
    rate_card: str | None

    @property
    def priced(self) -> bool:
        return self.usd_notional is not None


#: A priced, unmetered zero: the call really cost nothing and we know what it would have cost.
FREE = Cost(usd_actual=0.0, usd_notional=0.0, metered=False, rate_card=None)
#: We could not work out what this cost. Never renders as zero.
UNPRICED = Cost(usd_actual=None, usd_notional=None, metered=False, rate_card=None)


def total_cost(costs: list[Cost]) -> Cost:
    """Roll stage costs up per column.

    Any unpriced stage poisons the notional total; an unmetered stage still lets the actual total be
    a real zero. The two never collapse into one number.
    """
    if not costs:
        return FREE

    notional: float | None
    if any(not c.priced for c in costs):
        notional = None
    else:
        notional = sum(c.usd_notional or 0.0 for c in costs)

    actual: float | None
    if any(c.usd_actual is None for c in costs):
        actual = None
    else:
        actual = sum(c.usd_actual or 0.0 for c in costs)

    cards = {c.rate_card for c in costs if c.rate_card is not None}
    return Cost(
        usd_actual=actual,
        usd_notional=notional,
        metered=all(c.metered for c in costs),
        rate_card=cards.pop() if len(cards) == 1 else None,
    )


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    model: str
    cost: Cost
    cache_hit: bool = False
    estimated: bool = False

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class Embeddings:
    """One `/embeddings` batch. `upstream` is the host that served it, as the router reports it."""

    vectors: list[list[float]]
    usage: Usage
    upstream: str | None


@dataclass(frozen=True)
class Decisions:
    """One decision-model call (D173): typed answers keyed as asked, e.g. `{"suspect": {"type":
    "noul", "noul": 0.03}}`. Never free text."""

    answers: dict[str, Any]
    usage: Usage
    upstream: str | None


@dataclass(frozen=True)
class Message:
    """`tool_calls`/`tool_call_id` are OpenAI chat-completions shape (verified against
    `openai_compat.py`'s own response parsing, `choice["message"]["tool_calls"]`): an `assistant`
    turn may carry structured `tool_calls` with empty/`None` content (the API allows both), and a
    `tool` turn reports one call's result, addressed by `tool_call_id` (D112 worker protocol fix).
    `content` stays a plain string; a `tool` message's content is the JSON-serialized result.
    """

    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None


@dataclass(frozen=True)
class Request:
    messages: list[Message]
    max_output_tokens: int
    temperature: float
    output_schema: dict[str, Any] | None = None
    tools: list[dict[str, Any]] | None = None
    #: D75: None (the default) sends nothing, byte-identical to the pre-D75 request. Set only by a
    #: caller with `Settings.reasoning_effort` non-empty.
    reasoning_effort: str | None = None


@dataclass(frozen=True)
class Response:
    text: str
    usage: Usage
    finish_reason: str
    parsed: dict[str, Any] | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    degraded_capabilities: list[str] = field(default_factory=list)
    #: The host a router actually served the call from (D161), `None` off a router or when the
    #: routed provider omitted it. Set the same way `Embeddings.upstream` already is.
    upstream: str | None = None


@runtime_checkable
class ModelProvider(Protocol):
    """No `stream()` until something consumes a stream (D14)."""

    name: str
    model: str
    caps: Capabilities
    authority_role: AuthorityRole

    async def complete(self, req: Request) -> Response: ...

    def estimate_notional(self, req: Request) -> float | None:
        """Notional USD for a call that has not happened yet, or None when unpriced.

        The budget lease needs this BEFORE the call, and only the adapter holds the rate card. None
        means no rate-card row, which under a `max_usd` ceiling is a deny, never a pass (D12).
        """
        ...

    async def embed(self, texts: list[str], *, routing: dict[str, Any] | None = None) -> Embeddings: ...

    def estimate_notional_embed(self, texts: list[str]) -> float | None:
        """Notional USD for an embed batch that has not happened yet, or None when unpriced. The
        same pre-call pricing `estimate_notional` gives `model.complete*` (D156)."""
        ...

    async def decide(self, state: str, questions: dict[str, Any]) -> Decisions: ...

    def estimate_notional_decide(self, state: str) -> float | None:
        """Notional USD for a decision call before it happens, input-priced (D173)."""
        ...
