"""`DenseRetriever` (D157): stdlib cosine over the `embedding` table, fail-closed coverage."""

from __future__ import annotations

import array

import pytest

from src.hub.db import open_hub
from src.hub.embed import doc_template_for, missing_or_stale, upsert_embeddings
from src.hub.retriever import DenseRetriever, HubUnavailable
from src.hub.write import persist
from test.test_write import hold, ingest_run, record

BUSY_TIMEOUT_MS = 5_000
MODEL = "qwen/qwen3-embedding-8b"


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    persist(c, record(), run_id=ingest_run(c))
    yield c
    c.close()


def _fill_with(conn, vectors_by_kind: dict[str, array.array]) -> None:
    template = doc_template_for(MODEL)
    stale = missing_or_stale(conn, MODEL, template)
    vectors = [vectors_by_kind[r.kind] for r in stale]
    upsert_embeddings(conn, MODEL, template, stale, vectors)


def test_full_coverage_ranks_by_cosine(conn):
    _fill_with(conn, {
        "claim": array.array("f", [1.0, 0.0, 0.0]),
        "method": array.array("f", [0.0, 1.0, 0.0]),
        "prose": array.array("f", [0.9, 0.1, 0.0]),
    })
    r = DenseRetriever(conn, MODEL, doc_template_for(MODEL))
    hits = r.search_vector(array.array("f", [1.0, 0.0, 0.0]), None, 10, None)
    assert [h.kind for h in hits[:2]] == ["claim", "prose"]


def test_missing_row_fails_closed(conn):
    r = DenseRetriever(conn, MODEL, doc_template_for(MODEL))  # nothing filled
    with pytest.raises(HubUnavailable):
        r.search_vector(array.array("f", [1.0, 0.0, 0.0]), None, 10, None)


def test_stale_row_fails_closed(conn):
    _fill_with(conn, {
        "claim": array.array("f", [1.0, 0.0, 0.0]),
        "method": array.array("f", [0.0, 1.0, 0.0]),
        "prose": array.array("f", [0.9, 0.1, 0.0]),
    })
    r = DenseRetriever(conn, MODEL, doc_template_for(MODEL))
    conn.execute("UPDATE claim SET text = 'changed' WHERE id = 1")
    conn.execute("UPDATE spine_fts SET text = 'changed' WHERE kind = 'claim' AND ref_id = '1'")
    conn.commit()
    with pytest.raises(HubUnavailable):
        r.search_vector(array.array("f", [1.0, 0.0, 0.0]), None, 10, None)


def test_kind_and_paper_id_filters_apply(conn):
    _fill_with(conn, {
        "claim": array.array("f", [1.0, 0.0, 0.0]),
        "method": array.array("f", [1.0, 0.0, 0.0]),
        "prose": array.array("f", [1.0, 0.0, 0.0]),
    })
    r = DenseRetriever(conn, MODEL, doc_template_for(MODEL))
    hits = r.search_vector(array.array("f", [1.0, 0.0, 0.0]), "method", 10, None)
    assert [h.kind for h in hits] == ["method"]
    hits = r.search_vector(array.array("f", [1.0, 0.0, 0.0]), None, 10, 999)
    assert hits == []


def test_a_row_changed_after_construction_fails_the_next_call(conn):
    """The cached vectors are the ones checked (D157): construction snapshots once, but every call
    re-verifies the snapshot against the live spine."""
    _fill_with(conn, {
        "claim": array.array("f", [1.0, 0.0, 0.0]),
        "method": array.array("f", [0.0, 1.0, 0.0]),
        "prose": array.array("f", [0.9, 0.1, 0.0]),
    })
    r = DenseRetriever(conn, MODEL, doc_template_for(MODEL))
    r.search_vector(array.array("f", [1.0, 0.0, 0.0]), None, 10, None)  # fine while in sync
    conn.execute("UPDATE claim SET text = 'changed after construction' WHERE id = 1")
    conn.execute(
        "UPDATE spine_fts SET text = 'changed after construction' WHERE kind = 'claim' AND ref_id = '1'"
    )
    conn.commit()
    with pytest.raises(HubUnavailable):
        r.search_vector(array.array("f", [1.0, 0.0, 0.0]), None, 10, None)


def test_a_spine_row_deleted_after_load_fails_closed(conn):
    """R13 / D157: a snapshot row whose spine row is gone would still be served; any mismatch,
    deletion included, fails closed."""
    _fill_with(conn, {k: array.array("f", [1.0, 0.0, 0.0]) for k in ("claim", "method", "prose")})
    r = DenseRetriever(conn, MODEL, doc_template_for(MODEL))
    conn.execute("DELETE FROM prose WHERE rowid = (SELECT min(rowid) FROM prose)")
    conn.commit()
    with pytest.raises(HubUnavailable, match="1 deleted"):
        r.search_vector(array.array("f", [1.0, 0.0, 0.0]), None, 10, None)


@pytest.mark.parametrize(("decision", "visible"), [(None, False), ("release", True), ("drop", False)])
def test_a_held_or_dropped_paper_is_absent_from_dense_hits(conn, decision, visible):
    """D187: read per call, not at `_load`, so a hold written after construction still applies and
    coverage is unaffected."""
    _fill_with(conn, {
        "claim": array.array("f", [1.0, 0.0, 0.0]),
        "method": array.array("f", [0.0, 1.0, 0.0]),
        "prose": array.array("f", [0.9, 0.1, 0.0]),
    })
    r = DenseRetriever(conn, MODEL, doc_template_for(MODEL))
    hold(conn, conn.execute("SELECT id FROM paper").fetchone()[0], decision)
    assert bool(r.search_vector(array.array("f", [1.0, 0.0, 0.0]), None, 10, None)) is visible
