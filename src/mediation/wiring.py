"""Building the executor and the adapters it owns.

Wiring lives inside mediation because a provider handle is a way to call a model without passing
`decide()`. Nothing outside this package may import `src/providers/` (invariant 1), so nothing
outside it can hold one — the CLI asks for an executor and gets no adapter reference.

Every binding states its own rpm/tpm/rpd, on a free key and a paid one alike (D37).
"""

from __future__ import annotations

from dataclasses import dataclass

from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import Executor
from src.providers.arxiv import ArxivFetcher, is_arxiv_target, parse_target
from src.providers.contract import AuthorityRole, ModelProvider
from src.providers.fake import FakeProvider
from src.providers.pricing import RateCard
from src.providers.registry import (
    BASETEN_CAPS,
    GROQ_CAPS,
    Binding,
    baseten_limits,
    build_provider,
)

#: P0's bindings. Groq won C2 on all three criteria (D35); the limits are Groq's measured free-tier
#: ceilings (P-1-F20), stated here rather than defaulted anywhere.
GROQ_RPM, GROQ_TPM, GROQ_RPD = 30, 8000, 1000

#: Baseten publishes no daily cap, so `rpd` is an operator-set spend ceiling wearing a request
#: count (`limits.py`): 500/day is ~$0.73 on gpt-oss-120b at P0's per-call averages. Operator
#: ruling 2026-09-20; raise it deliberately, never to make a run fit.
BASETEN_RPD = 500

#: Re-exported: nothing outside this package may import `src/providers/` (invariant 1), and the CLI
#: has to tell an arXiv target from a local path.
__all__ = ["Wiring", "build", "is_arxiv_target", "parse_target"]

#: Attempts per call, including the first.
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Wiring:
    executor: Executor
    rate_card: str
    provider_name: str


def _binding(provider: str, model: str, base_url: str, authority_role: AuthorityRole) -> Binding:
    """One tier's binding. Unknown provider is a build-time refusal, never a default."""
    if provider == "groq":
        return Binding(
            provider=provider, model=model, base_url=base_url, caps=GROQ_CAPS,
            authority_role=authority_role,
            rpm=GROQ_RPM, tpm=GROQ_TPM, rpd=GROQ_RPD, metered=False,
            bills_reservation=True,
        )
    if provider == "baseten":
        rpm, tpm = baseten_limits(model)
        return Binding(
            provider=provider, model=model, base_url=base_url, caps=BASETEN_CAPS,
            authority_role=authority_role,
            rpm=rpm, tpm=tpm, rpd=BASETEN_RPD, metered=True,
            bills_reservation=False,
        )
    raise ValueError(f"no binding for provider {provider!r}: state its caps and limits first (D37)")


def build(
    *,
    run_id: str,
    provider: str,
    tier_cheap_model: str,
    tier_deep_model: str,
    tier_cheap_authority_role: AuthorityRole,
    tier_deep_authority_role: AuthorityRole,
    base_url: str,
    api_key: str,
    user_agent: str,
    rate_card_path: str,
    budget: TrajectoryBudget,
    dry_run: bool,
    timeout_s: float = 120.0,
    warn_after_days: int = 90,
) -> Wiring:
    card = RateCard.load(rate_card_path, warn_after_days=warn_after_days)
    ledger = BudgetLedger(budget)

    if dry_run:
        fakes: dict[str, ModelProvider] = {
            "cheap": FakeProvider(authority_role=tier_cheap_authority_role),
            "deep": FakeProvider(authority_role=tier_deep_authority_role),
        }
        return Wiring(
            # No fetcher: a dry run does not reach the network, for a paper any more than a model.
            executor=Executor(run_id=run_id, providers=fakes, ledger=ledger),
            rate_card=card.rate_card,
            provider_name="fake",
        )

    providers = {
        tier: build_provider(
            _binding(provider, model, base_url, role),
            api_key=api_key,
            rate_card=card,
            user_agent=user_agent,
            timeout_s=timeout_s,
            max_attempts=MAX_ATTEMPTS,
        )
        for tier, model, role in (
            ("cheap", tier_cheap_model, tier_cheap_authority_role),
            ("deep", tier_deep_model, tier_deep_authority_role),
        )
    }
    return Wiring(
        executor=Executor(
            run_id=run_id,
            providers=providers,
            ledger=ledger,
            fetcher=ArxivFetcher(user_agent=user_agent, timeout_s=timeout_s),
        ),
        rate_card=card.rate_card,
        provider_name=provider,
    )
