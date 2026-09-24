"""`ask_hub`'s handler (D106, D109): the decide()-mediated dispatch, the D109 output_json shape, and
a run_consult exception closing the consult run as `failed` rather than leaving it `running`."""

from __future__ import annotations

import asyncio

import pytest

from src.consult.scorer import CITATION_SCORER_VERSION
from src.hub.db import open_hub
from src.hub.write import persist
from src.ingest.anchor import ANCHOR_RULES_VERSION
from src.mcp import consult as mcp_consult
from src.mcp.models import CONSULT_SCHEMAS, AskHubArgs
from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import (
    CAPABILITIES,
    DEFAULT_SCHEMAS,
    CallFailed,
    Denied,
    Executor,
)
from test.test_write import record

ENV = {
    "provider": "groq", "tier_cheap_model": "m1", "tier_deep_model": "m2",
    "provider_base_url": "https://api.groq.com/openai/v1", "temperature": 0.0,
    "max_output_tokens": 512, "consolidate_max_output_tokens": 512,
    "user_agent": "christina/0.1", "rate_card_path": "pricing/2026-09-15.json",
    "consult_subquestion_cap": 1, "consult_max_steps": 40, "consult_max_wall_s": 600.0,
    "consult_max_tokens": 150_000, "consult_max_usd": "0.05", "retriever_limit": 10,
    "consult_loop_n": 3, "consult_worker_max_turns": 6, "consult_fanout_limit": 4,
}


class _FakeSettings:
    """Only what `ask_hub` reads off `Settings` - a real `Settings` needs every env var this test
    does not care about."""

    def __init__(self, **overrides):
        self.__dict__.update(ENV | overrides)

    def config_version(self, graph: str) -> str:
        return f"cv-{graph}"

    def consult_budget_usd(self):
        return None if self.consult_max_usd == "" else float(self.consult_max_usd)

    class _Key:
        def get_secret_value(self) -> str:
            return "k"

    api_key = _Key()


@pytest.fixture
def hub(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000)
    persist(conn, record())
    conn.commit()
    yield conn
    conn.close()


def _session_executor(consult_handler) -> Executor:
    ledger = BudgetLedger(TrajectoryBudget(max_steps=0, max_wall_s=0.0, max_tokens=0, max_usd=0.0))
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
    deps = mcp_consult.ConsultDeps(settings=None, missing=["CHRISTINA_API_KEY"], conn=None, session_run_id="s1", code_rev="abc")

    async def handler(args):
        return await mcp_consult.ask_hub(args, deps)

    ex = _session_executor(handler)
    with pytest.raises(CallFailed, match="model_unavailable"):
        asyncio.run(ex.call("mcp.consult", "ask_hub", {"question": "q"}))
    assert "model_unavailable" in (ex.steps[-1].error or "")


def test_ask_hub_raises_callfailed_when_hub_unavailable():
    deps = mcp_consult.ConsultDeps(settings=_FakeSettings(), missing=[], conn=None, session_run_id="s1", code_rev="abc")
    with pytest.raises(CallFailed, match="hub_unavailable"):
        asyncio.run(mcp_consult.ask_hub({"question": "q"}, deps))


def test_output_json_has_the_d109_shape(monkeypatch, hub):
    from src.consult.state import Assertion, Citation, ConsultResult

    result = ConsultResult(
        rung="FULL", question="q", answer="a",
        assertions=[Assertion(text="a", tag="hub-grounded", citations=[0])],
        citations=[Citation(span_id=1, claim_id=None, quote="a", resolves=True, issued=True, valid=True)],
    )
    output = mcp_consult._output_json(result, partial=False)
    assert output["question"] == "q"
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


def test_askhubargs_accepts_exclude_suspect():
    args = AskHubArgs(question="q", exclude_suspect=True)
    assert args.exclude_suspect is True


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
