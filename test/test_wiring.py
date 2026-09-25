"""Per-provider binding: limits come from the provider's published table, never from a default."""

from __future__ import annotations

import pytest

from src.mediation.wiring import BASETEN_RPD, GROQ_RPD, _binding
from src.providers.registry import CapabilityMismatch

BASE_URL = "https://inference.baseten.co/v1"


def test_groq_binding_carries_the_free_tier_ceilings():
    bound = _binding("groq", "openai/gpt-oss-20b", "https://api.groq.com/openai/v1", "system")
    assert (bound.rpm, bound.tpm, bound.rpd) == (30, 8000, GROQ_RPD)
    assert bound.metered is False


def test_baseten_binding_carries_the_console_limits_and_is_metered():
    bound = _binding("baseten", "openai/gpt-oss-120b", BASE_URL, "system")
    assert (bound.rpm, bound.tpm, bound.rpd) == (15, 100_000, BASETEN_RPD)
    assert bound.metered is True


def test_the_cheap_tier_carries_its_own_higher_limits():
    """Per-model, not per-provider: the cheap model's window is 8x the deep model's (P1-F1)."""
    bound = _binding("baseten", "deepseek-ai/DeepSeek-V4-Flash-0731", BASE_URL, "system")
    assert (bound.rpm, bound.tpm) == (120, 500_000)


def test_a_baseten_model_without_published_limits_is_refused():
    with pytest.raises(CapabilityMismatch, match="no published rpm/tpm"):
        _binding("baseten", "openai/gpt-oss-20b", BASE_URL, "system")


def test_an_unknown_provider_is_refused_rather_than_defaulted():
    with pytest.raises(ValueError, match="no binding for provider"):
        _binding("openrouter", "openai/gpt-oss-120b", BASE_URL, "system")
