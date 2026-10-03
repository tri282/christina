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
    "CHRISTINA_HUB_ROLE": "dev",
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
    "CHRISTINA_CONSULT_MODE": "medium",
    "CHRISTINA_PAPER_LOOKUP": "off",
    "CHRISTINA_CONSULT_MAX_LOOKUPS": "3",
    "CHRISTINA_LOOKUP_RESULTS_PER_QUERY": "10",
    "CHRISTINA_LOOKUP_ENGINE": "openalex",
    "CHRISTINA_CONSULT_MAX_STEPS": "40",
    "CHRISTINA_CONSULT_MAX_WALL_S": "600",
    "CHRISTINA_CONSULT_MAX_TOKENS": "150000",
    "CHRISTINA_CONSULT_MAX_USD": "0.05",
    "CHRISTINA_CONSULT_MAX_TOKENS_LOW": "100000",
    "CHRISTINA_CONSULT_MAX_WALL_S_LOW": "300",
    "CHRISTINA_INGEST_MAX_STEPS": "60",
    "CHRISTINA_INGEST_MAX_WALL_S": "600",
    "CHRISTINA_INGEST_MAX_TOKENS": "200000",
    "CHRISTINA_INGEST_MAX_USD": "0.05",
    "CHRISTINA_RPD_CHEAP": "2000",
    "CHRISTINA_RPD_DEEP": "2000",
    "CHRISTINA_DECIDE_RPD": "2000",
    "CHRISTINA_PROCESS_MAX_USD": "0.25",
    "CHRISTINA_SCREEN_MODEL": "typesafe/jev-1.13",
    "CHRISTINA_SCREEN_BASE_URL": "https://openrouter.ai/api/v1",
    "CHRISTINA_SCREEN_ROUTING": '{"order": ["typesafe"], "allow_fallbacks": false, "zdr": true}',
    "CHRISTINA_SCREEN_API_KEY": "screen-secret",
    "CHRISTINA_LOOK_AT": "0.1",
    "CHRISTINA_HOLD_AT": "0.5",
}

#: Dense-only additions (index Gap 2; `embed_rpd` by P9 Gap ruling 2).
DENSE_ENV = {
    "CHRISTINA_RETRIEVER": "dense",
    "CHRISTINA_EMBED_MODEL": "qwen/qwen3-embedding-8b",
    "CHRISTINA_EMBED_BASE_URL": "https://openrouter.ai/api/v1",
    "CHRISTINA_EMBED_ROUTING": '{"order": ["deepinfra"], "allow_fallbacks": false, "zdr": true}',
    "CHRISTINA_EMBED_API_KEY": "embed-secret",
    "CHRISTINA_EMBED_RPD": "2000",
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
    dense_env = ENV | DENSE_ENV
    dense = Settings.from_env(dense_env)
    assert settings().config_version("consult") != dense.config_version("consult")
    # ingest never reads the retriever, so its config_version is untouched by the switch.
    assert settings().config_version("ingest") == dense.config_version("ingest")


def test_dense_retriever_requires_every_embed_field():
    dense_env = ENV | {"CHRISTINA_RETRIEVER": "dense"}
    with pytest.raises(ValueError, match="CHRISTINA_EMBED_MODEL"):
        Settings.from_env(dense_env)


def test_dense_retriever_with_every_embed_field_boots():
    dense_env = ENV | DENSE_ENV
    s = Settings.from_env(dense_env)
    assert s.retriever == "dense"
    assert s.embed_api_key.get_secret_value() == "embed-secret"


def test_an_unknown_retriever_is_refused():
    with pytest.raises(ValueError, match="retriever"):
        settings(CHRISTINA_RETRIEVER="vec")


# --- D183: the hybrid retriever's two fields ------------------------------------------------------

HYBRID_ENV = DENSE_ENV | {"CHRISTINA_RETRIEVER": "hybrid", "CHRISTINA_RRF_K": "30", "CHRISTINA_HYBRID_POOL": "10"}


def test_rrf_k_and_hybrid_pool_are_consult_answer_affecting():
    for name in ("rrf_k", "hybrid_pool"):
        assert name in ANSWER_AFFECTING_CONSULT
        assert name not in ANSWER_AFFECTING_INGEST | OPERATIONAL


@pytest.mark.parametrize("name", ["CHRISTINA_RRF_K", "CHRISTINA_HYBRID_POOL", "CHRISTINA_EMBED_MODEL"])
def test_hybrid_requires_rrf_k_pool_and_embed_fields(name):
    with pytest.raises(ValueError, match=name):
        Settings.from_env({k: v for k, v in (ENV | HYBRID_ENV).items() if k != name})


def test_hybrid_with_every_field_boots_and_fts5_and_dense_need_neither():
    s = Settings.from_env(ENV | HYBRID_ENV)
    assert (s.retriever, s.rrf_k, s.hybrid_pool) == ("hybrid", 30, 10)
    assert settings().rrf_k is None
    assert Settings.from_env(ENV | DENSE_ENV).hybrid_pool is None


def test_a_hybrid_settings_built_directly_refuses_a_missing_rrf_k():
    s = Settings.from_env(ENV | HYBRID_ENV)
    with pytest.raises(ValueError, match="rrf_k"):
        Settings.model_validate(s.model_dump() | {"rrf_k": None})


@pytest.mark.parametrize(("name", "value"), [("CHRISTINA_RRF_K", "60"), ("CHRISTINA_HYBRID_POOL", "30")])
def test_consult_config_version_moves_with_rrf_k_and_hybrid_pool(name, value):
    base = Settings.from_env(ENV | HYBRID_ENV)
    moved = Settings.from_env(ENV | HYBRID_ENV | {name: value})
    assert moved.config_version("consult") != base.config_version("consult")
    assert moved.config_version("ingest") == base.config_version("ingest")
    assert base.config_version("consult") != Settings.from_env(ENV | DENSE_ENV).config_version("consult")


# --- D176: rpd per scope and the process ceiling, all OPERATIONAL, all required -------------------

D176_FIELDS = ("rpd_cheap", "rpd_deep", "embed_rpd", "decide_rpd", "process_max_usd")


def test_the_five_d176_fields_are_present_and_operational():
    for name in D176_FIELDS:
        assert name in Settings.model_fields
        assert name in OPERATIONAL
        assert name not in ANSWER_AFFECTING_INGEST | ANSWER_AFFECTING_CONSULT


@pytest.mark.parametrize(
    "name", ["CHRISTINA_RPD_CHEAP", "CHRISTINA_RPD_DEEP", "CHRISTINA_DECIDE_RPD", "CHRISTINA_PROCESS_MAX_USD"],
)
def test_from_env_names_a_missing_d176_variable(name):
    with pytest.raises(ValueError, match=name):
        Settings.from_env({k: v for k, v in ENV.items() if k != name})


def test_embed_rpd_is_required_only_when_dense():
    assert settings().embed_rpd is None
    with pytest.raises(ValueError, match="CHRISTINA_EMBED_RPD"):
        Settings.from_env(ENV | {k: v for k, v in DENSE_ENV.items() if k != "CHRISTINA_EMBED_RPD"})
    assert Settings.from_env(ENV | DENSE_ENV).embed_rpd == 2000


@pytest.mark.parametrize("graph", ["ingest", "consult"])
def test_config_version_is_unmoved_by_the_d176_values(graph):
    """Stamps: all five are OPERATIONAL, so no value of them splits a metric."""
    moved = settings(
        CHRISTINA_RPD_CHEAP="10000", CHRISTINA_RPD_DEEP="10000", CHRISTINA_DECIDE_RPD="1",
        CHRISTINA_PROCESS_MAX_USD="1.25",
    )
    assert moved.config_version(graph) == settings().config_version(graph)
    dense = Settings.from_env(ENV | DENSE_ENV)
    assert Settings.from_env(ENV | DENSE_ENV | {"CHRISTINA_EMBED_RPD": "5"}).config_version(graph) == dense.config_version(graph)


# --- D200: no provider-side tool from config ------------------------------------------------------

@pytest.mark.parametrize("name", ["CHRISTINA_TIER_CHEAP_MODEL", "CHRISTINA_TIER_DEEP_MODEL"])
def test_an_online_tier_slug_is_refused(name):
    with pytest.raises(ValueError, match=":online"):
        settings(**{name: "anthropic/claude-sonnet-5:online"})


def test_an_online_embed_slug_is_refused():
    with pytest.raises(ValueError, match=":online"):
        Settings.from_env(ENV | DENSE_ENV | {"CHRISTINA_EMBED_MODEL": "qwen/qwen3-embedding-8b:online"})


@pytest.mark.parametrize("name", ["CHRISTINA_PROVIDER_ROUTING", "CHRISTINA_EMBED_ROUTING"])
def test_a_routing_key_outside_the_allowed_set_is_refused(name):
    routing = '{"order": ["deepinfra"], "zdr": true, "plugins": [{"id": "web"}]}'
    with pytest.raises(ValueError, match="plugins"):
        Settings.from_env(ENV | DENSE_ENV | {name: routing})


def test_every_allowed_routing_key_is_accepted():
    routing = '{"order": ["a"], "allow_fallbacks": false, "zdr": true, "only": ["a"]}'
    assert settings(CHRISTINA_PROVIDER_ROUTING=routing).provider_routing == routing


# --- D177: the hub role -----------------------------------------------------------------------------

def test_hub_role_is_operational_required_and_closed():
    assert "hub_role" in OPERATIONAL
    assert "hub_role" not in ANSWER_AFFECTING_INGEST | ANSWER_AFFECTING_CONSULT
    with pytest.raises(ValueError, match="CHRISTINA_HUB_ROLE"):
        Settings.from_env({k: v for k, v in ENV.items() if k != "CHRISTINA_HUB_ROLE"})
    with pytest.raises(ValueError):
        settings(CHRISTINA_HUB_ROLE="prod")
    assert settings(CHRISTINA_HUB_ROLE="main").config_version("ingest") == settings().config_version("ingest")


# --- D185: the screen settings, unconditionally required --------------------------------------------

SCREEN_ANSWER_AFFECTING = ("screen_model", "screen_base_url", "screen_routing", "look_at", "hold_at")


def test_the_six_screen_fields_are_classified():
    for name in SCREEN_ANSWER_AFFECTING:
        assert name in ANSWER_AFFECTING_INGEST
        assert name not in OPERATIONAL
    assert "screen_api_key" in OPERATIONAL
    assert "screen_api_key" not in ANSWER_AFFECTING_INGEST | ANSWER_AFFECTING_CONSULT


@pytest.mark.parametrize(
    "name",
    ["CHRISTINA_SCREEN_MODEL", "CHRISTINA_SCREEN_BASE_URL", "CHRISTINA_SCREEN_ROUTING",
     "CHRISTINA_SCREEN_API_KEY", "CHRISTINA_LOOK_AT", "CHRISTINA_HOLD_AT"],
)
def test_from_env_names_a_missing_screen_variable(name):
    with pytest.raises(ValueError, match=name):
        Settings.from_env({k: v for k, v in ENV.items() if k != name})


def test_ingest_config_version_moves_with_look_at_and_not_with_the_screen_key():
    base = settings().config_version("ingest")
    assert settings(CHRISTINA_LOOK_AT="0.2").config_version("ingest") != base
    assert settings(CHRISTINA_SCREEN_API_KEY="other").config_version("ingest") == base


def test_the_screen_key_is_not_in_repr():
    assert "screen-secret" not in repr(settings())


def test_an_online_screen_slug_and_an_unknown_screen_routing_key_are_refused():
    with pytest.raises(ValueError, match=":online"):
        settings(CHRISTINA_SCREEN_MODEL="typesafe/jev-1.13:online")
    with pytest.raises(ValueError, match="plugins"):
        settings(CHRISTINA_SCREEN_ROUTING='{"zdr": true, "plugins": []}')


# --- D211: the default consult mode (9j-b) --------------------------------------------------------

def test_consult_mode_is_consult_answer_affecting():
    assert "consult_mode" in ANSWER_AFFECTING_CONSULT
    assert "consult_mode" not in ANSWER_AFFECTING_INGEST | OPERATIONAL


@pytest.mark.parametrize("name", ["thorough", "fast", "high", ""])
def test_an_unshipped_consult_mode_is_refused(name):
    with pytest.raises(ValueError, match="consult_mode"):
        settings(CHRISTINA_CONSULT_MODE=name)


def test_consult_mode_is_required():
    with pytest.raises(ValueError, match="CHRISTINA_CONSULT_MODE"):
        Settings.from_env({k: v for k, v in ENV.items() if k != "CHRISTINA_CONSULT_MODE"})


def test_a_low_default_requires_the_embed_fields_even_at_fts5():
    with pytest.raises(ValueError, match="CHRISTINA_EMBED_MODEL"):
        settings(CHRISTINA_CONSULT_MODE="low")
    s = Settings.from_env(ENV | DENSE_ENV | {"CHRISTINA_RETRIEVER": "fts5", "CHRISTINA_CONSULT_MODE": "low"})
    assert (s.retriever, s.consult_mode) == ("fts5", "low")


def test_config_version_moves_with_consult_mode():
    low = Settings.from_env(ENV | DENSE_ENV | {"CHRISTINA_RETRIEVER": "fts5", "CHRISTINA_CONSULT_MODE": "low"})
    medium = Settings.from_env(ENV | DENSE_ENV | {"CHRISTINA_RETRIEVER": "fts5"})
    assert low.config_version("consult") != medium.config_version("consult")
    assert low.config_version("ingest") == medium.config_version("ingest")


def test_each_shipped_mode_equals_the_9k_column_it_was_ruled_from():
    """Build-order guard (P9-F9, index Q4): graph, retriever and ceilings of each `MODES` row against
    the batch parent's column record. `serve` sources `env.baseten.example.sh` (D211 G5)."""
    import json
    from pathlib import Path

    from eval.p8_run import parse_env_file
    from src.settings import MODES

    root = Path(__file__).resolve().parents[1]
    record = json.loads((root / "test" / "fixtures" / "p9_grid_columns.json").read_text(encoding="utf-8"))
    assert record["grid"]["parent_run_id"] == "484ed04f65474ff884d937415dd3c203"
    assert record["d216_follow_up"]["parent_run_id"] == "c1f87df3f4614303ad40d5ef4c8024d0"
    ruled = {
        "low": record["grid"]["column_config"]["p9-plan-dense"],
        "medium": record["d216_follow_up"]["column_config"]["p9-loop-fts5-raised"],
    }
    assert set(ruled) == set(MODES)
    shipped = Settings.from_env(ENV | parse_env_file(root / "env.baseten.example.sh") | {"CHRISTINA_API_KEY": "k"})
    assert shipped.consult_mode == "medium"
    from src.mcp.consult import consult_budget

    for mode, column in ruled.items():
        row = MODES[mode]
        assert (row["plan_driven"], row["retriever"]) == (column["plan_driven"], column["retriever"])
        assert (shipped.rrf_k, shipped.hybrid_pool) == (column["rrf_k"], column["hybrid_pool"]) == (None, None)
        budget = consult_budget(shipped, mode)
        assert (budget.max_steps, budget.max_tokens, budget.max_wall_s) == (
            column["consult_max_steps"], column["consult_max_tokens"], column["consult_max_wall_s"],
        ), mode
        assert shipped.consult_max_usd == column["consult_max_usd"]
        assert budget.max_usd == float(column["consult_max_usd"])


@pytest.mark.parametrize("name", ["CHRISTINA_CONSULT_MAX_TOKENS_LOW", "CHRISTINA_CONSULT_MAX_WALL_S_LOW"])
def test_lows_ceilings_are_required_and_operational(name):
    """P9-F9 ruling 2026-10-02: `low` is a `MODES` row, so its pair is required, never defaulted."""
    with pytest.raises(ValueError, match=name):
        Settings.from_env({k: v for k, v in ENV.items() if k != name})
    assert name.removeprefix("CHRISTINA_").lower() in OPERATIONAL


# --- D198, D204, D208: paper lookup --------------------------------------------------------------------

LOOKUP_ON = {"CHRISTINA_PAPER_LOOKUP": "on", "CHRISTINA_LOOKUP_RPD_OPENALEX": "100", "CHRISTINA_LOOKUP_RPD_ARXIV": "200"}


def test_lookup_fields_are_classified():
    answer = {"paper_lookup", "consult_max_lookups", "lookup_results_per_query", "lookup_engine"}
    assert answer <= ANSWER_AFFECTING_CONSULT and not answer & ANSWER_AFFECTING_INGEST
    assert {"lookup_rpd_openalex", "lookup_rpd_arxiv"} <= OPERATIONAL


@pytest.mark.parametrize("name", [
    "CHRISTINA_PAPER_LOOKUP", "CHRISTINA_CONSULT_MAX_LOOKUPS", "CHRISTINA_LOOKUP_RESULTS_PER_QUERY",
    "CHRISTINA_LOOKUP_ENGINE",
])
def test_lookup_answer_fields_are_required(name):
    with pytest.raises(ValueError, match=name):
        Settings.from_env({k: v for k, v in ENV.items() if k != name})


@pytest.mark.parametrize(("name", "value"), [("CHRISTINA_PAPER_LOOKUP", "yes"), ("CHRISTINA_LOOKUP_ENGINE", "semantic")])
def test_lookup_literals_are_validated(name, value):
    with pytest.raises(ValueError):
        settings(**{name: value})


@pytest.mark.parametrize("name", ["CHRISTINA_LOOKUP_RPD_OPENALEX", "CHRISTINA_LOOKUP_RPD_ARXIV"])
def test_both_rpd_fields_are_required_iff_lookup_is_on(name):
    off = settings()
    assert (off.paper_lookup, off.lookup_rpd_openalex, off.lookup_rpd_arxiv) == ("off", None, None)
    with pytest.raises(ValueError, match=name):
        Settings.from_env({k: v for k, v in (ENV | LOOKUP_ON).items() if k != name})
    on = Settings.from_env(ENV | LOOKUP_ON)
    assert (on.lookup_rpd_openalex, on.lookup_rpd_arxiv) == (100, 200)
    with pytest.raises(ValueError, match="D208"):
        Settings.model_validate(on.model_dump() | {name.removeprefix("CHRISTINA_").lower(): None})


def test_lookup_engine_moves_the_consult_config_version_and_rpd_does_not():
    base = Settings.from_env(ENV | LOOKUP_ON)
    assert settings(**LOOKUP_ON, CHRISTINA_LOOKUP_ENGINE="arxiv").config_version("consult") != base.config_version("consult")
    assert settings(**(LOOKUP_ON | {"CHRISTINA_LOOKUP_RPD_OPENALEX": "7"})).config_version("consult") == base.config_version("consult")
    assert settings(CHRISTINA_LOOKUP_ENGINE="arxiv").config_version("ingest") == settings().config_version("ingest")
