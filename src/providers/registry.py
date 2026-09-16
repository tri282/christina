"""Tier to adapter resolution, and the build-time capability check.

A node names a tier, never a model. Every node's `Needs` is checked against the bound adapter at
graph build time: a capability mismatch found on the fourth section of the twelfth paper has already
spent money (docs/02-provider-seam.md §III).

Every binding carries its own `rpm`/`tpm`/`rpd`, required, on a free key and a paid one alike (D37).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from src.providers.contract import Capabilities, ModelProvider, Needs
from src.providers.limits import RateLimiter
from src.providers.openai_compat import OpenAICompatProvider
from src.providers.pricing import RateCard

logger = logging.getLogger(__name__)

#: Measured at P-1 (P-1-F16..F24, C2). Both Groq tiers are native json_schema and honor a system role.
GROQ_CAPS = Capabilities(
    structured_output="native",
    tool_calling="native",
    streaming=False,
    max_context_tokens=131_072,
    max_output_tokens=32_768,
    supports_system_role=True,
    rate_limit_signal="reset_header",
)


class CapabilityMismatch(RuntimeError):
    """A node needs something the bound adapter cannot do. Raised at build time, never mid-run."""


@dataclass(frozen=True)
class Binding:
    """One tier's provider, model and the three limits that bound it."""

    provider: str
    model: str
    base_url: str
    caps: Capabilities
    rpm: int
    tpm: int
    rpd: int
    metered: bool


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
        limiter=RateLimiter(rpm=binding.rpm, tpm=binding.tpm, rpd=binding.rpd),
        rate_card=rate_card,
        user_agent=user_agent,
        timeout_s=timeout_s,
        metered=binding.metered,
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

        for degradation in needs.degradations(provider.caps):
            logger.warning(
                "node %s degrades on %s against %s/%s", node, degradation, provider.name, provider.model
            )
            degradations.append(f"{node}:{degradation}")
    return degradations
