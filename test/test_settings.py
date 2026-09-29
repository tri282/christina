"""D11/D111: every Settings field is classified, config_version(graph) moves only on that graph's
answer-affecting fields, and the two graphs' subsets never disagree with OPERATIONAL."""

from __future__ import annotations

import pytest

from src.settings import (
    ANSWER_AFFECTING_CONSULT,
    ANSWER_AFFECTING_INGEST,
    OPERATIONAL,
    Settings,
)

ENV = {
    "CHRISTINA_PROVIDER": "groq",
    "CHRISTINA_TIER_CHEAP_MODEL": "openai/gpt-oss-20b",
    "CHRISTINA_TIER_DEEP_MODEL": "openai/gpt-oss-120b",
    "CHRISTINA_TIER_CHEAP_AUTHORITY_ROLE": "system",
    "CHRISTINA_TIER_DEEP_AUTHORITY_ROLE": "developer",
    "CHRISTINA_PROVIDER_BASE_URL": "https://api.groq.com/openai/v1",
    "CHRISTINA_TEMPERATURE": "0.0",
    "CHRISTINA_MAX_OUTPUT_TOKENS": "2048",
    "CHRISTINA_SECTION_CHAR_FLOOR": "500",
    "CHRISTINA_SECTION_CHAR_CEILING": "12000",
    "CHRISTINA_RETRIEVER_LIMIT": "10",
    "CHRISTINA_CONSOLIDATION_RULES_VERSION": "cr5",
    "CHRISTINA_CONSOLIDATE_MAX_OUTPUT_TOKENS": "4096",
    "CHRISTINA_REASONING_EFFORT": "",
    "CHRISTINA_PROVIDER_ROUTING": "",
    "CHRISTINA_RETRIEVER": "fts5",
    "CHRISTINA_HUB_PATH": "hub.db",
    "CHRISTINA_CHECKPOINT_PATH": "checkpoints.db",
    "CHRISTINA_BUSY_TIMEOUT_MS": "5000",
    "CHRISTINA_API_KEY": "secret-value",
    "CHRISTINA_USER_AGENT": "christina/0.1",
    "CHRISTINA_LOG_LEVEL": "INFO",
    "CHRISTINA_RATE_CARD_PATH": "pricing/2026-09-15.json",
    "CHRISTINA_FANOUT_LIMIT": "4",
    "CHRISTINA_CONSULT_SUBQUESTION_CAP": "1",
    "CHRISTINA_CONSULT_PLAN_QUERY_CAP": "3",
    "CHRISTINA_CONSULT_LOOP_N": "3",
    "CHRISTINA_CONSULT_WORKER_MAX_TURNS": "6",
    "CHRISTINA_CONSULT_MAX_PROPOSALS": "3",
    "CHRISTINA_CONSULT_FANOUT_LIMIT": "4",
    "CHRISTINA_CONSULT_MAX_STEPS": "40",
    "CHRISTINA_CONSULT_MAX_WALL_S": "600",
    "CHRISTINA_CONSULT_MAX_TOKENS": "150000",
    "CHRISTINA_CONSULT_MAX_USD": "0.05",
    "CHRISTINA_INGEST_MAX_STEPS": "60",
    "CHRISTINA_INGEST_MAX_WALL_S": "600",
    "CHRISTINA_INGEST_MAX_TOKENS": "200000",
    "CHRISTINA_INGEST_MAX_USD": "0.05",
}


def settings(**overrides: str) -> Settings:
    return Settings.from_env(ENV | overrides)


def test_every_field_is_classified_exactly_once():
    fields = set(Settings.model_fields)
    answer_affecting = ANSWER_AFFECTING_INGEST | ANSWER_AFFECTING_CONSULT
    assert fields == answer_affecting | OPERATIONAL
    assert not answer_affecting & OPERATIONAL


def test_from_env_names_every_missing_variable():
    incomplete = {k: v for k, v in ENV.items() if k != "CHRISTINA_TEMPERATURE"}
    with pytest.raises(ValueError, match="CHRISTINA_TEMPERATURE"):
        Settings.from_env(incomplete)


def test_config_version_is_stable_across_instances():
    assert settings().config_version("ingest") == settings().config_version("ingest")
    assert settings().config_version("consult") == settings().config_version("consult")


def test_config_version_moves_on_an_answer_affecting_change():
    assert settings().config_version("ingest") != settings(CHRISTINA_TEMPERATURE="0.7").config_version("ingest")
    assert settings().config_version("consult") != settings(CHRISTINA_TEMPERATURE="0.7").config_version("consult")


def test_config_version_ignores_an_operational_change():
    assert settings().config_version("ingest") == settings(CHRISTINA_HUB_PATH="other.db").config_version("ingest")


def test_the_rules_version_is_answer_affecting():
    assert "consolidation_rules_version" in ANSWER_AFFECTING_INGEST


def test_an_env_rules_version_that_disagrees_with_the_code_is_refused():
    with pytest.raises(ValueError, match="consolidation rules"):
        settings(CHRISTINA_CONSOLIDATION_RULES_VERSION="cr1")


def test_config_version_ignores_a_fanout_limit_change():
    assert settings().config_version("ingest") == settings(CHRISTINA_FANOUT_LIMIT="8").config_version("ingest")


def test_config_version_moves_when_consolidate_max_output_tokens_changes():
    assert (
        settings().config_version("ingest")
        != settings(CHRISTINA_CONSOLIDATE_MAX_OUTPUT_TOKENS="8192").config_version("ingest")
    )


def test_reasoning_effort_is_answer_affecting():
    assert "reasoning_effort" in ANSWER_AFFECTING_INGEST
    assert "reasoning_effort" in ANSWER_AFFECTING_CONSULT


def test_config_version_moves_when_reasoning_effort_changes():
    assert (
        settings().config_version("ingest")
        != settings(CHRISTINA_REASONING_EFFORT="high").config_version("ingest")
    )


def test_an_unknown_reasoning_effort_is_refused():
    with pytest.raises(ValueError, match="reasoning_effort"):
        settings(CHRISTINA_REASONING_EFFORT="max")


@pytest.mark.parametrize("name", ["CHRISTINA_TIER_CHEAP_AUTHORITY_ROLE", "CHRISTINA_TIER_DEEP_AUTHORITY_ROLE"])
def test_a_missing_authority_role_is_refused(name):
    """P4pre-F5: no default, a model swap must restate it."""
    with pytest.raises(ValueError, match=name):
        Settings.from_env({k: v for k, v in ENV.items() if k != name})


@pytest.mark.parametrize("name", ["CHRISTINA_TIER_CHEAP_AUTHORITY_ROLE", "CHRISTINA_TIER_DEEP_AUTHORITY_ROLE"])
def test_an_unknown_authority_role_is_refused(name):
    with pytest.raises(ValueError, match="authority_role"):
        settings(**{name: "assistant"})


@pytest.mark.parametrize("graph", ["ingest", "consult"])
@pytest.mark.parametrize("name", ["CHRISTINA_TIER_CHEAP_AUTHORITY_ROLE", "CHRISTINA_TIER_DEEP_AUTHORITY_ROLE"])
def test_config_version_moves_when_only_an_authority_role_changes(graph, name):
    """P4pre-F3..F5: the role alone moves extraction, so it is answer-affecting on both graphs."""
    assert settings().config_version(graph) != settings(**{name: "user"}).config_version(graph)


def test_the_api_key_does_not_render():
    s = settings()
    assert "secret-value" not in repr(s)
    assert s.api_key.get_secret_value() == "secret-value"


def test_consult_subquestion_cap_is_consult_answer_affecting_not_ingest():
    assert "consult_subquestion_cap" in ANSWER_AFFECTING_CONSULT
    assert "consult_subquestion_cap" not in ANSWER_AFFECTING_INGEST


def test_consult_config_version_ignores_an_ingest_only_change():
    """`section_char_floor` is ingest-only: the consult graph never sections a document."""
    assert (
        settings().config_version("consult")
        == settings(CHRISTINA_SECTION_CHAR_FLOOR="800").config_version("consult")
    )


def test_consult_config_version_moves_when_max_output_tokens_changes():
    """`max_output_tokens` bounds plan/worker/judge output too, so it is answer-affecting for both
    graphs, not ingest-only."""
    assert (
        settings().config_version("consult")
        != settings(CHRISTINA_MAX_OUTPUT_TOKENS="4096").config_version("consult")
    )


def test_ingest_config_version_ignores_a_consult_only_change():
    assert (
        settings().config_version("ingest")
        == settings(CHRISTINA_CONSULT_SUBQUESTION_CAP="5").config_version("ingest")
    )


def test_consult_config_version_moves_when_subquestion_cap_changes():
    assert (
        settings().config_version("consult")
        != settings(CHRISTINA_CONSULT_SUBQUESTION_CAP="5").config_version("consult")
    )


def test_ceilings_are_operational():
    for name in (
        "consult_max_steps", "consult_max_wall_s", "consult_max_tokens", "consult_max_usd",
        "ingest_max_steps", "ingest_max_wall_s", "ingest_max_tokens", "ingest_max_usd",
        "consult_fanout_limit",
    ):
        assert name in OPERATIONAL


def test_max_usd_empty_string_is_none():
    s = settings(CHRISTINA_CONSULT_MAX_USD="", CHRISTINA_INGEST_MAX_USD="")
    assert s.consult_budget_usd() is None
    assert s.ingest_spawn_budget_usd() is None


def test_max_usd_a_number_parses():
    assert settings().consult_budget_usd() == 0.05
    assert settings().ingest_spawn_budget_usd() == 0.05


def test_max_usd_garbage_is_refused():
    with pytest.raises(ValueError):
        settings(CHRISTINA_CONSULT_MAX_USD="not-a-number")


# --- P8-D4/D155/D161: provider_routing, retriever, embed_* -----------------------------------

def test_provider_routing_is_shared_answer_affecting():
    assert "provider_routing" in ANSWER_AFFECTING_INGEST
    assert "provider_routing" in ANSWER_AFFECTING_CONSULT


def test_config_version_moves_when_provider_routing_changes():
    routed = settings(CHRISTINA_PROVIDER_ROUTING='{"order": ["anthropic"], "allow_fallbacks": false}')
    assert settings().config_version("ingest") != routed.config_version("ingest")
    assert settings().config_version("consult") != routed.config_version("consult")


def test_a_keyless_fts5_settings_boots_with_no_embed_fields():
    """Index Gap 2: embed_* are required only when retriever=dense."""
    s = settings()
    assert s.retriever == "fts5"
    assert s.embed_model is None
    assert s.embed_api_key is None


def test_retriever_is_consult_only_answer_affecting():
    for name in ("retriever", "embed_model", "embed_base_url", "embed_routing"):
        assert name in ANSWER_AFFECTING_CONSULT
        assert name not in ANSWER_AFFECTING_INGEST


def test_config_version_moves_when_retriever_changes():
    dense_env = ENV | {
        "CHRISTINA_RETRIEVER": "dense",
        "CHRISTINA_EMBED_MODEL": "qwen/qwen3-embedding-8b",
        "CHRISTINA_EMBED_BASE_URL": "https://openrouter.ai/api/v1",
        "CHRISTINA_EMBED_ROUTING": '{"order": ["deepinfra"], "allow_fallbacks": false, "zdr": true}',
        "CHRISTINA_EMBED_API_KEY": "embed-secret",
    }
    dense = Settings.from_env(dense_env)
    assert settings().config_version("consult") != dense.config_version("consult")
    # ingest never reads the retriever, so its config_version is untouched by the switch.
    assert settings().config_version("ingest") == dense.config_version("ingest")


def test_dense_retriever_requires_every_embed_field():
    dense_env = ENV | {"CHRISTINA_RETRIEVER": "dense"}
    with pytest.raises(ValueError, match="CHRISTINA_EMBED_MODEL"):
        Settings.from_env(dense_env)


def test_dense_retriever_with_every_embed_field_boots():
    dense_env = ENV | {
        "CHRISTINA_RETRIEVER": "dense",
        "CHRISTINA_EMBED_MODEL": "qwen/qwen3-embedding-8b",
        "CHRISTINA_EMBED_BASE_URL": "https://openrouter.ai/api/v1",
        "CHRISTINA_EMBED_ROUTING": '{"order": ["deepinfra"], "allow_fallbacks": false, "zdr": true}',
        "CHRISTINA_EMBED_API_KEY": "embed-secret",
    }
    s = Settings.from_env(dense_env)
    assert s.retriever == "dense"
    assert s.embed_api_key.get_secret_value() == "embed-secret"


def test_an_unknown_retriever_is_refused():
    with pytest.raises(ValueError, match="retriever"):
        settings(CHRISTINA_RETRIEVER="vec")
