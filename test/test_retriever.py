"""Retriever guarantees: bare-term quoting, bm25 ordering, prose uncitable, triggers in sync."""

from __future__ import annotations

import pytest

from src.hub.db import open_hub
from src.hub.retriever import Fts5Retriever, Retriever, to_fts5_query
from src.hub.write import delete_paper, persist
from test.test_write import hold, ingest_run, record

BUSY_TIMEOUT_MS = 5_000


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
