"""D155/D156: `model.embed` is `retrieve.embed`'s only tool, held by no model-driven node; a dense
`search_hub` issues its query embedding through it, with its own leased, priced row."""

from __future__ import annotations

import array
import asyncio

import pytest

from src.hub.db import open_hub
from src.hub.embed import (
    TEMPLATES,
    doc_template_for,
    missing_or_stale,
    upsert_embeddings,
)
from src.hub.retriever import DenseRetriever, Fts5Retriever, HybridRetriever
from src.hub.write import persist
from src.mcp.models import GRANULAR_SCHEMAS
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import (
    CAPABILITIES,
    DEFAULT_SCHEMAS,
    CallFailed,
    Denied,
    Executor,
)
from src.providers.contract import Cost, Embeddings, ProviderError, Usage
from test.test_write import ingest_run, record

BUSY_TIMEOUT_MS = 5_000
MODEL = "qwen/qwen3-embedding-8b"
PRICED = Cost(usd_actual=0.0001, usd_notional=0.0001, metered=True, rate_card="test")


class FakeEmbedProvider:
    name = "openrouter"
    model = MODEL

    def __init__(self, *, vector=(1.0, 0.0, 0.0), fail: Exception | None = None, cost: Cost = PRICED) -> None:
        self.calls = 0
        self.texts: list[list[str]] = []
        self._vector = list(vector)
        self._fail = fail
        self._cost = cost

    def estimate_notional_embed(self, texts: list[str]) -> float | None:
        return self._cost.usd_notional

    async def embed(self, texts: list[str], *, routing=None) -> Embeddings:
        self.calls += 1
        self.texts.append(list(texts))
        if self._fail:
            raise self._fail
        return Embeddings(
            vectors=[self._vector for _ in texts],
            usage=Usage(prompt_tokens=5, completion_tokens=0, model=self.model, cost=self._cost),
            upstream="deepinfra",
        )


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    persist(c, record(), run_id=ingest_run(c))
    template = doc_template_for(MODEL)
    stale = missing_or_stale(c, MODEL, template)
    upsert_embeddings(c, MODEL, template, stale, [array.array("f", [1.0, 0.0, 0.0]) for _ in stale])
    yield c
    c.close()


def dense_executor(conn, embed_provider: FakeEmbedProvider | None = None, **budget_overrides) -> tuple[Executor, FakeEmbedProvider]:
    provider = embed_provider or FakeEmbedProvider()
    budget = TrajectoryBudget(
        **({"max_steps": 10, "max_wall_s": 60.0, "max_tokens": 10_000, "max_usd": None} | budget_overrides)
    )
    ex = Executor(
        run_id="run-1", providers={"embed": provider}, ledger=BudgetLedger(budget, process=SpendCeiling(100.0)),
        schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS), hub_conn=conn,
        retriever=DenseRetriever(conn, MODEL, doc_template_for(MODEL)),
    )
    return ex, provider


def test_worker_retrieve_and_granular_are_denied_model_embed():
    ex = Executor(run_id="r", providers={"embed": FakeEmbedProvider()}, ledger=BudgetLedger(
        TrajectoryBudget(max_steps=10, max_wall_s=60.0, max_tokens=10_000, max_usd=None), process=SpendCeiling(100.0)))
    for node in ("worker", "retrieve", "mcp.granular"):
        with pytest.raises(Denied) as excinfo:
            asyncio.run(ex.call(node, "model.embed", {"texts": ["q"]}))
        assert excinfo.value.decision.decision == "deny:capability"


def test_capabilities_declares_retrieve_embed_only():
    assert CAPABILITIES["retrieve.embed"] == frozenset({"model.embed"})
    for node in ("worker", "retrieve", "mcp.granular", "plan", "judge", "synthesize", "propose"):
        assert "model.embed" not in CAPABILITIES.get(node, frozenset())


def test_ingest_embed_holds_model_embed_only_and_no_ingest_model_node_gains_it():
    assert CAPABILITIES["ingest.embed"] == frozenset({"model.embed"})
    holders = sorted(n for n, caps in CAPABILITIES.items() if "model.embed" in caps)
    assert holders == ["ingest.embed", "retrieve.embed"]


def test_a_dense_search_hub_writes_an_embed_row_then_a_search_row(conn):
    ex, provider = dense_executor(conn)
    result = asyncio.run(ex.call("mcp.granular", "search_hub", {"query": "attention"}, worker_idx=2))
    assert provider.calls == 1
    assert len(result["hits"]) >= 1
    tools = [(s.node, s.tool, s.worker_idx) for s in ex.steps]
    assert tools == [("retrieve.embed", "model.embed", 2), ("mcp.granular", "search_hub", 2)]
    assert ex.steps[0].decision == "allow"
    assert ex.steps[0].tier == "embed"
    assert ex.steps[0].usd_notional == PRICED.usd_notional  # priced, never unpriced (D160)
    assert ex.steps[0].upstream == "deepinfra"


def test_embed_failure_is_embed_unavailable_and_makes_no_fts5_call(conn):
    ex, provider = dense_executor(conn, FakeEmbedProvider(fail=ProviderError("boom")))
    with pytest.raises(CallFailed, match="embed_unavailable") as exc_info:
        asyncio.run(ex.call("mcp.granular", "search_hub", {"query": "attention"}))
    assert 'retry with mode="medium"' in str(exc_info.value)  # D183 (amended)
    assert provider.calls == 1
    # Two rows: the failed embed call, and the search_hub row that failed because of it - neither
    # is an FTS5 hit (no third row, no fallback).
    assert [s.tool for s in ex.steps] == ["model.embed", "search_hub"]
    assert ex.steps[0].error.startswith("embed_unavailable")
    assert ex.steps[1].error.startswith("embed_unavailable")


def test_a_memo_hit_skips_the_embed_call_too(conn):
    ex, provider = dense_executor(conn)
    ex.nodes_with_memo = frozenset({"worker"})
    ex.loop_n = 3
    args = {"query": "attention"}
    asyncio.run(ex.call("worker", "search_hub", args, worker_idx=0))
    asyncio.run(ex.call("worker", "search_hub", args, worker_idx=0))
    assert provider.calls == 1  # the repeat is served from memo, no second embed call
    decisions = [s.decision for s in ex.steps]
    assert decisions.count("allow:memo") == 1


def test_no_embed_provider_bound_is_embed_unavailable(conn):
    ex = Executor(
        run_id="r", providers={}, ledger=BudgetLedger(TrajectoryBudget(max_steps=10, max_wall_s=60.0, max_tokens=10_000, max_usd=None), process=SpendCeiling(100.0)),
        schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS), hub_conn=conn,
        retriever=DenseRetriever(conn, MODEL, doc_template_for(MODEL)),
    )
    with pytest.raises(CallFailed, match='embed_unavailable: .*retry with mode="medium"'):
        asyncio.run(ex.call("mcp.granular", "search_hub", {"query": "attention"}))


def test_the_query_is_embedded_with_the_models_query_template(conn):
    """R4: the query side of P6-F13's measured configuration (`eval/p6_embed.py` TEMPLATES[1]),
    not the raw text; `args_json` still records the query as the model chose it."""
    ex, provider = dense_executor(conn)
    asyncio.run(ex.call("mcp.granular", "search_hub", {"query": "attention"}))
    assert provider.texts == [[TEMPLATES[MODEL][1] + "attention"]]
    assert ex.steps[1].args_json == '{"query":"attention"}'


def test_an_embed_budget_denial_still_rows_the_allowed_search_hub(conn):
    """R11 / D156: the embed lease trips `steps`; the search_hub attempt is still on the trace."""
    ex, provider = dense_executor(conn, max_steps=0)
    with pytest.raises(Denied):
        asyncio.run(ex.call("mcp.granular", "search_hub", {"query": "attention"}))
    assert provider.calls == 0
    assert [(s.tool, s.decision) for s in ex.steps] == [
        ("model.embed", "deny:budget:steps"), ("search_hub", "allow"),
    ]
    assert ex.steps[1].error == "embed_denied: deny:budget:steps"
    assert ex.steps[1].args_json == '{"query":"attention"}'


# --- D183: the hybrid retriever's dense half fails closed like dense ------------------------------

def hybrid_executor(conn, embed_provider: FakeEmbedProvider) -> Executor:
    dense = DenseRetriever(conn, MODEL, doc_template_for(MODEL))
    return Executor(
        run_id="run-1", providers={"embed": embed_provider},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=10, max_wall_s=60.0, max_tokens=10_000, max_usd=None),
                            process=SpendCeiling(100.0)),
        schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS), hub_conn=conn,
        retriever=HybridRetriever(Fts5Retriever(conn), dense, rrf_k=60, pool=10),
    )


def test_a_hybrid_search_hub_embeds_the_templated_query_then_returns_fused_hits(conn):
    provider = FakeEmbedProvider()
    ex = hybrid_executor(conn, provider)
    result = asyncio.run(ex.call("mcp.granular", "search_hub", {"query": "attention"}))
    assert provider.texts == [[TEMPLATES[MODEL][1] + "attention"]]
    assert [(s.node, s.tool) for s in ex.steps] == [("retrieve.embed", "model.embed"), ("mcp.granular", "search_hub")]
    assert result["hits"] and all(0 < h["score"] <= 2 / 61 for h in result["hits"])


def test_hybrid_embed_failure_is_embed_unavailable_with_no_fts5_fallback(conn):
    provider = FakeEmbedProvider(fail=ProviderError("boom"))
    ex = hybrid_executor(conn, provider)
    with pytest.raises(CallFailed, match="embed_unavailable"):
        asyncio.run(ex.call("mcp.granular", "search_hub", {"query": "attention"}))
    assert [s.tool for s in ex.steps] == ["model.embed", "search_hub"]
    assert ex.steps[1].error.startswith("embed_unavailable")
    assert ex.steps[1].result_refs is None
