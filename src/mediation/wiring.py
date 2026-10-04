"""Building the executor and the adapters it owns.

Wiring lives inside mediation because a provider handle is a way to call a model without passing
`decide()`. Nothing outside this package may import `src/providers/` (invariant 1), so nothing
outside it can hold one — the CLI asks for an executor and gets no adapter reference.

Every binding states its own rpm/tpm/rpd, on a free key and a paid one alike (D37); `rpd` for an
unpublished quota and the process spend ceiling come from the caller's env (D176).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from src.hub.embed import doc_template_for
from src.hub.retriever import DenseRetriever, Fts5Retriever, HybridRetriever
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import Executor
from src.providers.arxiv import ArxivFetcher, is_arxiv_target, parse_target
from src.providers.contract import AuthorityRole, ModelProvider
from src.providers.fake import FakeProvider
from src.providers.lookup import build_lookup_client
from src.providers.pricing import RateCard
from src.providers.registry import (
    BASETEN_CAPS,
    GROQ_CAPS,
    OPENROUTER_CAPS,
    Binding,
    CapabilityMismatch,
    baseten_limits,
    build_provider,
    openrouter_limits,
)

#: P0's bindings. Groq won C2 on all three criteria (D35); the limits are Groq's measured free-tier
#: ceilings (P-1-F20), stated here rather than defaulted anywhere.
GROQ_RPM, GROQ_TPM, GROQ_RPD = 30, 8000, 1000

#: Re-exported: nothing outside this package may import `src/providers/` (invariant 1), and the CLI
#: has to tell an arXiv target from a local path.
__all__ = [
    "Wiring", "bind_retriever", "build", "build_decide_provider", "build_embed_provider", "is_arxiv_target",
    "parse_target", "reset_spend_ceiling", "spend_ceiling",
]

#: Attempts per call, including the first.
MAX_ATTEMPTS = 3


#: One per process (D176), bound by the first caller that states a value.
_PROCESS: SpendCeiling | None = None


def spend_ceiling(max_usd: float) -> SpendCeiling:
    """This process's `SpendCeiling`; a caller stating a different value raises (D174's rule)."""
    global _PROCESS
    if _PROCESS is None:
        _PROCESS = SpendCeiling(max_usd)
    elif _PROCESS.max_usd != max_usd:
        raise CapabilityMismatch(f"process spend ceiling already bound at {_PROCESS.max_usd}, not {max_usd}")
    return _PROCESS


def reset_spend_ceiling() -> None:
    """Tests only: forget this process's ceiling."""
    global _PROCESS
    _PROCESS = None


@dataclass(frozen=True)
class Wiring:
    executor: Executor
    rate_card: str
    provider_name: str


def _binding(
    provider: str, model: str, base_url: str, authority_role: AuthorityRole, *,
    rpd: int, routing: dict[str, Any] | None = None,
) -> Binding:
    """One tier's binding. Unknown provider is a build-time refusal, never a default.

    `rpd` is the caller's env value (D176); Groq ignores it for its published `GROQ_RPD`. `routing` only ever reaches an `openrouter` binding: Groq and Baseten are not routed, so it is
    accepted here (uniform call shape for `build()`) but dropped on those two branches.
    """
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
            rpm=rpm, tpm=tpm, rpd=rpd, metered=True,
            bills_reservation=False,
        )
    if provider == "openrouter":
        rpm, tpm = openrouter_limits(model)
        return Binding(
            provider=provider, model=model, base_url=base_url, caps=OPENROUTER_CAPS[model],
            authority_role=authority_role,
            rpm=rpm, tpm=tpm, rpd=rpd, metered=True,
            # P8-F5: OpenRouter's `usage.cost` equals the card priced at actual tokens, 9/9 calls.
            bills_reservation=False,
            routing=routing,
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
    rpd_cheap: int,
    rpd_deep: int,
    process_max_usd: float,
    #: D161: '' = send nothing, byte-identical to a non-routed request (`Settings.provider_routing`).
    provider_routing: str = "",
    timeout_s: float = 120.0,
    warn_after_days: int = 90,
    #: D194, D198: the consult paths pass `Settings`' values; every other caller binds no lookup.
    paper_lookup: Literal["on", "off"] = "off",
    lookup_engine: Literal["openalex", "arxiv"] | None = None,
    lookup_rpd_openalex: int | None = None,
    lookup_rpd_arxiv: int | None = None,
    lookup_results_per_query: int | None = None,
    #: Gap ruling P2: an eval driver pins one engine by passing False; never read from `Settings`.
    lookup_failover: bool = True,
    lookup_timeout_s: float = 20.0,
) -> Wiring:
    card = RateCard.load(rate_card_path, warn_after_days=warn_after_days)
    ledger = BudgetLedger(budget, process=spend_ceiling(process_max_usd))
    routing = json.loads(provider_routing) if provider_routing else None

    if dry_run:
        fakes: dict[str, ModelProvider] = {
            "cheap": FakeProvider(authority_role=tier_cheap_authority_role),
            "deep": FakeProvider(authority_role=tier_deep_authority_role),
            # D185: the ingest screen's binding; consult never calls it.
            "decide": FakeProvider(authority_role="system"),
        }
        return Wiring(
            # No fetcher: a dry run does not reach the network, for a paper any more than a model.
            executor=Executor(run_id=run_id, providers=fakes, ledger=ledger),
            rate_card=card.rate_card,
            provider_name="fake",
        )

    providers = {
        tier: build_provider(
            _binding(provider, model, base_url, role, rpd=rpd, routing=routing),
            api_key=api_key,
            rate_card=card,
            user_agent=user_agent,
            timeout_s=timeout_s,
            max_attempts=MAX_ATTEMPTS,
        )
        for tier, model, role, rpd in (
            ("cheap", tier_cheap_model, tier_cheap_authority_role, rpd_cheap),
            ("deep", tier_deep_model, tier_deep_authority_role, rpd_deep),
        )
    }
    lookup = None
    if paper_lookup == "on":
        if lookup_engine is None or lookup_rpd_openalex is None or lookup_rpd_arxiv is None or lookup_results_per_query is None:
            raise ValueError("paper_lookup=on requires lookup_engine, both lookup rpd values and results per query (D208)")
        lookup = build_lookup_client(
            engine=lookup_engine, rpd_openalex=lookup_rpd_openalex, rpd_arxiv=lookup_rpd_arxiv,
            results_per_query=lookup_results_per_query, user_agent=user_agent, timeout_s=lookup_timeout_s,
            failover=lookup_failover,
        )
    return Wiring(
        executor=Executor(
            run_id=run_id,
            providers=providers,
            ledger=ledger,
            fetcher=ArxivFetcher(user_agent=user_agent, timeout_s=timeout_s),
            lookup=lookup,
        ),
        rate_card=card.rate_card,
        provider_name=provider,
    )


def bind_retriever(
    executor: Executor,
    *,
    conn: Any,
    retriever: str,
    embed_model: str | None,
    embed_base_url: str | None,
    embed_api_key: str | None,
    embed_routing: str | None,
    embed_rpd: int | None,
    rrf_k: int | None,
    hybrid_pool: int | None,
    rate_card_path: str,
    user_agent: str,
) -> None:
    """D155, D183: binds `executor.retriever` (and, when dense or hybrid, `providers["embed"]`/
    `embed_routing`). Lives here, not in `src/mcp/consult.py`: that package may only reach the spine
    through the executor (`test_mcp_granular.py`'s import-boundary test), so the retriever and embed
    provider construction has to happen on this side of the call."""
    if retriever == "fts5":
        executor.retriever = Fts5Retriever(conn)
        return
    if retriever not in ("dense", "hybrid"):
        raise ValueError(f"unknown retriever {retriever!r}")
    if None in (embed_model, embed_base_url, embed_api_key, embed_routing, embed_rpd):
        raise ValueError(f"retriever={retriever} requires every embed_* setting")
    assert embed_model is not None and embed_base_url is not None
    assert embed_api_key is not None and embed_routing is not None and embed_rpd is not None
    dense = DenseRetriever(conn, embed_model, doc_template_for(embed_model))
    if retriever == "hybrid":
        if rrf_k is None or hybrid_pool is None:
            raise ValueError("retriever=hybrid requires rrf_k and hybrid_pool (D183)")
        executor.retriever = HybridRetriever(Fts5Retriever(conn), dense, rrf_k=rrf_k, pool=hybrid_pool)
    else:
        executor.retriever = dense
    executor.providers["embed"] = build_embed_provider(
        embed_model=embed_model, embed_base_url=embed_base_url, embed_api_key=embed_api_key,
        rpd=embed_rpd, rate_card_path=rate_card_path, user_agent=user_agent,
    )
    executor.embed_routing = json.loads(embed_routing)


def build_embed_provider(
    *,
    embed_model: str,
    embed_base_url: str,
    embed_api_key: str,
    rpd: int,
    rate_card_path: str,
    user_agent: str,
    timeout_s: float = 120.0,
    warn_after_days: int = 90,
) -> ModelProvider:
    """D155: the consult-only `embed` binding, built beside `build()`'s cheap/deep tiers when
    `Settings.retriever == 'dense'` (never for ingest, never for a `serve` session). `authority_role`
    is a placeholder: this binding's `complete()` is never called, only `embed()`. `embed_routing` is
    not baked in here - the executor passes it per call (`Executor.embed_routing`, D155), the same
    shape `provider.embed()` already takes."""
    card = RateCard.load(rate_card_path, warn_after_days=warn_after_days)
    return build_provider(
        _binding("openrouter", embed_model, embed_base_url, "system", rpd=rpd),
        api_key=embed_api_key,
        rate_card=card,
        user_agent=user_agent,
        timeout_s=timeout_s,
        max_attempts=MAX_ATTEMPTS,
    )


def build_fake_embed_provider() -> ModelProvider:
    """The dry run's `embed` binding (D217): deterministic vectors, no network."""
    return FakeProvider(authority_role="system")


def build_decide_provider(
    *,
    model: str,
    base_url: str,
    api_key: str,
    routing: str,
    rpd: int,
    rate_card_path: str,
    user_agent: str,
    timeout_s: float = 60.0,
    warn_after_days: int = 90,
) -> ModelProvider:
    """D173, D185: the decision-model binding for `providers["decide"]` (the ingest screen and the
    eval auditor), beside the chat tiers.
    `routing` has no default: the ZDR pin is stated by the caller, as `embed_routing` is (D169)."""
    card = RateCard.load(rate_card_path, warn_after_days=warn_after_days)
    return build_provider(
        _binding("openrouter", model, base_url, "system", rpd=rpd, routing=json.loads(routing)),
        api_key=api_key,
        rate_card=card,
        user_agent=user_agent,
        timeout_s=timeout_s,
        max_attempts=MAX_ATTEMPTS,
    )
