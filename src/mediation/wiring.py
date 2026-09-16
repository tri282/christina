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
from src.providers.contract import ModelProvider
from src.providers.fake import FakeProvider
from src.providers.pricing import RateCard
from src.providers.registry import GROQ_CAPS, Binding, build_provider

#: P0's bindings. Groq won C2 on all three criteria (D35); the limits are Groq's measured free-tier
#: ceilings (P-1-F20), stated here rather than defaulted anywhere.
GROQ_RPM, GROQ_TPM, GROQ_RPD = 30, 8000, 1000

#: Attempts per call, including the first.
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Wiring:
    executor: Executor
    rate_card: str
    provider_name: str


def build(
    *,
    run_id: str,
    tier_cheap_model: str,
    tier_deep_model: str,
    base_url: str,
    api_key: str,
    user_agent: str,
    rate_card_path: str,
    budget: TrajectoryBudget,
    dry_run: bool,
    timeout_s: float = 60.0,
    warn_after_days: int = 90,
) -> Wiring:
    card = RateCard.load(rate_card_path, warn_after_days=warn_after_days)
    ledger = BudgetLedger(budget)

    if dry_run:
        fake: ModelProvider = FakeProvider()
        return Wiring(
            executor=Executor(run_id=run_id, providers={"cheap": fake, "deep": fake}, ledger=ledger),
            rate_card=card.rate_card,
            provider_name="fake",
        )

    providers = {
        tier: build_provider(
            Binding(
                provider="groq",
                model=model,
                base_url=base_url,
                caps=GROQ_CAPS,
                rpm=GROQ_RPM,
                tpm=GROQ_TPM,
                rpd=GROQ_RPD,
                metered=False,
            ),
            api_key=api_key,
            rate_card=card,
            user_agent=user_agent,
            timeout_s=timeout_s,
            max_attempts=MAX_ATTEMPTS,
        )
        for tier, model in (("cheap", tier_cheap_model), ("deep", tier_deep_model))
    }
    return Wiring(
        executor=Executor(run_id=run_id, providers=providers, ledger=ledger),
        rate_card=card.rate_card,
        provider_name="groq",
    )
