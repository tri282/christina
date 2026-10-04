"""`src/hub/embed.py`: missing/stale detection and idempotent embedding writes (D157, D158)."""

from __future__ import annotations

import array
import asyncio
from typing import Any

import pytest

from src.hub.db import open_hub
from src.hub.embed import (
    doc_template_for,
    embed_missing,
    missing_or_stale,
    upsert_embeddings,
)
from src.hub.write import persist
from test.test_write import ingest_run, record

BUSY_TIMEOUT_MS = 5_000
MODEL = "qwen/qwen3-embedding-8b"


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    persist(c, record(), run_id=ingest_run(c))
    yield c
    c.close()


def _fill(conn, rows):
    template = doc_template_for(MODEL)
    vectors = [array.array("f", [1.0, 0.0, 0.0]) for _ in rows]
    upsert_embeddings(conn, MODEL, template, rows, vectors)


def test_an_unknown_model_refuses_a_template():
    with pytest.raises(ValueError):
        doc_template_for("no-such-model")


def test_every_spine_row_starts_missing(conn):
    stale = missing_or_stale(conn, MODEL, doc_template_for(MODEL))
    assert len(stale) == 3  # claim, method, prose (record())


def test_filled_rows_are_no_longer_missing(conn):
    stale = missing_or_stale(conn, MODEL, doc_template_for(MODEL))
    _fill(conn, stale)
    assert missing_or_stale(conn, MODEL, doc_template_for(MODEL)) == []


def test_a_changed_claim_text_makes_its_row_stale(conn):
    stale = missing_or_stale(conn, MODEL, doc_template_for(MODEL))
    _fill(conn, stale)
    conn.execute("UPDATE claim SET text = 'a different claim entirely' WHERE id = 1")
    conn.execute(
        "UPDATE spine_fts SET text = 'a different claim entirely' "
        "WHERE kind = 'claim' AND ref_id = '1'"
    )
    conn.commit()
    now_stale = missing_or_stale(conn, MODEL, doc_template_for(MODEL))
    assert [r.kind for r in now_stale] == ["claim"]


def test_a_deleted_paper_cascades(conn):
    stale = missing_or_stale(conn, MODEL, doc_template_for(MODEL))
    _fill(conn, stale)
    conn.execute("DELETE FROM paper WHERE id = 1")
    conn.commit()
    assert conn.execute("SELECT count(*) FROM embedding").fetchone()[0] == 0


# --- embed_missing (D158): the `christina embed` fill, one `model.embed` call per batch ----------

class _FakeCallExecutor:
    """Stands in for `Executor.call`: no mediation import (`src/hub/` invariant), records every
    batch it was asked to embed and can fail partway through, like a budget trip would."""

    def __init__(self, *, fail_after: int | None = None, node: str = "retrieve.embed") -> None:
        self.node = node
        self.calls = 0
        self.batches: list[int] = []
        self._fail_after = fail_after

    async def call(self, node: str, tool: str, args: dict[str, Any], *, worker_idx: int | None = None) -> Any:
        assert (node, tool) == (self.node, "model.embed")
        self.calls += 1
        if self._fail_after is not None and self.calls > self._fail_after:
            raise RuntimeError("budget tripped")
        self.batches.append(len(args["texts"]))
        return [[1.0, 0.0, 0.0] for _ in args["texts"]]


def test_embed_missing_fills_every_row(conn):
    ex = _FakeCallExecutor()
    filled = asyncio.run(embed_missing(conn, ex, MODEL, node="retrieve.embed"))
    assert filled == 3
    assert ex.calls == 1  # 3 rows fit in one default-sized batch
    assert missing_or_stale(conn, MODEL, doc_template_for(MODEL)) == []


def test_a_second_invocation_makes_zero_embed_calls(conn):
    asyncio.run(embed_missing(conn, _FakeCallExecutor(), MODEL, node="retrieve.embed"))
    ex2 = _FakeCallExecutor()
    filled = asyncio.run(embed_missing(conn, ex2, MODEL, node="retrieve.embed"))
    assert filled == 0
    assert ex2.calls == 0


def test_batches_respect_batch_size(conn):
    ex = _FakeCallExecutor()
    asyncio.run(embed_missing(conn, ex, MODEL, node="retrieve.embed", batch_size=1))
    assert ex.batches == [1, 1, 1]


def test_a_failure_mid_fill_leaves_earlier_batches_committed(conn):
    ex = _FakeCallExecutor(fail_after=1)
    with pytest.raises(RuntimeError, match="budget tripped"):
        asyncio.run(embed_missing(conn, ex, MODEL, node="retrieve.embed", batch_size=1))
    remaining = missing_or_stale(conn, MODEL, doc_template_for(MODEL))
    assert 0 < len(remaining) < 3  # the first batch committed; the rest is still there to retry


def _second_paper(conn) -> int:
    return persist(conn, record(sha256="b" * 64), run_id=ingest_run(conn, "run-2"))


def test_the_paper_filter_returns_only_that_papers_rows(conn):
    second = _second_paper(conn)
    template = doc_template_for(MODEL)
    assert len(missing_or_stale(conn, MODEL, template)) == 6
    only = missing_or_stale(conn, MODEL, template, second)
    assert len(only) == 3 and {r.paper_id for r in only} == {second}


def test_embed_missing_with_a_paper_id_fills_that_paper_under_its_own_node(conn):
    second = _second_paper(conn)
    ex = _FakeCallExecutor(node="ingest.embed")
    filled = asyncio.run(embed_missing(conn, ex, MODEL, node="ingest.embed", paper_id=second))
    assert filled == 3
    template = doc_template_for(MODEL)
    assert missing_or_stale(conn, MODEL, template, second) == []
    assert len(missing_or_stale(conn, MODEL, template)) == 3
