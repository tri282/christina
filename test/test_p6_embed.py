"""P6 index build: resumable batches, stamped meta, and the vec arm reading it back (schedule-p6 B3)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sqlite3

import pytest
import sqlite_vec

from eval import p6_embed
from src.hub.db import open_hub
from src.hub.retriever import Retriever, VecRetriever
from src.hub.write import persist
from src.providers.contract import FREE, Embeddings, Usage
from src.providers.openai_compat import OpenAICompatProvider
from test.test_write import ingest_run, record


def _vec(text: str) -> list[float]:
    return [float(len(text) % 7 + 1), float(text.count("a") + 1), 1.0, 0.5]


@pytest.fixture
def built(tmp_path, monkeypatch):
    hub_path = tmp_path / "hub.db"
    conn = open_hub(hub_path, busy_timeout_ms=5_000, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    conn.close()
    base_hash = hashlib.sha256(hub_path.read_bytes()).hexdigest()
    items = [{"id": "q1", "scored": True, "question": "what is retrieval?", "keywords": "retrieval"},
             {"id": "n1", "scored": False, "question": "unscored", "keywords": None}]
    set_path = tmp_path / "set.json"
    set_path.write_text(json.dumps({"hub_base_sha256": base_hash, "k": 10, "items": items}))

    sent: list[list[str]] = []
    routes: list = []

    async def fake_embed(self, texts, *, routing=None):
        sent.append(texts)
        routes.append(routing)
        return Embeddings(vectors=[_vec(t) for t in texts],
                          usage=Usage(prompt_tokens=len(texts), completion_tokens=0, model=self.model, cost=FREE),
                          upstream="DeepInfra")

    monkeypatch.setattr(OpenAICompatProvider, "embed", fake_embed)
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    args = argparse.Namespace(
        set=str(set_path), hub=str(hub_path), model="baai/bge-base-en-v1.5", upstream="deepinfra",
        out=str(tmp_path / "vec.db"),
        rate_card="pricing/openrouter-embeddings-2026-09-27.json", batch=2, rpm=20, tpm=1_000_000, rpd=50,
        metered=False,
    )
    asyncio.run(p6_embed.build(args))
    args.routes = routes
    return args, sent, hub_path


def _open(args, hub_path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{args.out}?mode=ro", uri=True)
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.execute("ATTACH DATABASE ? AS hub", (f"file:{hub_path}?mode=ro&immutable=1",))
    conn.row_factory = sqlite3.Row
    return conn


def test_build_prefixes_every_input_and_embeds_only_scored_queries(built):
    _, sent, _ = built
    flat = [t for batch in sent for t in batch]
    assert all(len(b) <= 2 for b in sent)
    q = "Represent this sentence for searching relevant passages: "
    assert sorted(t for t in flat if t.startswith(q)) == [q + "retrieval", q + "what is retrieval?"]
    assert all(r == {"order": ["deepinfra"], "allow_fallbacks": False, "zdr": True} for r in built[0].routes)


def test_a_rerun_sends_nothing_already_embedded(built):
    args, sent, _ = built
    n = len(sent)
    asyncio.run(p6_embed.build(args))
    assert len(sent) == n


def test_a_rerun_with_another_model_refuses_to_mix(built):
    args, _, _ = built
    with pytest.raises(SystemExit, match="model"):
        asyncio.run(p6_embed.build(argparse.Namespace(**{**vars(args), "model": "baai/bge-m3"})))


def test_vec_retriever_scopes_kinds_and_refuses_unseen_queries(built):
    args, _, hub_path = built
    conn = _open(args, hub_path)
    r = VecRetriever(conn, kinds=frozenset({"claim"}))
    assert isinstance(r, Retriever)
    assert r.name == "vec:baai/bge-base-en-v1.5:claim"
    hits = r.search("retrieval", limit=3)
    assert hits and {h.kind for h in hits} == {"claim"}
    assert all(h.span_id is not None for h in hits)
    assert [h.score for h in hits] == sorted(h.score for h in hits)
    with pytest.raises(KeyError):
        r.search("never embedded")


def test_a_batch_served_by_another_host_is_refused(built, monkeypatch):
    args, _, _ = built

    async def rerouted(self, texts, *, routing=None):
        return Embeddings(vectors=[_vec(t) for t in texts],
                          usage=Usage(prompt_tokens=1, completion_tokens=0, model=self.model, cost=FREE),
                          upstream="SiliconFlow")

    monkeypatch.setattr(OpenAICompatProvider, "embed", rerouted)
    out = args.out.replace("vec.db", "vec2.db")
    with pytest.raises(SystemExit, match="SiliconFlow"):
        asyncio.run(p6_embed.build(argparse.Namespace(**{**vars(args), "out": out})))
