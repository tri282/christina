"""Tier binding: capability mismatch fails at build time, and every binding states its three limits."""

from __future__ import annotations

import pytest

from src.providers.contract import Needs
from src.providers.pricing import RateCard
from src.providers.registry import (
    GROQ_CAPS,
    Binding,
    CapabilityMismatch,
    build_provider,
    check_needs,
)

CARD = RateCard.load("pricing/2026-09-15.json", warn_after_days=3650)

CHEAP = Binding(
    provider="groq",
    model="openai/gpt-oss-20b",
    base_url="https://api.groq.com/openai/v1",
    caps=GROQ_CAPS,
    authority_role="system",
    rpm=30,
    tpm=8000,
    rpd=1000,
    metered=False,
    bills_reservation=True,
)


def provider(binding: Binding = CHEAP):
    return build_provider(binding, api_key="k", rate_card=CARD, user_agent="christina/0.1", timeout_s=30.0, max_attempts=3)


@pytest.mark.parametrize("missing", ["rpm", "tpm", "rpd"])
def test_a_binding_cannot_omit_a_limit(missing):
    """D37: a paid key is not exempt, so no binding may leave a limit unstated."""
    kwargs = {f.name: getattr(CHEAP, f.name) for f in CHEAP.__dataclass_fields__.values()}
    del kwargs[missing]
    with pytest.raises(TypeError):
        Binding(**kwargs)


def test_a_binding_cannot_omit_its_authority_role():
    """P4pre-F5: per binding, no default, so a model swap has to restate it."""
    kwargs = {f.name: getattr(CHEAP, f.name) for f in CHEAP.__dataclass_fields__.values()}
    del kwargs["authority_role"]
    with pytest.raises(TypeError):
        Binding(**kwargs)


def test_needs_met_by_the_bound_adapter_pass():
    assert check_needs({"extract": ("cheap", Needs(structured_output="native"))}, {"cheap": provider()}) == []


def test_an_unmet_need_fails_at_build_time_with_the_node_and_the_model():
    caps = type(GROQ_CAPS)(**{**GROQ_CAPS.__dict__, "structured_output": "none"})
    bound = provider(Binding(**{**CHEAP.__dict__, "caps": caps}))
    with pytest.raises(CapabilityMismatch, match="extract.*structured_output.*gpt-oss-20b"):
        check_needs({"extract": ("cheap", Needs(structured_output="native"))}, {"cheap": bound})


def test_an_unbound_tier_fails_rather_than_defaulting():
    with pytest.raises(CapabilityMismatch, match="not bound"):
        check_needs({"synthesize": ("deep", Needs())}, {"cheap": provider()})


def test_a_degradation_is_returned_rather_than_raised():
    bound = provider(Binding(**{**CHEAP.__dict__, "authority_role": "user"}))
    found = check_needs({"extract": ("cheap", Needs(authority_turn=True))}, {"cheap": bound})
    assert found == ["extract:no_system_role"]


# --- D174: one limiter per quota scope per process -------------------------------------------------

def test_two_builds_of_one_binding_share_one_limiter():
    assert provider()._limiter is provider()._limiter


def test_a_rebind_with_a_different_rpd_raises_naming_the_scope():
    provider()
    with pytest.raises(CapabilityMismatch, match=r"quota scope \('groq', 'openai/gpt-oss-20b'\)"):
        provider(Binding(**{**CHEAP.__dict__, "rpd": 999}))


def test_cheap_and_deep_on_one_model_with_different_rpd_raise():
    """The `env.openrouter.example.sh` Sonnet/Sonnet case: one scope, one number (D174 attack)."""
    from src.mediation.budget import TrajectoryBudget
    from src.mediation.wiring import build

    with pytest.raises(CapabilityMismatch, match="claude-sonnet-5"):
        build(
            run_id="r1", provider="openrouter", tier_cheap_model="anthropic/claude-sonnet-5",
            tier_deep_model="anthropic/claude-sonnet-5", tier_cheap_authority_role="system",
            tier_deep_authority_role="system", base_url="https://openrouter.ai/api/v1", api_key="k",
            user_agent="christina/0.1", rate_card_path="pricing/2026-09-28.json",
            budget=TrajectoryBudget(max_steps=1, max_wall_s=1.0, max_tokens=1, max_usd=None), dry_run=False,
            rpd_cheap=2_000, rpd_deep=1_000, process_max_usd=0.25,
        )
