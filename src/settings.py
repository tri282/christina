"""Runtime configuration, and the answer-affecting split `config_version` is hashed from.

Every field is in exactly one of ANSWER_AFFECTING or OPERATIONAL, asserted by a test (D11). That
catches the failure a versioned-config facade would exist to prevent - a knob added later and never
classified - without building the facade. A plain pydantic BaseModel with from_env(); no
pydantic-settings dependency (D17). See docs/04-data-model.md §III.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator

from src.ingest.consolidate_rules import CONSOLIDATION_RULES_VERSION

#: Required only when `CHRISTINA_RETRIEVER` or the default mode binds a non-fts5 retriever (D183, D211): a keyless FTS5
#: `Settings` still boots with none of these set. `embed_rpd` joins them (P9 Gap ruling 2).
EMBED_FIELDS = frozenset({"embed_model", "embed_base_url", "embed_routing", "embed_api_key", "embed_rpd"})
#: Required only when `CHRISTINA_RETRIEVER=hybrid` (D183).
HYBRID_FIELDS = frozenset({"rrf_k", "hybrid_pool"})
#: Required only when `CHRISTINA_PAPER_LOOKUP=on` (D208, P9 Gap ruling 2).
LOOKUP_FIELDS = frozenset({"lookup_rpd_openalex", "lookup_rpd_arxiv"})



class ModeRow(TypedDict):
    plan_driven: bool
    retriever: Literal["fts5", "dense", "hybrid"]
    #: Which token/wall pair bounds the mode: the shared `consult_max_*` or the `_low` pair.
    ceilings: Literal["shared", "low"]


#: The consult modes shipped by the P9-F9 ruling (D211); `ConsultMode` and these keys are one set.
ConsultMode = Literal["low", "medium"]
#: The only map from a caller's mode to a graph, a retriever and its ceilings (D182, D211). Each
#: mode runs at the ceilings of the 9k column it was ruled from (P9-F9).
MODES: dict[str, ModeRow] = {
    "low": {"plan_driven": True, "retriever": "dense", "ceilings": "low"},
    "medium": {"plan_driven": False, "retriever": "fts5", "ceilings": "shared"},
}

#: D200: no provider-side tool may be switched on from config.
ROUTING_KEYS = frozenset({"order", "allow_fallbacks", "zdr", "only"})

#: Fields both graphs' answers depend on (D111): provider, tier models and their authority roles,
#: base url, temperature, reasoning effort. Appear in both ANSWER_AFFECTING_INGEST and
#: ANSWER_AFFECTING_CONSULT.
_ANSWER_AFFECTING_SHARED = frozenset(
    {
        "provider",
        "tier_cheap_model",
        "tier_deep_model",
        #: P4pre-F3..F5: the same instruction as `system`, `developer` or folded moves extraction.
        "tier_cheap_authority_role",
        "tier_deep_authority_role",
        "provider_base_url",
        "temperature",
        #: D75: unset means "send nothing", byte-identical to the pre-D75 request. low|medium|high
        #: is the pre-registered fallback arm if D77 fails on gpt-oss-120b at unset.
        "reasoning_effort",
        #: D161: '' = send nothing, byte-identical to a non-routed request.
        "provider_routing",
    }
)

#: Knobs that can change an ingest answer. Hashed into prompt_set_version("ingest")'s sibling
#: config_version("ingest") and stamped on every ingest/consolidate run (D111). Unchanged from the
#: pre-P3 ANSWER_AFFECTING set, so every existing ingest row's stamp stays comparable.
ANSWER_AFFECTING_INGEST = _ANSWER_AFFECTING_SHARED | frozenset(
    {
        "max_output_tokens",
        "section_char_floor",
        "section_char_ceiling",
        "retriever_limit",
        "consolidation_rules_version",
        #: The `digest`/`merge` calls' own output ceiling - separate from `max_output_tokens`
        #: (extract's), because a per-paper cluster listing is a different shape of call.
        "consolidate_max_output_tokens",
        #: D185: the screen decides what consults can see (held papers are excluded, D187).
        "screen_model",
        "screen_base_url",
        "screen_routing",
        "look_at",
        "hold_at",
    }
)

#: Knobs that can change a consult answer. Stamped as config_version("consult") on every consult run
#: (D111). The sub-question cap is a hard truncation in code (docs/08-consult.md §II), so a change to it
#: changes what a consult can even attempt. `max_output_tokens`/`consolidate_max_output_tokens` are
#: reused from the ingest set (plan/worker/judge and synthesize's own output ceilings respectively):
#: the consult graph reads both, so both are answer-affecting here too.
ANSWER_AFFECTING_CONSULT = _ANSWER_AFFECTING_SHARED | frozenset(
    {
        "consult_subquestion_cap",
        #: P8-D2: the plan-driven arm's per-sub-question query cap, a hard truncation in code
        #: (`src.consult.nodes.retrieve`), same rule as `consult_subquestion_cap`.
        "consult_plan_query_cap",
        "consult_loop_n",
        "consult_worker_max_turns",
        "consult_max_proposals",
        "max_output_tokens",
        "consolidate_max_output_tokens",
        #: P8-D4, D155: consult-only, the arm `ask_hub` binds its retriever from. `embed_*` are
        #: required only when this is 'dense' (index Gap 2); `serve` never reads this field.
        "retriever",
        "embed_model",
        "embed_base_url",
        #: The pinned OpenRouter -> DeepInfra route (D169, the P6-F13 pin), JSON object string.
        "embed_routing",
        #: D183: the hybrid retriever's RRF constant and per-half candidate pool.
        "rrf_k",
        "hybrid_pool",
        #: D182, D211: the default mode an `ask_hub` call without `mode` resolves to.
        "consult_mode",
        #: D198, D204: what `pick` can see.
        "paper_lookup",
        "consult_max_lookups",
        "lookup_results_per_query",
        "lookup_engine",
    }
)

#: Knobs that cannot change either graph's answer. Excluded from both config_version()s so an
#: operational change never splits a metric. Budget ceilings and the consult fan-out bound are here
#: (D108): a ceiling is stamped by its effect (a trip, `partial`), never by its value.
OPERATIONAL = frozenset(
    {
        "hub_path",
        "hub_role",
        "checkpoint_path",
        "busy_timeout_ms",
        "api_key",
        "user_agent",
        "log_level",
        "rate_card_path",
        "fanout_limit",
        "consult_fanout_limit",
        "consult_max_steps",
        "consult_max_wall_s",
        "consult_max_tokens",
        "consult_max_usd",
        "consult_max_tokens_low",
        "consult_max_wall_s_low",
        "ingest_max_steps",
        "ingest_max_wall_s",
        "ingest_max_tokens",
        "ingest_max_usd",
        #: Credential only; which retriever/model it authenticates is answer-affecting, not this.
        "embed_api_key",
        #: D176: rate and the process spend ceiling, per process.
        "rpd_cheap",
        "rpd_deep",
        "embed_rpd",
        "decide_rpd",
        "process_max_usd",
        "screen_api_key",
        "lookup_rpd_openalex",
        "lookup_rpd_arxiv",
    }
)


class Settings(BaseModel):
    """Answer-affecting fields first, operational second; the split is the point of the class."""

    model_config = {"frozen": True}

    provider: str
    tier_cheap_model: str
    tier_deep_model: str
    #: The wire role each tier's instruction turn is sent in (P4pre-F5). No default: a model swap
    #: must restate it.
    tier_cheap_authority_role: Literal["system", "developer", "user"]
    tier_deep_authority_role: Literal["system", "developer", "user"]
    provider_base_url: str
    temperature: float
    max_output_tokens: int
    section_char_floor: int
    section_char_ceiling: int
    retriever_limit: int
    #: Must equal the code's `CONSOLIDATION_RULES_VERSION`, which stamps every finding: an env value
    #: that disagrees would put one rule set in `config_version` and another on the rows (D46, D50).
    consolidation_rules_version: str
    consolidate_max_output_tokens: int
    #: '' | 'low' | 'medium' | 'high'. Empty means the adapter sends no `reasoning_effort` field.
    reasoning_effort: str
    #: D161: '' | a JSON object string (OpenRouter's `provider` routing object). '' sends nothing.
    provider_routing: str

    #: Which arm `ask_hub` binds (D155, D183). `embed_*` below are required only when this is not
    #: 'fts5', `rrf_k`/`hybrid_pool` only when it is 'hybrid' - `from_env` enforces both
    #: conditionally so a keyless `Settings` (no embed key) still boots when the answer stays FTS5.
    retriever: Literal["fts5", "dense", "hybrid"]
    embed_model: str | None = None
    embed_base_url: str | None = None
    #: The pinned OpenRouter -> DeepInfra route (D169, the P6-F13 pin), a JSON object string.
    embed_routing: str | None = None
    embed_api_key: SecretStr | None = Field(default=None, repr=False)
    embed_rpd: int | None = None
    rrf_k: int | None = None
    hybrid_pool: int | None = None
    #: D211: the mode `ask_hub` resolves when the caller sends none.
    consult_mode: ConsultMode
    #: D198: `off` binds no lookup client. `consult_max_lookups` is a hard truncation in code.
    paper_lookup: Literal["on", "off"]
    consult_max_lookups: int
    lookup_results_per_query: int
    #: D204: the free-text search engine; arXiv answers on an OpenAlex transport or quota failure.
    lookup_engine: Literal["openalex", "arxiv"]

    hub_path: str
    #: D177: `open_hub` refuses a file not tagged with this role. No default.
    hub_role: Literal["main", "dev"]
    #: The LangGraph checkpointer's own file, separate from `hub.db` (docs/04-data-model.md §IV.3).
    checkpoint_path: str
    busy_timeout_ms: int
    api_key: SecretStr = Field(repr=False)
    user_agent: str
    log_level: str
    rate_card_path: str
    #: Section-extraction concurrency bound (asyncio.Semaphore limit). No default, by the same rule
    #: as the rate-limit and budget ceilings: every caller states its own.
    fanout_limit: int

    #: The plan node's sub-question cap: a hard truncation in code, not a prompt request
    #: (docs/08-consult.md §II). No default (values in `env.baseten.example.sh`, annotated there).
    consult_subquestion_cap: int
    #: The plan-driven arm's per-sub-question query cap (P8-D2): `retrieve` truncates
    #: `sub_question.queries` to this many, in code, same rule as `consult_subquestion_cap`.
    consult_plan_query_cap: int
    #: The per-worker-trajectory repeat-memo threshold, `decide()` step 4 (docs/03-security-model.md §II).
    consult_loop_n: int
    #: The worker tool loop's turn bound (D114), the second terminator beside `consult_loop_n`:
    #: `loop_n` ends a worker that repeats itself, this ends one that neither repeats nor stops.
    consult_worker_max_turns: int
    #: `propose`'s cap on proposals per consult (docs/08-consult.md §V).
    consult_max_proposals: int
    #: Worker fan-out concurrency bound (OPERATIONAL: it bounds *how* the answer is computed, not
    #: what it says).
    consult_fanout_limit: int

    #: The four consult ceilings (D108, operator 2026-09-24): consult_max_steps=72,
    #: consult_max_wall_s=180, consult_max_tokens=120000, consult_max_usd=0.05, per consult run;
    #: wall and tokens re-ruled 360 / 240000 by D216 (P9-F9).
    consult_max_steps: int
    consult_max_wall_s: float
    consult_max_tokens: int
    #: '' means None (D108's convention): no dollar ceiling, only steps/wall/tokens gate.
    consult_max_usd: str
    #: `low`'s own token/wall pair (P9-F9: its measured 9k column); steps and USD stay shared.
    consult_max_tokens_low: int
    consult_max_wall_s_low: float
    #: The spawned ingest's own ceilings, per paper (D108, operator 2026-09-24): ingest_max_steps=65,
    #: ingest_max_wall_s=1000, ingest_max_tokens=225000, ingest_max_usd=0.06.
    ingest_max_steps: int
    ingest_max_wall_s: float
    ingest_max_tokens: int
    ingest_max_usd: str

    #: D176: requests/day per quota scope and this process's `usd_notional` ceiling. No default:
    #: each process states its own (values in the env example files).
    rpd_cheap: int
    rpd_deep: int
    decide_rpd: int
    process_max_usd: float
    #: D208: requests/day per lookup host, required iff `paper_lookup=on`.
    lookup_rpd_openalex: int | None = None
    lookup_rpd_arxiv: int | None = None

    #: D185: the ingest `screen` node's Jev binding and D186's routing edges, all required on
    #: every process (an `approve` shell must not spawn ingests that die at `from_env`).
    screen_model: str
    screen_base_url: str
    #: The ZDR pin (`P8-F18`), a JSON object string.
    screen_routing: str
    screen_api_key: SecretStr = Field(repr=False)
    look_at: float
    hold_at: float

    @field_validator("consult_max_usd", "ingest_max_usd")
    @classmethod
    def _max_usd_empty_or_float(cls, value: str) -> str:
        if value != "":
            float(value)  # raises ValueError on anything that is not '' or a number (D108)
        return value

    @field_validator("tier_cheap_model", "tier_deep_model", "embed_model", "screen_model")
    @classmethod
    def _no_online_slug(cls, value: str | None) -> str | None:
        if value is not None and value.endswith(":online"):
            raise ValueError(f"{value!r}: an ':online' slug switches on a provider-side tool (D200)")
        return value

    @field_validator("provider_routing", "embed_routing", "screen_routing")
    @classmethod
    def _routing_keys_known(cls, value: str | None) -> str | None:
        if value:
            routing = json.loads(value)
            if not isinstance(routing, dict):
                raise ValueError("routing must be a JSON object")
            unknown = set(routing) - ROUTING_KEYS
            if unknown:
                raise ValueError(f"routing keys {sorted(unknown)} are outside {sorted(ROUTING_KEYS)} (D200)")
        return value

    @field_validator("reasoning_effort")
    @classmethod
    def _reasoning_effort_known(cls, value: str) -> str:
        if value not in {"", "low", "medium", "high"}:
            raise ValueError(f"reasoning_effort must be '', 'low', 'medium' or 'high', got {value!r}")
        return value

    @field_validator("consolidation_rules_version")
    @classmethod
    def _rules_version_matches_code(cls, value: str) -> str:
        if value != CONSOLIDATION_RULES_VERSION:
            raise ValueError(f"consolidation rules are {CONSOLIDATION_RULES_VERSION!r} in code, env says {value!r}")
        return value

    @model_validator(mode="after")
    def _retriever_requires_its_settings(self) -> Settings:
        for label, bound in (("retriever", self.retriever), ("consult_mode", MODES[self.consult_mode]["retriever"])):
            if bound != "fts5":
                required = EMBED_FIELDS | (HYBRID_FIELDS if bound == "hybrid" else frozenset())
                missing = [n for n in sorted(required) if getattr(self, n) is None]
                if missing:
                    raise ValueError(f"{label} binds {bound}, which requires {', '.join(missing)} (D183, D211)")
        return self

    @model_validator(mode="after")
    def _lookup_requires_its_rpd(self) -> Settings:
        missing = [n for n in sorted(LOOKUP_FIELDS) if getattr(self, n) is None]
        if self.paper_lookup == "on" and missing:
            raise ValueError(f"paper_lookup=on requires {', '.join(missing)} (D208)")
        return self

    @classmethod
    def missing_env(cls, source: Mapping[str, str]) -> list[str]:
        """The env names `from_env` requires and `source` lacks; `readiness` reports the same list."""
        mode = MODES.get(source.get(_env_name("consult_mode"), ""))
        bound = {source.get(_env_name("retriever")), mode["retriever"] if mode else None}
        optional = (frozenset() if "hybrid" in bound else HYBRID_FIELDS) | (
            frozenset() if bound & {"dense", "hybrid"} else EMBED_FIELDS
        ) | (frozenset() if source.get(_env_name("paper_lookup")) == "on" else LOOKUP_FIELDS)
        return [_env_name(n) for n in cls.model_fields if n not in optional and _env_name(n) not in source]

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        """Build from the environment. Every value is required, except `embed_*` (index Gap 2),
        required only when `CHRISTINA_RETRIEVER` or the default mode's row binds a non-FTS5
        retriever, `rrf_k`/`hybrid_pool` (D183), required only when either binds `hybrid`
        (D211), and the lookup rpd pair, required only when `paper_lookup=on` (D208) - so a keyless
        `serve` boot, and every FTS5-only environment, stay unaffected."""
        source = os.environ if env is None else env
        missing = cls.missing_env(source)
        if missing:
            raise ValueError(f"missing environment variables: {', '.join(missing)}")
        # Optional fields are still read when present: a per-call `mode` may bind them (D211).
        return cls.model_validate({n: source[_env_name(n)] for n in cls.model_fields if _env_name(n) in source})

    def answer_affecting(self, graph: str) -> dict[str, Any]:
        fields = ANSWER_AFFECTING_INGEST if graph == "ingest" else ANSWER_AFFECTING_CONSULT
        return {name: getattr(self, name) for name in sorted(fields)}

    def config_version(self, graph: str, **arm: Any) -> str:
        """A stable hash over `graph`'s answer-affecting fields only (D111), plus any eval-arm flag
        that changes the graph itself (`single_pass=True`); with no `arm` the id is unchanged.

        Sorted keys and a separator-fixed dump, so the id moves only when a value moves.
        """
        payload = json.dumps(self.answer_affecting(graph) | arm, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def consult_budget_usd(self) -> float | None:
        return None if self.consult_max_usd == "" else float(self.consult_max_usd)

    def ingest_spawn_budget_usd(self) -> float | None:
        return None if self.ingest_max_usd == "" else float(self.ingest_max_usd)


def _env_name(field: str) -> str:
    return f"CHRISTINA_{field.upper()}"
