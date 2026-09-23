"""D11: every Settings field is classified, and config_version moves only on answer-affecting fields."""

from __future__ import annotations

import pytest

from src.settings import ANSWER_AFFECTING, OPERATIONAL, Settings

ENV = {
    "CHRISTINA_PROVIDER": "groq",
    "CHRISTINA_TIER_CHEAP_MODEL": "openai/gpt-oss-20b",
    "CHRISTINA_TIER_DEEP_MODEL": "openai/gpt-oss-120b",
    "CHRISTINA_PROVIDER_BASE_URL": "https://api.groq.com/openai/v1",
    "CHRISTINA_TEMPERATURE": "0.0",
    "CHRISTINA_MAX_OUTPUT_TOKENS": "2048",
    "CHRISTINA_SECTION_CHAR_FLOOR": "500",
    "CHRISTINA_SECTION_CHAR_CEILING": "12000",
    "CHRISTINA_RETRIEVER_LIMIT": "10",
    "CHRISTINA_CONSOLIDATION_RULES_VERSION": "cr5",
    "CHRISTINA_CONSOLIDATE_MAX_OUTPUT_TOKENS": "4096",
    "CHRISTINA_REASONING_EFFORT": "",
    "CHRISTINA_HUB_PATH": "hub.db",
    "CHRISTINA_CHECKPOINT_PATH": "checkpoints.db",
    "CHRISTINA_BUSY_TIMEOUT_MS": "5000",
    "CHRISTINA_API_KEY": "secret-value",
    "CHRISTINA_USER_AGENT": "christina/0.1",
    "CHRISTINA_LOG_LEVEL": "INFO",
    "CHRISTINA_RATE_CARD_PATH": "pricing/2026-09-15.json",
    "CHRISTINA_FANOUT_LIMIT": "4",
}


def settings(**overrides: str) -> Settings:
    return Settings.from_env(ENV | overrides)


def test_every_field_is_classified_exactly_once():
    fields = set(Settings.model_fields)
    assert fields == ANSWER_AFFECTING | OPERATIONAL
    assert not ANSWER_AFFECTING & OPERATIONAL


def test_from_env_names_every_missing_variable():
    incomplete = {k: v for k, v in ENV.items() if k != "CHRISTINA_TEMPERATURE"}
    with pytest.raises(ValueError, match="CHRISTINA_TEMPERATURE"):
        Settings.from_env(incomplete)


def test_config_version_is_stable_across_instances():
    assert settings().config_version() == settings().config_version()


def test_config_version_moves_on_an_answer_affecting_change():
    assert settings().config_version() != settings(CHRISTINA_TEMPERATURE="0.7").config_version()


def test_config_version_ignores_an_operational_change():
    assert settings().config_version() == settings(CHRISTINA_HUB_PATH="other.db").config_version()


def test_the_rules_version_is_answer_affecting():
    assert "consolidation_rules_version" in ANSWER_AFFECTING


def test_an_env_rules_version_that_disagrees_with_the_code_is_refused():
    with pytest.raises(ValueError, match="consolidation rules"):
        settings(CHRISTINA_CONSOLIDATION_RULES_VERSION="cr1")


def test_config_version_ignores_a_fanout_limit_change():
    assert settings().config_version() == settings(CHRISTINA_FANOUT_LIMIT="8").config_version()


def test_config_version_moves_when_consolidate_max_output_tokens_changes():
    assert (
        settings().config_version()
        != settings(CHRISTINA_CONSOLIDATE_MAX_OUTPUT_TOKENS="8192").config_version()
    )


def test_reasoning_effort_is_answer_affecting():
    assert "reasoning_effort" in ANSWER_AFFECTING


def test_config_version_moves_when_reasoning_effort_changes():
    assert (
        settings().config_version()
        != settings(CHRISTINA_REASONING_EFFORT="high").config_version()
    )


def test_an_unknown_reasoning_effort_is_refused():
    with pytest.raises(ValueError, match="reasoning_effort"):
        settings(CHRISTINA_REASONING_EFFORT="max")


def test_the_api_key_does_not_render():
    s = settings()
    assert "secret-value" not in repr(s)
    assert s.api_key.get_secret_value() == "secret-value"
