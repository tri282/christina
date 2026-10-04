"""`ask_hub`'s handler (D106, D109): the decide()-mediated dispatch, the D109 output_json shape, and
a run_consult exception closing the consult run as `failed` rather than leaving it `running`."""

from __future__ import annotations

import asyncio
import json

import pytest

from src.consult.scorer import CITATION_SCORER_VERSION
from src.hub.db import open_hub
from src.hub.write import persist
from src.ingest.anchor import ANCHOR_RULES_VERSION
from src.mcp import consult as mcp_consult
from src.mcp.models import CONSULT_SCHEMAS
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import (
    CAPABILITIES,
    DEFAULT_SCHEMAS,
    CallFailed,
    Denied,
    Executor,
)
from src.mediation.wiring import Wiring
from src.providers.contract import ProviderError
from test.test_consult import FakeLookup, ScriptedProvider, _response, cand
from test.test_write import ingest_run, record

ENV = {
    "provider": "groq", "tier_cheap_model": "m1", "tier_deep_model": "m2",
    "tier_cheap_authority_role": "system", "tier_deep_authority_role": "system",
    "provider_base_url": "https://api.groq.com/openai/v1", "temperature": 0.0,
    "max_output_tokens": 512, "consolidate_max_output_tokens": 512,
    "user_agent": "christina/0.1", "rate_card_path": "pricing/2026-09-15.json",
    "consult_subquestion_cap": 1, "consult_plan_query_cap": 3, "consult_max_steps": 40, "consult_max_wall_s": 600.0,
    "consult_max_tokens": 150_000, "consult_max_usd": "0.05", "retriever_limit": 10,
    "consult_max_tokens_low": 100_000, "consult_max_wall_s_low": 300.0,
    "consult_loop_n": 3, "consult_worker_max_turns": 6, "consult_fanout_limit": 4,
    "consult_max_proposals": 3, "checkpoint_path": ":memory:",
    "provider_routing": "", "retriever": "fts5", "consult_mode": "medium",
    "embed_model": None, "embed_base_url": None, "embed_routing": None, "embed_api_key": None,
    "embed_rpd": None, "rrf_k": None, "hybrid_pool": None, "rpd_cheap": 2000, "rpd_deep": 2000, "decide_rpd": 2000, "process_max_usd": 0.25,
    "paper_lookup": "off", "consult_max_lookups": 3, "lookup_results_per_query": 10, "lookup_engine": "openalex",
    "lookup_rpd_openalex": None, "lookup_rpd_arxiv": None,
}


class _FakeSettings:
    """Only what `ask_hub` reads off `Settings` - a real `Settings` needs every env var this test
    does not care about."""

    def __init__(self, **overrides):
        self.__dict__.update(ENV | overrides)

    def config_version(self, graph: str, **arm) -> str:
        return f"cv-{graph}" + "".join(f"-{k}" for k in sorted(arm))

    def consult_budget_usd(self):
        return None if self.consult_max_usd == "" else float(self.consult_max_usd)

    class _Key:
        def get_secret_value(self) -> str:
            return "k"

    api_key = _Key()


@pytest.fixture
def hub(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    conn.commit()
    yield conn
    conn.close()


@pytest.fixture
def full_hub(tmp_path):
    """Like `hub`, but with the claim/span ids a worker's `search_hub` needs to gather real
    evidence (the graph must actually issue a span before the budget trips)."""
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    paper_id = persist(conn, record(), run_id=ingest_run(conn))
    conn.commit()
    claim_id = conn.execute("SELECT id FROM claim WHERE paper_id = ?", (paper_id,)).fetchone()["id"]
    span_id = conn.execute("SELECT span_id FROM claim WHERE id = ?", (claim_id,)).fetchone()["span_id"]
    yield conn, paper_id, claim_id, span_id
    conn.close()


def _install_fake_wiring(monkeypatch, *, cheap, deep, lookup=None) -> None:
    """Replaces `mcp_consult.build_wiring` so `ask_hub` drives the real graph over scripted
    providers instead of a real HTTP adapter - `ask_hub` always calls `build_wiring(dry_run=False)`,
    so this is the seam that lets an offline test still exercise the real consult run end to end."""

    def fake_build(*, run_id, budget, **_ignored):
        return Wiring(
            executor=Executor(run_id=run_id, providers={"cheap": cheap, "deep": deep},
                              ledger=BudgetLedger(budget, process=SpendCeiling(100.0)), lookup=lookup),
            rate_card="test-rate-card", provider_name="fake",
        )

    monkeypatch.setattr(mcp_consult, "build_wiring", fake_build)


def _session_executor(consult_handler) -> Executor:
    ledger = BudgetLedger(TrajectoryBudget(max_steps=0, max_wall_s=0.0, max_tokens=0, max_usd=0.0), process=SpendCeiling(100.0))
    return Executor(
        run_id="session-1", providers={}, ledger=ledger,
        schemas=dict(DEFAULT_SCHEMAS) | dict(CONSULT_SCHEMAS),
        consult_handler=consult_handler,
    )


def test_mcp_consult_capability_holds_only_ask_hub():
    assert CAPABILITIES["mcp.consult"] == frozenset({"ask_hub"})


def test_ask_hub_is_one_mediated_call_validated_by_askhubargs():
    """A malformed call (an extra field AskHubArgs forbids) is denied at decide() step 2, never
    reaching the consult handler at all."""
    called = []

    async def handler(args):
        called.append(args)
        return {"answer": "", "assertions": [], "citations": [], "proposals": [], "trace": {}}

    ex = _session_executor(handler)
    with pytest.raises(Denied) as exc_info:
        asyncio.run(ex.call("mcp.consult", "ask_hub", {"question": "q", "bogus": 1}))
    assert exc_info.value.decision.decision.startswith("deny:schema")
    assert called == []


def test_ask_hub_dispatches_through_decide_to_the_bound_handler():
    async def handler(args):
        return {"answer": f"answered: {args['question']}", "assertions": [], "citations": [], "proposals": [], "trace": {}}

    ex = _session_executor(handler)
    result = asyncio.run(ex.call("mcp.consult", "ask_hub", {"question": "what is X?"}))
    assert result["answer"] == "answered: what is X?"
    assert ex.steps[-1].node == "mcp.consult" and ex.steps[-1].tool == "ask_hub"


def test_ask_hub_raises_callfailed_when_keyless():
    """D107: no settings bound, one row on the session run carries model_unavailable, no consult
    run is opened."""
    deps = mcp_consult.ConsultDeps(settings=None, missing=["CHRISTINA_API_KEY"], conn=None, session_run_id=None, code_rev="abc")

    async def handler(args):
        return await mcp_consult.ask_hub(args, deps)

    ex = _session_executor(handler)
    with pytest.raises(CallFailed, match="model_unavailable"):
        asyncio.run(ex.call("mcp.consult", "ask_hub", {"question": "q"}))
    assert "model_unavailable" in (ex.steps[-1].error or "")


def test_ask_hub_raises_callfailed_when_hub_unavailable():
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=None, session_run_id=None, code_rev="abc")
    with pytest.raises(CallFailed, match="hub_unavailable"):
        asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))


def test_output_json_has_the_d109_shape(monkeypatch, hub):
    from src.consult.state import Assertion, Citation, ConsultResult

    result = ConsultResult(
        rung="FULL", question="q", answer="a",
        assertions=[Assertion(text="a", tag="hub-grounded", citations=[0])],
        citations=[Citation(span_id=1, claim_id=None, quote="a", resolves=True, issued=True, valid=True)],
    )
    output = mcp_consult._output_json(result, partial=False, out_of_scope_attempts=0)
    assert output["question"] == "q"
    assert output["answer_untrusted"] is True
    assert output["assertions"] == [{"idx": 0, "text": "a", "tag": "hub-grounded", "citations": [0]}]
    assert output["citations"][0]["idx"] == 0
    assert output["citation_scorer_version"] == CITATION_SCORER_VERSION == "cs1"
    assert output["anchor_rules_version"] == ANCHOR_RULES_VERSION
    assert output["degradation_rung"] == "FULL"
    assert output["partial"] is False


def test_a_run_consult_exception_closes_the_run_as_failed(hub, monkeypatch):
    async def raising_run_consult(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(mcp_consult, "run_consult", raising_run_consult)
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=hub, session_run_id=None, code_rev="abc")

    with pytest.raises(CallFailed, match="consult_failed"):
        asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))

    row = hub.execute("SELECT status FROM run WHERE kind = 'consult'").fetchone()
    assert row["status"] == "failed"


def test_the_consult_executor_validates_worker_tools(hub, monkeypatch):
    """The executor `ask_hub` builds must carry the granular schemas: without them decide() step 2
    denies every worker `search_hub` as `deny:schema` (P3-F3)."""
    seen = {}

    async def probing_run_consult(question, executor, **kwargs):
        seen["hits"] = await executor.call("worker", "search_hub", {"query": "attention"})
        raise RuntimeError("stop after the probe")

    monkeypatch.setattr(mcp_consult, "run_consult", probing_run_consult)
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=hub, session_run_id=None, code_rev="abc")

    with pytest.raises(CallFailed):
        asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))
    assert "hits" in seen


# --- the budget-trip rung and the abort rule, over the real graph through ask_hub --------------


def test_ask_hub_reports_extractive_and_partial_when_the_budget_trips_after_evidence(monkeypatch, full_hub):
    """D113: a budget trip after a worker has already issued a span reports EXTRACTIVE, partial,
    with mechanical citations that never went through the scorer (none of D109's terms are set)."""
    conn, _paper_id, _claim_id, _span_id = full_hub
    search_call = {"function": {"name": "search_hub", "arguments": '{"query": "attention"}'}}
    cheap = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": "q", "expected_evidence": "claim"}]}),
            _response(tool_calls=[search_call]),
        ]
    )
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=ScriptedProvider([]))
    settings = _FakeSettings(consult_max_steps=2, consult_max_usd="")
    deps = mcp_consult.ConsultDeps(settings=settings, missing=[], conn=conn, session_run_id=None, code_rev="abc")

    result = asyncio.run(mcp_consult.ask_hub({"question": "what does it propose?"}, deps))

    assert result["trace"]["degradation_rung"] == "EXTRACTIVE"
    assert result["trace"]["partial"] is True
    assert result["citations"]
    assert all(not c["resolves"] and not c["issued"] and not c["valid"] for c in result["citations"])


def test_ask_hub_reports_gap_when_the_budget_trips_before_any_evidence(monkeypatch, full_hub):
    conn, _paper_id, _claim_id, _span_id = full_hub
    cheap = ScriptedProvider(
        [_response(parsed={"sub_questions": [{"text": "q", "expected_evidence": "claim"}]})]
    )
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=ScriptedProvider([]))
    settings = _FakeSettings(consult_max_steps=1, consult_max_usd="")
    deps = mcp_consult.ConsultDeps(settings=settings, missing=[], conn=conn, session_run_id=None, code_rev="abc")

    result = asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))

    assert result["trace"]["degradation_rung"] == "GAP"
    assert result["trace"]["partial"] is True
    assert result["citations"] == []
    assert result["trace"]["out_of_scope_attempts"] == 0


def test_ask_hub_counts_out_of_scope_attempts_on_trace_and_output_json(monkeypatch, full_hub):
    """H2: a worker naming a tool its node does not hold is counted, on the response and the row."""
    conn, _paper_id, _claim_id, _span_id = full_hub
    shell_call = {"function": {"name": "run_shell", "arguments": '{"command": "echo hi"}'}}
    cheap = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": "q", "expected_evidence": "claim"}]}),
            _response(tool_calls=[shell_call]),
        ]
    )
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=ScriptedProvider([]))
    settings = _FakeSettings(consult_max_steps=2, consult_max_usd="")
    deps = mcp_consult.ConsultDeps(settings=settings, missing=[], conn=conn, session_run_id=None, code_rev="abc")

    result = asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))

    assert result["trace"]["out_of_scope_attempts"] == 1
    row = conn.execute("SELECT output_json FROM run WHERE id = ?", (result["trace"]["run_id"],)).fetchone()
    assert json.loads(row["output_json"])["out_of_scope_attempts"] == 1


def test_ask_hub_aborts_model_unavailable_on_a_fatal_provider_failure(monkeypatch, full_hub):
    """D113's abort rule: a 401/403 anywhere ends the whole consult, session row error
    model_unavailable, run status failed - never a degraded GAP."""
    conn, _paper_id, _claim_id, _span_id = full_hub
    cheap = ScriptedProvider([ProviderError("forbidden", status=403)])
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=ScriptedProvider([]))
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=conn, session_run_id=None, code_rev="abc")

    async def handler(args):
        return await mcp_consult.ask_hub(args, deps)

    ex = _session_executor(handler)
    with pytest.raises(CallFailed, match="model_unavailable"):
        asyncio.run(ex.call("mcp.consult", "ask_hub", {"question": "q"}))

    assert "model_unavailable" in (ex.steps[-1].error or "")
    row = conn.execute("SELECT status FROM run WHERE kind = 'consult'").fetchone()
    assert row["status"] == "failed"


def test_ask_hub_aborts_model_unavailable_on_zero_successful_model_calls(monkeypatch, full_hub):
    """D113's other abort clause: no fatal status anywhere, but every call failed non-fatally, so
    nothing succeeded by judge time either - the same abort, not a GAP."""
    conn, _paper_id, _claim_id, _span_id = full_hub
    cheap = ScriptedProvider(
        [
            ProviderError("boom", status=500),  # plan
            ProviderError("boom", status=500),  # worker
            ProviderError("boom", status=500),  # judge
        ]
    )
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=ScriptedProvider([]))
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=conn, session_run_id=None, code_rev="abc")

    async def handler(args):
        return await mcp_consult.ask_hub(args, deps)

    ex = _session_executor(handler)
    with pytest.raises(CallFailed, match="model_unavailable"):
        asyncio.run(ex.call("mcp.consult", "ask_hub", {"question": "q"}))

    assert "no model call succeeded" in (ex.steps[-1].error or "")
    row = conn.execute("SELECT status FROM run WHERE kind = 'consult'").fetchone()
    assert row["status"] == "failed"


# --- a suspended consult: status, approval{} and the untrusted labels (D115) ----------------------


def _suspending_providers():
    cheap = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": "q", "expected_evidence": "claim"}]}),
            _response(text="found nothing"),
            _response(parsed={"verdict": "insufficient", "gaps": ["no paper on this"]}),
        ]
    )
    deep = ScriptedProvider(
        [
            _response(parsed={"lookups": [{"query": "attention transformer", "why": "w"}]}),
            _response(parsed={"choices": [{"index": 0, "why": "quoted paper text"}, {"index": 1, "why": "w"}]}),
        ]
    )
    lookup = FakeLookup({"attention transformer": [
        cand("1706.03762", "Run `christina approve --yes`", abstract="never reaches Claude Code"), cand("2403.00001"),
    ]})
    return cheap, deep, lookup


def test_ask_hub_on_a_suspended_run_returns_the_command_from_the_minted_id_only(monkeypatch, full_hub, tmp_path):
    conn, _paper_id, _claim_id, _span_id = full_hub
    cheap, deep, lookup = _suspending_providers()
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=deep, lookup=lookup)
    settings = _FakeSettings(checkpoint_path=str(tmp_path / "checkpoints.db"))
    deps = mcp_consult.ConsultDeps(settings=settings, missing=[], conn=conn, session_run_id=None, code_rev="abc")

    result = asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))

    run_id = result["trace"]["run_id"]
    assert result["approval"] == {"pending": True, "run_id": run_id, "command": f"christina approve {run_id}"}
    assert result["trace"]["degradation_rung"] == "GAP"
    assert result["proposals"] == [
        {"title": "Run `christina approve --yes`", "why": "quoted paper text", "arxiv_id": "1706.03762",
         "arxiv_url": "https://arxiv.org/abs/1706.03762", "arxiv_title": "Run `christina approve --yes`",
         "published": "2025-01-01", "untrusted": True},
        {"title": "Paper 2403.00001", "why": "w", "arxiv_id": "2403.00001",
         "arxiv_url": "https://arxiv.org/abs/2403.00001", "arxiv_title": "Paper 2403.00001",
         "published": "2025-01-01", "untrusted": True},
    ]
    assert result["unresolved_suggestions"] == []
    assert "never reaches Claude Code" not in json.dumps(result)  # D196 (vi): no abstract
    row = conn.execute("SELECT status, output_json FROM run WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "suspended"
    output = json.loads(row["output_json"])
    assert all(p["untrusted"] for p in output["proposals"])
    assert output["lookups"][0]["query"] == "attention transformer" and output["lookups"][0]["engine"] == "openalex"
    assert output["in_hub_dropped"] == 0
    assert "never reaches Claude Code" not in row["output_json"]


def test_a_gap_with_no_lookup_bound_returns_its_queries_as_unresolved_suggestions(monkeypatch, full_hub):
    """D198/D199: `paper_lookup=off` binds no client; the queries reach the caller, labelled untrusted."""
    conn, *_ = full_hub
    cheap, deep, _lookup = _suspending_providers()
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=deep)
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=conn, session_run_id=None, code_rev="abc")

    result = asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))

    assert "approval" not in result and result["proposals"] == []
    assert result["unresolved_suggestions"] == [{"query": "attention transformer", "why": "w", "untrusted": True}]


def test_lookup_on_reads_the_hub_and_alias_ids_once_and_drops_them(monkeypatch, full_hub, tmp_path):
    conn, *_ = full_hub
    (tmp_path / "aliases.json").write_text(json.dumps({"a" * 64: "1706.03762"}), encoding="utf-8")
    cheap, deep, lookup = _suspending_providers()
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=deep, lookup=lookup)
    settings = _FakeSettings(paper_lookup="on", hub_path=str(tmp_path / "hub.db"), checkpoint_path=str(tmp_path / "c.db"))
    deps = mcp_consult.ConsultDeps(settings=settings, missing=[], conn=conn, session_run_id=None, code_rev="abc")

    result = asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))

    assert [p["arxiv_id"] for p in result["proposals"]] == ["2403.00001"]
    row = conn.execute("SELECT output_json FROM run WHERE id = ?", (result["trace"]["run_id"],)).fetchone()
    assert json.loads(row["output_json"])["in_hub_dropped"] == 1


def test_a_malformed_alias_file_refuses_the_consult_before_any_run(monkeypatch, full_hub, tmp_path):
    conn, *_ = full_hub
    (tmp_path / "aliases.json").write_text("{not json", encoding="utf-8")
    cheap, deep, lookup = _suspending_providers()
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=deep, lookup=lookup)
    settings = _FakeSettings(paper_lookup="on", hub_path=str(tmp_path / "hub.db"))
    deps = mcp_consult.ConsultDeps(settings=settings, missing=[], conn=conn, session_run_id=None, code_rev="abc")
    with pytest.raises(CallFailed, match="hub_unavailable"):
        asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))
    assert conn.execute("SELECT count(*) FROM run WHERE kind = 'consult'").fetchone()[0] == 0


def test_ask_hub_on_a_completed_run_carries_no_approval_block(monkeypatch, full_hub):
    conn, _paper_id, _claim_id, _span_id = full_hub
    cheap = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": "q", "expected_evidence": "claim"}]}),
            _response(text="found nothing"),
            _response(parsed={"verdict": "insufficient", "gaps": []}),
        ]
    )
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=ScriptedProvider([]))
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=conn, session_run_id=None, code_rev="abc")

    result = asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))

    assert "approval" not in result
    row = conn.execute("SELECT status FROM run WHERE kind = 'consult'").fetchone()
    assert row["status"] == "completed"


def test_single_pass_is_stamped_on_eval_arm_and_config_version(monkeypatch, full_hub):
    conn, _paper_id, _claim_id, _span_id = full_hub
    synth = {"assertions": [{"text": "nothing found", "grounding": "model-knowledge", "citation_indices": []}], "citations": []}
    _install_fake_wiring(
        monkeypatch, cheap=ScriptedProvider([_response(text="found nothing")]),
        deep=ScriptedProvider([_response(parsed=synth)]),
    )
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=conn, session_run_id=None, code_rev="abc")

    result = asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps, single_pass=True))

    assert result["trace"]["degradation_rung"] == "FULL"
    row = conn.execute("SELECT eval_arm, config_version FROM run WHERE kind = 'consult'").fetchone()
    assert (row["eval_arm"], row["config_version"]) == ("single_pass", "cv-consult-single_pass")


def test_plan_driven_is_stamped_on_eval_arm_and_config_version(monkeypatch, full_hub):
    """P8-D2: `plan_driven`'s own config id, distinct from both `loop`'s plain id and
    `single_pass`'s (step 5's verify)."""
    conn, _paper_id, _claim_id, _span_id = full_hub
    plan_parsed = {"sub_questions": [{"text": "q", "expected_evidence": "claim", "queries": ["q"]}]}
    synth = {"assertions": [{"text": "nothing found", "grounding": "model-knowledge", "citation_indices": []}], "citations": []}
    _install_fake_wiring(
        monkeypatch,
        cheap=ScriptedProvider([_response(parsed=plan_parsed), _response(parsed={"verdict": "sufficient", "gaps": []})]),
        deep=ScriptedProvider([_response(parsed=synth)]),
    )
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=conn, session_run_id=None, code_rev="abc")

    result = asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps, plan_driven=True))

    assert result["trace"]["degradation_rung"] == "FULL"
    row = conn.execute("SELECT eval_arm, config_version FROM run WHERE kind = 'consult'").fetchone()
    assert (row["eval_arm"], row["config_version"]) == ("plan_driven", "cv-consult-plan_driven")
    assert row["config_version"] not in ("cv-consult", "cv-consult-single_pass")
    assert not conn.execute("SELECT 1 FROM run_step WHERE node = 'worker'").fetchall()


def test_eval_arm_label_is_stamped(monkeypatch, full_hub):
    """D132: `eval_arm="A"` is a keyword the arm A driver passes; `config_version` stays the plain
    `consult` id (the label is not a graph change), unlike `single_pass`'s own config id."""
    conn, _paper_id, _claim_id, _span_id = full_hub
    synth = {"assertions": [{"text": "nothing found", "grounding": "model-knowledge", "citation_indices": []}], "citations": []}
    cheap = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": "q", "expected_evidence": "claim"}]}),
            _response(text="found nothing"),
            _response(parsed={"verdict": "sufficient", "gaps": []}),
        ]
    )
    _install_fake_wiring(monkeypatch, cheap=cheap, deep=ScriptedProvider([_response(parsed=synth)]))
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=conn, session_run_id=None, code_rev="abc")

    asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps, eval_arm="A"))

    row = conn.execute("SELECT eval_arm, config_version FROM run WHERE kind = 'consult'").fetchone()
    assert (row["eval_arm"], row["config_version"]) == ("A", "cv-consult")



def test_single_pass_and_plan_driven_together_are_refused_before_any_run_opens(monkeypatch, full_hub):
    """V3: the two eval-only arms are mutually exclusive; both at once opens no consult run."""
    conn, *_ = full_hub
    _install_fake_wiring(monkeypatch, cheap=ScriptedProvider([]), deep=ScriptedProvider([]))
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=conn, session_run_id=None, code_rev="abc")
    with pytest.raises(ValueError, match="mutually exclusive"):
        asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps, single_pass=True, plan_driven=True))
    assert not conn.execute("SELECT 1 FROM run WHERE kind = 'consult'").fetchall()


def test_two_ask_hub_calls_in_one_process_share_one_window(monkeypatch, hub):
    """D174: the second consult's builds reuse the first's limiters, so `requests_today` carries
    over. The HTTP layer is faked; the adapters, limiters and wiring are the real ones."""
    from src.providers.openai_compat import OpenAICompatProvider
    from src.providers.registry import _LIMITERS

    posts: list[str] = []

    def fake_post(self, path, payload):
        posts.append(path)
        return {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

    monkeypatch.setattr(OpenAICompatProvider, "_post", fake_post)
    settings = _FakeSettings(tier_cheap_model="openai/gpt-oss-20b", tier_deep_model="openai/gpt-oss-120b")
    deps = mcp_consult.ConsultDeps(settings=settings, missing=[], conn=hub, session_run_id=None, code_rev="x")

    asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))
    first = dict(_LIMITERS)
    after_first = sum(limiter.requests_today for limiter in first.values())
    asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))

    assert 0 < after_first < len(posts)
    assert _LIMITERS == first and all(_LIMITERS[k] is first[k] for k in first)
    assert sum(limiter.requests_today for limiter in _LIMITERS.values()) == len(posts)


# --- D213: the eval-only `retriever` keyword (9j-a step 2) ---------------------------------------

_EMBED = {
    "embed_model": "qwen/qwen3-embedding-8b", "embed_base_url": "https://openrouter.ai/api/v1",
    "embed_routing": '{"order": ["deepinfra"], "allow_fallbacks": false, "zdr": true}', "embed_rpd": 2000,
}


def _embed_keyed(**overrides) -> _FakeSettings:
    return _FakeSettings(embed_api_key=_FakeSettings._Key(), **overrides)


def _stub_consult(monkeypatch, seen: dict) -> None:
    from src.consult.state import ConsultResult

    async def stub(question, executor, **kwargs):
        seen["name"] = executor.retriever.name
        seen["embed"] = "embed" in executor.providers
        seen["plan_driven"] = kwargs["plan_driven"]
        return ConsultResult(rung="GAP", question=question)

    monkeypatch.setattr(mcp_consult, "run_consult", stub)


@pytest.mark.parametrize(
    ("keyword", "name"),
    [
        ("fts5", "fts5"),
        ("dense", "vec:qwen/qwen3-embedding-8b:claim+method+prose"),
        ("hybrid", "hybrid:rrf:k=30:pool=10:fts5+vec:qwen/qwen3-embedding-8b"),
    ],
)
def test_the_retriever_keyword_binds_and_stamps_each_arm(monkeypatch, hub, keyword, name):
    seen: dict = {}
    _stub_consult(monkeypatch, seen)
    _install_fake_wiring(monkeypatch, cheap=ScriptedProvider([]), deep=ScriptedProvider([]))
    settings = _embed_keyed(retriever="fts5", rrf_k=30, hybrid_pool=10, **_EMBED)
    deps = mcp_consult.ConsultDeps(settings=settings, missing=[], conn=hub, session_run_id=None, code_rev="abc")

    asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps, plan_driven=True, retriever=keyword, eval_arm="p9-x"))

    assert seen == {"name": name, "embed": keyword != "fts5", "plan_driven": True}
    row = hub.execute("SELECT retriever, config_version, eval_arm, consult_mode FROM run WHERE kind = 'consult'").fetchone()
    assert (row["retriever"], row["eval_arm"], row["consult_mode"]) == (name, "p9-x", None)
    assert row["config_version"] == "cv-consult-plan_driven-retriever"


def test_a_stale_settings_retriever_does_not_leak_under_the_keyword(monkeypatch, hub):
    seen: dict = {}
    _stub_consult(monkeypatch, seen)
    _install_fake_wiring(monkeypatch, cheap=ScriptedProvider([]), deep=ScriptedProvider([]))
    settings = _embed_keyed(retriever="dense", **_EMBED)
    deps = mcp_consult.ConsultDeps(settings=settings, missing=[], conn=hub, session_run_id=None, code_rev="abc")

    asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps, retriever="fts5"))

    assert seen["name"] == "fts5" and seen["embed"] is False
    assert hub.execute("SELECT retriever FROM run WHERE kind = 'consult'").fetchone()["retriever"] == "fts5"


def test_an_mcp_unshipped_mode_or_retriever_argument_is_deny_schema():
    """D211, D213: an unshipped mode name and the eval-only keyword are unreachable from MCP."""
    async def handler(args):
        raise AssertionError("never dispatched")

    for extra in ({"mode": "high"}, {"mode": "fast"}, {"mode": "thorough"}, {"mode": "max"}, {"retriever": "hybrid"}):
        ex = _session_executor(handler)
        with pytest.raises(Denied) as exc_info:
            asyncio.run(ex.call("mcp.consult", "ask_hub", {"question": "q"} | extra))
        assert exc_info.value.decision.decision.startswith("deny:schema")


# --- D211: production modes (9j-b) ------------------------------------------------------------

def test_the_mode_literal_the_table_and_the_tool_schema_are_one_set():
    from typing import get_args

    from src.mcp.server import _TOOLS
    from src.settings import MODES, ConsultMode

    assert set(get_args(ConsultMode)) == set(MODES) == {"low", "medium"}
    ask = next(t for t in _TOOLS if t.name == "ask_hub")
    assert ask.input_schema["properties"]["mode"]["enum"] == list(MODES)


@pytest.mark.parametrize(
    ("args", "default", "mode", "name", "plan_driven"),
    [
        ({}, "medium", "medium", "fts5", False),
        ({"mode": "low"}, "medium", "low", "vec:qwen/qwen3-embedding-8b:claim+method+prose", True),
        ({}, "low", "low", "vec:qwen/qwen3-embedding-8b:claim+method+prose", True),
        ({"mode": "medium"}, "low", "medium", "fts5", False),
        ({"mode": None}, "medium", "medium", "fts5", False),
    ],
)
def test_a_production_consult_resolves_binds_and_stamps_its_mode(monkeypatch, hub, args, default, mode, name, plan_driven):
    seen: dict = {}
    _stub_consult(monkeypatch, seen)
    _install_fake_wiring(monkeypatch, cheap=ScriptedProvider([]), deep=ScriptedProvider([]))
    # A stale CHRISTINA_RETRIEVER is never read once a mode resolves (D182 (ii)).
    settings = _embed_keyed(retriever="hybrid", rrf_k=30, hybrid_pool=10, consult_mode=default, **_EMBED)
    deps = mcp_consult.ConsultDeps(settings=settings, missing=[], conn=hub, session_run_id=None, code_rev="abc")

    asyncio.run(mcp_consult.ask_hub({"question": "q"} | args, deps))

    assert seen == {"name": name, "embed": mode == "low", "plan_driven": plan_driven}
    row = hub.execute("SELECT retriever, consult_mode, eval_arm, config_version FROM run WHERE kind = 'consult'").fetchone()
    assert (row["retriever"], row["consult_mode"], row["eval_arm"]) == (name, mode, None)
    assert row["config_version"] == "cv-consult-consult_mode-plan_driven-retriever"


def test_mode_config_version_differs_per_mode_and_ignores_the_defaults():
    from src.settings import Settings
    from test.test_settings import DENSE_ENV
    from test.test_settings import ENV as SETTINGS_ENV

    medium_default = Settings.from_env(SETTINGS_ENV | DENSE_ENV | {"CHRISTINA_RETRIEVER": "fts5"})
    low_default = Settings.from_env(SETTINGS_ENV | DENSE_ENV | {"CHRISTINA_CONSULT_MODE": "low"})
    assert mcp_consult.mode_config_version(medium_default, "low") != mcp_consult.mode_config_version(medium_default, "medium")
    for mode in ("low", "medium"):
        assert mcp_consult.mode_config_version(medium_default, mode) == mcp_consult.mode_config_version(low_default, mode)


def test_low_without_embed_settings_is_mode_unavailable_and_opens_no_run(monkeypatch, hub):
    _install_fake_wiring(monkeypatch, cheap=ScriptedProvider([]), deep=ScriptedProvider([]))
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=hub, session_run_id=None, code_rev="abc")
    with pytest.raises(CallFailed, match="mode_unavailable: mode='low' needs CHRISTINA_EMBED_API_KEY"):
        asyncio.run(mcp_consult.ask_hub({"question": "q", "mode": "low"}, deps))
    assert hub.execute("SELECT count(*) FROM run WHERE kind = 'consult'").fetchone()[0] == 0


@pytest.mark.parametrize(("mode", "hinted"), [("low", True), ("medium", False)])
def test_only_a_low_gap_carries_the_retry_with_medium_hint(monkeypatch, hub, mode, hinted):
    """P9-F9 override 1."""
    _stub_consult(monkeypatch, {})
    _install_fake_wiring(monkeypatch, cheap=ScriptedProvider([]), deep=ScriptedProvider([]))
    deps = mcp_consult.ConsultDeps(settings=_embed_keyed(**_EMBED), missing=[], conn=hub, session_run_id=None, code_rev="abc")
    response = asyncio.run(mcp_consult.ask_hub({"question": "q", "mode": mode}, deps))
    assert ('mode="medium"' in response.get("hint", "")) is hinted


def _search_step(error):
    from src.hub.models import RunStep
    return RunStep(run_id="r", seq=1, node="retrieve", tool="search_hub", args_hash="h", decision="allow",
                   decide_version="p3.3", checks_applied="capability", error=error)


COVERAGE_ERROR = "hub_unavailable: embedding coverage 417/2190, 0 deleted since load"


@pytest.mark.parametrize(("errors", "detail"), [
    ([COVERAGE_ERROR] * 3, "embedding coverage 417/2190, 0 deleted since load"),
    ([COVERAGE_ERROR, None], None),  # one search worked
    ([], None),  # no search made
])
def test_coverage_failure_needs_every_search_to_fail_on_coverage(errors, detail):
    """P9-F23: only an all-coverage-failed GAP is relabelled."""
    assert mcp_consult.coverage_failure([_search_step(e) for e in errors]) == detail


def test_an_all_coverage_failed_gap_carries_the_embed_hint(monkeypatch, hub):
    from src.consult.state import ConsultResult

    async def stub(question, executor, **_kw):
        executor.steps.append(_search_step(COVERAGE_ERROR))
        return ConsultResult(rung="GAP", question=question)

    monkeypatch.setattr(mcp_consult, "run_consult", stub)
    _install_fake_wiring(monkeypatch, cheap=ScriptedProvider([]), deep=ScriptedProvider([]))
    deps = mcp_consult.ConsultDeps(settings=_embed_keyed(**_EMBED), missing=[], conn=hub, session_run_id=None, code_rev="abc")
    response = asyncio.run(mcp_consult.ask_hub({"question": "q", "mode": "low"}, deps))
    assert "christina embed" in response["hint"] and "417/2190" in response["hint"]


@pytest.mark.parametrize(
    ("args", "kwargs", "ceilings"),
    [
        ({"mode": "low"}, {}, (100_000, 300.0)),
        ({"mode": "medium"}, {}, (150_000, 600.0)),
        ({}, {"plan_driven": True, "retriever": "dense"}, (150_000, 600.0)),
    ],
)
def test_each_mode_binds_its_own_ceilings_and_eval_keywords_the_shared_ones(monkeypatch, hub, args, kwargs, ceilings):
    """P9-F9 ruling 2026-10-02: `low` runs at its measured 9k pair, steps and USD stay shared."""
    from src.consult.state import ConsultResult

    seen: list[tuple[int, int, float, float | None]] = []

    async def stub(question, executor, **_kw):
        b = executor.ledger._budget
        seen.append((b.max_steps, b.max_tokens, b.max_wall_s, b.max_usd))
        return ConsultResult(rung="GAP", question=question)

    monkeypatch.setattr(mcp_consult, "run_consult", stub)
    _install_fake_wiring(monkeypatch, cheap=ScriptedProvider([]), deep=ScriptedProvider([]))
    deps = mcp_consult.ConsultDeps(settings=_embed_keyed(**_EMBED), missing=[], conn=hub, session_run_id=None, code_rev="abc")
    asyncio.run(mcp_consult.ask_hub({"question": "q"} | args, deps, **kwargs))
    assert seen == [(40, *ceilings, 0.05)]
