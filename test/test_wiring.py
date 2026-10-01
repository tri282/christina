"""Per-provider binding: limits come from the provider's published table, never from a default."""

from __future__ import annotations

import pytest

from src.hub.db import open_hub
from src.hub.write import persist
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import Executor
from src.mediation.wiring import (
    GROQ_RPD,
    _binding,
    bind_retriever,
    build,
    build_decide_provider,
    build_embed_provider,
    spend_ceiling,
)
from src.providers.registry import CapabilityMismatch
from test.test_write import ingest_run, record

BASE_URL = "https://inference.baseten.co/v1"


def test_groq_binding_carries_the_free_tier_ceilings():
    bound = _binding("groq", "openai/gpt-oss-20b", "https://api.groq.com/openai/v1", "system", rpd=7)
    assert (bound.rpm, bound.tpm, bound.rpd) == (30, 8000, GROQ_RPD)
    assert bound.metered is False


def test_baseten_binding_carries_the_console_limits_and_is_metered():
    bound = _binding("baseten", "openai/gpt-oss-120b", BASE_URL, "system", rpd=2_000)
    assert (bound.rpm, bound.tpm, bound.rpd) == (15, 100_000, 2_000)
    assert bound.metered is True


def test_the_cheap_tier_carries_its_own_higher_limits():
    """Per-model, not per-provider: the cheap model's window is 8x the deep model's (P1-F1)."""
    bound = _binding("baseten", "deepseek-ai/DeepSeek-V4-Flash-0731", BASE_URL, "system", rpd=2_000)
    assert (bound.rpm, bound.tpm) == (120, 500_000)


def test_a_baseten_model_without_published_limits_is_refused():
    with pytest.raises(CapabilityMismatch, match="no published rpm/tpm"):
        _binding("baseten", "openai/gpt-oss-20b", BASE_URL, "system", rpd=2_000)


def test_an_unknown_provider_is_refused_rather_than_defaulted():
    with pytest.raises(ValueError, match="no binding for provider"):
        _binding("cohere", "openai/gpt-oss-120b", BASE_URL, "system", rpd=2_000)


def test_openrouter_binding_carries_the_landed_limits_and_is_metered():
    """D161, A5 Q11: embed and Sonnet rows."""
    bound = _binding("openrouter", "qwen/qwen3-embedding-8b", "https://openrouter.ai/api/v1", "system", rpd=2_000)
    assert (bound.rpm, bound.tpm, bound.rpd) == (60, 200_000, 2_000)
    assert bound.metered is True
    sonnet = _binding("openrouter", "anthropic/claude-sonnet-5", "https://openrouter.ai/api/v1", "system", rpd=2_000)
    assert (sonnet.rpm, sonnet.tpm, sonnet.rpd) == (30, 400_000, 2_000)
    assert (sonnet.caps.structured_output, sonnet.caps.tool_calling) == ("native", "native")
    assert bound.caps.structured_output == "none"


def test_an_openrouter_model_without_published_limits_is_refused():
    with pytest.raises(CapabilityMismatch, match="no published rpm/tpm"):
        _binding("openrouter", "anthropic/claude-sonnet-PLACEHOLDER", "https://openrouter.ai/api/v1", "system", rpd=2_000)


def test_openrouter_binding_carries_its_routing_object():
    routing = {"order": ["deepinfra"], "allow_fallbacks": False, "zdr": True}
    bound = _binding(
        "openrouter", "qwen/qwen3-embedding-8b", "https://openrouter.ai/api/v1", "system", rpd=2_000,
        routing=routing,
    )
    assert bound.routing == routing


def test_a_non_openrouter_binding_never_carries_routing():
    """Groq and Baseten are not routed: `routing` is accepted for call-shape uniformity and dropped."""
    bound = _binding(
        "groq", "openai/gpt-oss-20b", "https://api.groq.com/openai/v1", "system", rpd=7, routing={"order": ["x"]},
    )
    assert bound.routing is None


# --- bind_retriever (D155): what a consult executor's `run.retriever` stamps --------------------

def _executor(conn) -> Executor:
    budget = TrajectoryBudget(max_steps=10, max_wall_s=60.0, max_tokens=10_000, max_usd=None)
    return Executor(run_id="r1", providers={}, ledger=BudgetLedger(budget, process=SpendCeiling(100.0)), hub_conn=conn)


def test_bind_retriever_fts5_never_touches_the_embed_slot(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    ex = _executor(conn)
    bind_retriever(
        ex, conn=conn, retriever="fts5", embed_model=None, embed_base_url=None,
        embed_api_key=None, embed_routing=None, embed_rpd=None, rrf_k=None, hybrid_pool=None,
        rate_card_path="pricing/2026-09-15.json",
        user_agent="christina/0.1",
    )
    assert ex.retriever.name == "fts5"
    assert "embed" not in ex.providers
    assert ex.embed_routing is None
    conn.close()


def test_bind_retriever_dense_binds_the_embed_slot_and_stamps_the_vec_name(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    ex = _executor(conn)
    bind_retriever(
        ex, conn=conn, retriever="dense", embed_model="qwen/qwen3-embedding-8b",
        embed_base_url="https://openrouter.ai/api/v1", embed_api_key="k",
        embed_routing='{"order": ["deepinfra"], "allow_fallbacks": false, "zdr": true}', embed_rpd=2_000,
        rrf_k=None, hybrid_pool=None, rate_card_path="pricing/2026-09-15.json", user_agent="christina/0.1",
    )
    assert ex.retriever.name == "vec:qwen/qwen3-embedding-8b:claim+method+prose"
    assert "embed" in ex.providers
    assert ex.embed_routing == {"order": ["deepinfra"], "allow_fallbacks": False, "zdr": True}
    conn.close()


def test_bind_retriever_hybrid_binds_the_embed_slot_and_stamps_the_d183_name(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    ex = _executor(conn)
    bind_retriever(
        ex, conn=conn, retriever="hybrid", embed_model="qwen/qwen3-embedding-8b",
        embed_base_url="https://openrouter.ai/api/v1", embed_api_key="k",
        embed_routing='{"order": ["deepinfra"], "allow_fallbacks": false, "zdr": true}', embed_rpd=2_000,
        rrf_k=30, hybrid_pool=10, rate_card_path="pricing/2026-09-15.json", user_agent="christina/0.1",
    )
    assert ex.retriever.name == "hybrid:rrf:k=30:pool=10:fts5+vec:qwen/qwen3-embedding-8b"
    assert "embed" in ex.providers
    with pytest.raises(ValueError, match="rrf_k"):
        bind_retriever(
            _executor(conn), conn=conn, retriever="hybrid", embed_model="qwen/qwen3-embedding-8b",
            embed_base_url="https://openrouter.ai/api/v1", embed_api_key="k", embed_routing="{}", embed_rpd=1,
            rrf_k=None, hybrid_pool=10, rate_card_path="pricing/2026-09-15.json", user_agent="christina/0.1",
        )
    conn.close()


def test_serve_always_binds_fts5_never_bind_retriever():
    """D155: `serve` stays untouched - `Fts5Retriever`, no embed key needed (D101/D107). A static
    check rather than driving the whole stdio server: `bind_retriever` must not even appear in
    `serve`'s own function body."""
    import inspect

    from src import cli

    source = inspect.getsource(cli.serve)
    assert "bind_retriever" not in source
    assert "Fts5Retriever" in source


# --- D174/D176: one limiter per scope, one spend ceiling per process -------------------------------

_OR = "https://openrouter.ai/api/v1"
_ROUTING = '{"order": ["deepinfra"], "allow_fallbacks": false, "zdr": true}'


def _embed(rpd: int):
    return build_embed_provider(
        embed_model="qwen/qwen3-embedding-8b", embed_base_url=_OR, embed_api_key="k", rpd=rpd,
        rate_card_path="pricing/2026-09-15.json", user_agent="christina/0.1",
    )


def _decide(rpd: int):
    return build_decide_provider(
        model="typesafe/jev-1.13", base_url=_OR, api_key="k", routing=_ROUTING, rpd=rpd,
        rate_card_path="pricing/2026-09-30.json", user_agent="christina/0.1",
    )


def test_embed_builds_share_one_limiter_and_refuse_a_different_rpd():
    assert _embed(2_000)._limiter is _embed(2_000)._limiter
    with pytest.raises(CapabilityMismatch, match="qwen3-embedding-8b"):
        _embed(1_000)


def test_decide_builds_share_one_limiter_and_refuse_a_different_rpd():
    assert _decide(2_000)._limiter is _decide(2_000)._limiter
    with pytest.raises(CapabilityMismatch, match="jev-1.13"):
        _decide(1_000)


def _build(process_max_usd: float):
    return build(
        run_id="r1", provider="groq", tier_cheap_model="m1", tier_deep_model="m2",
        tier_cheap_authority_role="system", tier_deep_authority_role="system",
        base_url="https://api.groq.com/openai/v1", api_key="k", user_agent="christina/0.1",
        rate_card_path="pricing/2026-09-15.json",
        budget=TrajectoryBudget(max_steps=1, max_wall_s=1.0, max_tokens=1, max_usd=None), dry_run=True,
        rpd_cheap=2_000, rpd_deep=2_000, process_max_usd=process_max_usd,
    )


def test_every_build_in_a_process_shares_one_spend_ceiling():
    first, second = _build(0.25), _build(0.25)
    assert first.executor.ledger._process is second.executor.ledger._process is spend_ceiling(0.25)


def test_a_second_build_with_a_different_ceiling_raises():
    _build(0.25)
    with pytest.raises(CapabilityMismatch, match="process spend ceiling"):
        _build(1.00)
