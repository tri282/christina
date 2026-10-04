"""Retriever guarantees: bare-term quoting, bm25 ordering, prose uncitable, triggers in sync; hybrid RRF
(D183)."""

from __future__ import annotations

import array

import pytest

from src.hub.db import open_hub
from src.hub.embed import doc_template_for, missing_or_stale, upsert_embeddings
from src.hub.models import Hit
from src.hub.retriever import (
    DenseRetriever,
    Fts5Retriever,
    HybridRetriever,
    Retriever,
    to_fts5_query,
)
from src.hub.write import delete_paper, persist
from test.test_write import hold, ingest_run, record

BUSY_TIMEOUT_MS = 5_000
EMBED_MODEL = "qwen/qwen3-embedding-8b"


@pytest.fixture
def retriever(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    yield Fts5Retriever(conn), conn
    conn.close()


def test_it_satisfies_the_protocol(retriever):
    r, _ = retriever
    assert isinstance(r, Retriever)
    assert r.name == "fts5"


@pytest.mark.parametrize(
    "query",
    [
        'retrieval "unbalanced',
        "-retrieval",
        "retrieval-augmented",
        "a:b",
        "retrieval OR",
        "AND",
        "attention AND (",
        "c++ templates",
        "e.g.",
        "user's query",
        "*",
        "foo*",
        "^attention",
        "NEAR(retrieval generation, 5)",
    ],
)
def test_hostile_queries_do_not_raise(retriever, query):
    """Unquoted, each of these raises or silently changes meaning (P0-F3)."""
    r, _ = retriever
    r.search(query)


def test_quoting_keeps_terms_literal():
    assert to_fts5_query("retrieval-augmented") == '"retrieval-augmented"'
    assert to_fts5_query('say "hi"') == '"say" """hi"""'
    assert to_fts5_query("   ") == ""


def test_an_empty_query_returns_nothing(retriever):
    r, _ = retriever
    assert r.search("") == []


def test_a_claim_hit_is_citable_and_carries_its_locator(retriever):
    r, _ = retriever
    hits = r.search("attention", kind="claim")
    assert len(hits) == 1
    hit = hits[0]
    assert hit.kind == "claim"
    assert hit.citable and hit.span_id is not None
    assert (hit.locator, hit.locator_kind) == ("p. 1", "page")


def test_a_claim_hit_carries_its_claim_kind_and_a_prose_hit_none(retriever):
    """R5 (D202)."""
    r, conn = retriever
    claim = r.search("attention", kind="claim")[0]
    assert claim.claim_kind == conn.execute("SELECT kind FROM claim WHERE id = ?", (int(claim.ref_id),)).fetchone()[0]
    assert r.search("summary", kind="prose")[0].claim_kind is None


def test_a_prose_hit_is_never_citable(retriever):
    r, _ = retriever
    hits = r.search("summary", kind="prose")
    assert len(hits) == 1
    assert hits[0].span_id is None
    assert not hits[0].citable


def test_results_are_best_first(retriever):
    r, _conn = retriever
    hits = r.search("attention")
    assert len(hits) > 1
    assert hits == sorted(hits, key=lambda h: h.score)


def test_the_kind_filter_narrows(retriever):
    r, _ = retriever
    assert {h.kind for h in r.search("attention")} > {"claim"}
    assert {h.kind for h in r.search("attention", kind="claim")} == {"claim"}


def test_limit_is_honored(retriever):
    r, _ = retriever
    assert len(r.search("attention", limit=1)) == 1


def test_deleting_a_paper_empties_the_index(retriever):
    r, conn = retriever
    assert r.search("attention")
    delete_paper(conn, "a" * 64)
    assert r.search("attention") == []
    assert conn.execute("SELECT count(*) AS n FROM spine_fts").fetchone()["n"] == 0


@pytest.mark.parametrize(("decision", "visible"), [(None, False), ("release", True), ("drop", False)])
def test_a_held_or_dropped_paper_is_absent_from_fts5_hits(retriever, decision, visible):
    """D187: one exclusion predicate, applied in the `hits` CTE before `LIMIT`."""
    r, conn = retriever
    paper_id = conn.execute("SELECT id FROM paper").fetchone()[0]
    hold(conn, paper_id, decision)
    hits = r.search("attention", limit=5)
    assert bool(hits) is visible
    assert bool(r.search("attention", limit=5, paper_id=paper_id)) is visible


def test_the_exclusion_runs_before_limit(retriever):
    """A held paper's hits never take a slot from a visible paper's."""
    r, conn = retriever
    held = conn.execute("SELECT id FROM paper").fetchone()[0]
    persist(conn, record(sha256="b" * 64), run_id=ingest_run(conn))
    hold(conn, held)
    hits = r.search("attention", limit=1)
    assert len(hits) == 1 and hits[0].paper_id != held


# --- HybridRetriever (D183): rank RRF over the FTS5 and dense halves -----------------------------

def _hit(kind: str, ref_id: str, paper_id: int = 1) -> Hit:
    return Hit(kind=kind, ref_id=ref_id, paper_id=paper_id, span_id=None, text=f"{kind} {ref_id}",
               locator=None, locator_kind=None, score=0.0)


class _Half:
    """Stands in for either half; records what it was asked."""

    model = "m"
    query_template = "q: "

    def __init__(self, hits: list[Hit]) -> None:
        self._hits = hits
        self.asked: list[tuple] = []

    def search(self, query, kind=None, limit=10, paper_id=None):
        self.asked.append((kind, limit, paper_id))
        return self._hits[:limit]

    def search_vector(self, vec, kind, limit, paper_id):
        self.asked.append((kind, limit, paper_id))
        return self._hits[:limit]


def _hybrid(fts5_hits, dense_hits, *, k=60, pool=10):
    fts5, dense = _Half(fts5_hits), _Half(dense_hits)
    return HybridRetriever(fts5, dense, rrf_k=k, pool=pool), fts5, dense  # type: ignore[arg-type]


def test_hybrid_name_is_d183s_string():
    r, *_ = _hybrid([], [], k=30, pool=10)
    assert r.name == "hybrid:rrf:k=30:pool=10:fts5+vec:m"
    assert r.query_template == "q: "


def test_hybrid_fuses_by_reciprocal_rank_and_is_deterministic():
    a, b, c = _hit("claim", "1"), _hit("claim", "2"), _hit("method", "3")
    r, *_ = _hybrid([a, b], [b, c], k=10)
    first = r.search_fused("x", array.array("f", [1.0]), kind=None, limit=10, paper_id=None)
    assert [(h.kind, h.ref_id) for h in first] == [("claim", "2"), ("claim", "1"), ("method", "3")]
    assert first[0].score == pytest.approx(1 / 12 + 1 / 11)
    assert first[1].score == pytest.approx(1 / 11)
    assert first == r.search_fused("x", array.array("f", [1.0]), kind=None, limit=10, paper_id=None)


def test_hybrid_breaks_score_ties_by_kind_then_ref_id():
    r, *_ = _hybrid([_hit("method", "1")], [_hit("claim", "9")])
    hits = r.search_fused("x", array.array("f", [1.0]), kind=None, limit=10, paper_id=None)
    assert [(h.kind, h.ref_id) for h in hits] == [("claim", "9"), ("method", "1")]


@pytest.mark.parametrize("empty", ["fts5", "dense"])
def test_hybrid_with_one_side_empty_keeps_the_other_sides_ranks(empty):
    ranked = [_hit("claim", "1"), _hit("claim", "2")]
    r, *_ = _hybrid([] if empty == "fts5" else ranked, ranked if empty == "fts5" else [])
    hits = r.search_fused("x", array.array("f", [1.0]), kind=None, limit=10, paper_id=None)
    assert [h.ref_id for h in hits] == ["1", "2"]


def test_hybrid_asks_both_halves_for_the_pool_with_the_filters_and_cuts_to_limit():
    many = [_hit("claim", str(i)) for i in range(10)]
    r, fts5, dense = _hybrid(many, many, pool=5)
    hits = r.search_fused("x", array.array("f", [1.0]), kind="claim", limit=3, paper_id=7)
    assert len(hits) == 3
    assert fts5.asked == dense.asked == [("claim", 5, 7)]


@pytest.fixture
def hybrid_hub(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    template = doc_template_for(EMBED_MODEL)
    stale = missing_or_stale(conn, EMBED_MODEL, template)
    upsert_embeddings(conn, EMBED_MODEL, template, stale, [array.array("f", [1.0, 0.0, 0.0]) for _ in stale])
    dense = DenseRetriever(conn, EMBED_MODEL, template)
    yield HybridRetriever(Fts5Retriever(conn), dense, rrf_k=60, pool=10), conn
    conn.close()


def test_hybrid_kind_and_paper_id_filters_apply_on_a_real_hub(hybrid_hub):
    r, _conn = hybrid_hub
    vec = array.array("f", [1.0, 0.0, 0.0])
    assert {h.kind for h in r.search_fused("attention", vec, kind="claim", limit=10, paper_id=None)} == {"claim"}
    assert r.search_fused("attention", vec, kind=None, limit=10, paper_id=999) == []


def test_dense_claim_hits_carry_their_claim_kind_too(hybrid_hub):
    """R5 (D202): the dense half fills `claim_kind` like FTS5; non-claim hits carry None."""
    _r, conn = hybrid_hub
    dense = DenseRetriever(conn, EMBED_MODEL, doc_template_for(EMBED_MODEL))
    hits = dense.search_vector(array.array("f", [1.0, 0.0, 0.0]), None, 10, None)
    kinds = dict(conn.execute("SELECT CAST(id AS TEXT), kind FROM claim").fetchall())
    assert any(h.kind == "claim" for h in hits)
    assert all(h.claim_kind == (kinds[h.ref_id] if h.kind == "claim" else None) for h in hits)


@pytest.mark.parametrize(("decision", "visible"), [(None, False), ("release", True), ("drop", False)])
def test_a_held_paper_is_absent_from_both_hybrid_halves(hybrid_hub, decision, visible):
    r, conn = hybrid_hub
    hold(conn, conn.execute("SELECT id FROM paper").fetchone()[0], decision)
    hits = r.search_fused("attention", array.array("f", [1.0, 0.0, 0.0]), kind=None, limit=10, paper_id=None)
    assert bool(hits) is visible
