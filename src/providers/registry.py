"""Tier to adapter resolution, and the build-time capability check.

A node names a tier, never a model. Every node's `Needs` is checked against the bound adapter at
graph build time: a capability mismatch found on the fourth section of the twelfth paper has already
spent money (docs/02-provider-seam.md §III).

Every binding carries its own `rpm`/`tpm`/`rpd`, required, on a free key and a paid one alike (D37).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from src.providers.contract import AuthorityRole, Capabilities, ModelProvider, Needs
from src.providers.limits import RateLimiter, quota_scope
from src.providers.openai_compat import OpenAICompatProvider
from src.providers.pricing import RateCard

logger = logging.getLogger(__name__)

#: Measured at P-1 (P-1-F16..F24, C2). Both Groq tiers are native json_schema.
GROQ_CAPS = Capabilities(
    structured_output="native",
    tool_calling="native",
    streaming=False,
    max_context_tokens=131_072,
    max_output_tokens=32_768,
    rate_limit_signal="reset_header",
)


#: Baseten Model API. `rate_limit_signal` is `reset_header`: x-ratelimit-limit/remaining-{requests,
#: tokens} are documented, `retry-after` is not, so the adapter's fixed 429 wait is the normal path
#: here rather than the exception. Every field marked PENDING is verified by
#: `plans/christina/04-plan/phase-1/probe_baseten.py` before anything is bound on it.
BASETEN_CAPS = Capabilities(
    structured_output="native",  # PENDING: strict json_schema conformance unread in their docs
    tool_calling="native",  # PENDING
    streaming=True,
    max_context_tokens=128_072,  # console table, read 2026-09-20
    max_output_tokens=32_768,  # PENDING
    rate_limit_signal="reset_header",
)

#: Per-model (rpm, tpm) from the Baseten console table, read 2026-09-20. A model absent here cannot
#: be bound: the limits are stated per binding, never defaulted (D37), and guessing them is how one
#: caller spends another's quota.
BASETEN_LIMITS: dict[str, tuple[int, int]] = {
    "openai/gpt-oss-120b": (15, 100_000),
    "deepseek-ai/DeepSeek-V4-Flash-0731": (120, 500_000),
}


#: OpenRouter caps for the embed binding (D155/D161): `complete()` is never called on it, so the
#: chat-shaped fields are placeholders.
OPENROUTER_EMBED_CAPS = Capabilities(
    structured_output="none",
    tool_calling="none",
    streaming=False,
    max_context_tokens=8_192,
    max_output_tokens=0,
    rate_limit_signal="reset_header",
)

#: Sonnet on the pinned Vertex route: structured output and tool calls measured native by the 8d
#: probe, context and output limits from the catalogue (P8-F5).
OPENROUTER_SONNET_CAPS = Capabilities(
    structured_output="native",
    tool_calling="native",
    streaming=False,
    max_context_tokens=1_000_000,
    max_output_tokens=128_000,
    rate_limit_signal="reset_header",
)

#: A decision model (D173): `decide()` only, no chat surface; context from the catalogue (P8 Jev
#: step 1).
OPENROUTER_DECIDE_CAPS = Capabilities(
    structured_output="none",
    tool_calling="none",
    streaming=False,
    max_context_tokens=32_000,
    max_output_tokens=0,
    rate_limit_signal="reset_header",
)

OPENROUTER_CAPS: dict[str, Capabilities] = {
    "qwen/qwen3-embedding-8b": OPENROUTER_EMBED_CAPS,
    "anthropic/claude-sonnet-5": OPENROUTER_SONNET_CAPS,
    "typesafe/jev-1.13": OPENROUTER_DECIDE_CAPS,
}

#: Per-model (rpm, tpm), OpenRouter's own published/accepted ceilings (D161, D37) - a model absent
#: here cannot be bound. `rpd` is stated per process in env (D176).
OPENROUTER_LIMITS: dict[str, tuple[int, int]] = {
    "qwen/qwen3-embedding-8b": (60, 200_000),  # A5 Q11, operator-accepted 2026-09-28
    "anthropic/claude-sonnet-5": (30, 400_000),  # A5 Q11; id read from the catalogue (P8-F5)
    "typesafe/jev-1.13": (60, 200_000),  # D173 [reasoned]: no published per-model limit
}


class CapabilityMismatch(RuntimeError):
    """A node needs something the bound adapter cannot do. Raised at build time, never mid-run."""


def baseten_limits(model: str) -> tuple[int, int]:
    """(rpm, tpm) for a Baseten model, or a refusal naming what has to be read first."""
    try:
        return BASETEN_LIMITS[model]
    except KeyError:
        raise CapabilityMismatch(
            f"no published rpm/tpm for baseten model {model!r}; read the console table and add a row "
            "to BASETEN_LIMITS before binding it"
        ) from None


def openrouter_limits(model: str) -> tuple[int, int]:
    """(rpm, tpm) for an OpenRouter model, or a refusal naming what has to be read first."""
    try:
        return OPENROUTER_LIMITS[model]
    except KeyError:
        raise CapabilityMismatch(
            f"no published rpm/tpm for openrouter model {model!r}; read the OpenRouter catalogue "
            "and add a row to OPENROUTER_LIMITS before binding it"
        ) from None


@dataclass(frozen=True)
class Binding:
    """One tier's provider, model and the three limits that bound it."""

    provider: str
    model: str
    base_url: str
    caps: Capabilities
    #: Per binding, not per provider: the same endpoint follows a `system` turn differently per model
    #: (P4pre-F3..F5). No default: a model swap must restate it.
    authority_role: AuthorityRole
    rpm: int
    tpm: int
    rpd: int
    metered: bool
    #: Does the provider's token window charge `prompt + max_tokens` (Groq, D43) or the tokens the
    #: call really used (Baseten, P1-F8)? No default: it changes how much concurrency is reachable.
    bills_reservation: bool
    #: The router's upstream-preference object (D161), `None` off a router. Only an `openrouter`
    #: binding sets this; every other provider passes `None`, byte-identical to before D161.
    routing: dict[str, Any] | None = None


#: One limiter per quota scope per process (D174): every build of a scope shares its window.
_LIMITERS: dict[tuple[str, str], RateLimiter] = {}


def _limiter_for(scope: tuple[str, str], *, rpm: int, tpm: int, rpd: int, bills_reservation: bool) -> RateLimiter:
    """The process limiter for `scope`: a model binding's `quota_scope`, or `("lookup", host)` (D194)."""
    want = (rpm, tpm, rpd, bills_reservation)
    have = _LIMITERS.get(scope)
    if have is None:
        _LIMITERS[scope] = have = RateLimiter(rpm=want[0], tpm=want[1], rpd=want[2], bills_reservation=want[3])
    elif (have.rpm, have.tpm, have.rpd, have.bills_reservation) != want:
        raise CapabilityMismatch(
            f"quota scope {scope} already bound with rpm/tpm/rpd/bills "
            f"{(have.rpm, have.tpm, have.rpd, have.bills_reservation)}, not {want}"
        )
    return have


def reset_limiters() -> None:
    """Tests only: forget every process limiter."""
    _LIMITERS.clear()


def build_provider(
    binding: Binding,
    *,
    api_key: str,
    rate_card: RateCard,
    user_agent: str,
    timeout_s: float,
    max_attempts: int,
) -> ModelProvider:
    return OpenAICompatProvider(
        name=binding.provider,
        model=binding.model,
        base_url=binding.base_url,
        api_key=api_key,
        caps=binding.caps,
        authority_role=binding.authority_role,
        limiter=_limiter_for(
            quota_scope(binding.provider, binding.model), rpm=binding.rpm, tpm=binding.tpm, rpd=binding.rpd,
            bills_reservation=binding.bills_reservation,
        ),
        rate_card=rate_card,
        user_agent=user_agent,
        timeout_s=timeout_s,
        metered=binding.metered,
        routing=binding.routing,
        max_attempts=max_attempts,
    )


def check_needs(needs_by_node: dict[str, tuple[str, Needs]], providers: dict[str, ModelProvider]) -> list[str]:
    """Check every node's requirement against its tier's adapter. Returns the degradations found.

    Raises on a requirement that cannot be met even by degrading; returns the ones that can, so the
    caller can stamp them on the trace rather than discovering them silently.
    """
    degradations: list[str] = []
    for node, (tier, needs) in sorted(needs_by_node.items()):
        provider = providers.get(tier)
        if provider is None:
            raise CapabilityMismatch(f"node {node!r} names tier {tier!r}, which is not bound")

        unmet = needs.unmet(provider.caps)
        if unmet:
            raise CapabilityMismatch(
                f"node {node!r} needs {', '.join(unmet)}; tier {tier!r} is bound to "
                f"{provider.name}/{provider.model}, which cannot provide it"
            )

        for degradation in needs.degradations(provider.caps, provider.authority_role):
            logger.warning(
                "node %s degrades on %s against %s/%s", node, degradation, provider.name, provider.model
            )
            degradations.append(f"{node}:{degradation}")
    return degradations
