"""Read-side guarantees: the span resolver and the integrity sweep C5 calls."""

from __future__ import annotations

import pytest

from src.hub.db import open_hub
from src.hub.models import KeystoneViolation
from src.hub.read import (
    get_claims,
    get_doc_text,
    get_paper,
    get_paper_by_sha256,
    get_spans,
    resolve_span,
    verify_hub,
)
from src.hub.write import persist
from test.test_write import DOC, record

BUSY_TIMEOUT_MS = 5_000


@pytest.fixture
def hub(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    paper_id = persist(conn, record())
    yield conn, paper_id
    conn.close()


def test_resolve_span_returns_the_live_slice(hub):
    conn, _ = hub
    span_id = conn.execute("SELECT id FROM span").fetchone()["id"]
    assert resolve_span(conn, span_id) == DOC[0:26]


def test_resolve_span_raises_when_doc_text_no_longer_matches(hub):
    conn, paper_id = hub
    span_id = conn.execute("SELECT id FROM span").fetchone()["id"]
    # Only a corrupted hub can reach this state; the schema CHECK covers length, not content.
    conn.execute("UPDATE doc_text SET text = ?, chars = ? WHERE paper_id = ?", ("x" * len(DOC), len(DOC), paper_id))
    with pytest.raises(KeystoneViolation):
        resolve_span(conn, span_id)


def test_resolve_span_raises_on_an_unknown_id(hub):
    conn, _ = hub
    with pytest.raises(LookupError):
        resolve_span(conn, 9999)


def test_readers_return_what_was_written(hub):
    conn, paper_id = hub
    paper = get_paper(conn, paper_id)
    assert paper is not None and paper.title == "Attention Is All You Need"
    assert get_paper_by_sha256(conn, "a" * 64) == paper
    assert get_paper(conn, 9999) is None
    assert len(get_spans(conn, paper_id)) == 1
    assert len(get_claims(conn, paper_id)) == 1
    assert get_doc_text(conn, paper_id) == DOC


def test_verify_hub_is_clean_after_a_normal_ingest(hub):
    conn, _ = hub
    assert verify_hub(conn) == []


def test_verify_hub_catches_a_span_that_stopped_slicing(hub):
    conn, paper_id = hub
    conn.execute("UPDATE doc_text SET text = ?, chars = ? WHERE paper_id = ?", ("x" * len(DOC), len(DOC), paper_id))
    assert any("does not slice" in p for p in verify_hub(conn))


def test_verify_hub_catches_a_stale_fts_row(hub):
    conn, _ = hub
    conn.execute("INSERT INTO spine_fts (text, kind, ref_id, paper_id) VALUES ('ghost', 'claim', 999, 1)")
    assert any("spine_fts claim" in p for p in verify_hub(conn))
