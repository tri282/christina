"""Read-side guarantees: the span resolver and the integrity sweep C5 calls."""

from __future__ import annotations

import dataclasses
import re

import pytest

from src.hub.db import open_hub
from src.hub.models import KeystoneViolation
from src.hub.read import (
    BASE_ARXIV_ID,
    AliasError,
    get_claims,
    get_doc_text,
    get_paper,
    get_paper_by_sha256,
    get_spans,
    hub_arxiv_ids,
    list_papers,
    resolve_span,
    verify_hub,
)
from src.hub.write import persist
from test.test_write import DOC, hold, ingest_run, record

BUSY_TIMEOUT_MS = 5_000


@pytest.fixture
def hub(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    paper_id = persist(conn, record(), run_id=ingest_run(conn))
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


@pytest.mark.parametrize(("decision", "visible"), [(None, False), ("release", True), ("drop", False)])
def test_list_papers_excludes_a_held_or_dropped_paper(hub, decision, visible):
    """D187: the same predicate as search, on the listing path."""
    conn, paper_id = hub
    hold(conn, paper_id, decision)
    papers, _ = list_papers(conn, limit=10)
    assert ([p.paper.id for p in papers] == [paper_id]) is visible
    matched, _ = list_papers(conn, limit=10, query="attention")
    assert bool(matched) is visible


def test_a_hold_on_other_bytes_under_a_reused_id_hides_nothing(hub):
    """`ingest --replace` can reuse a paper id; a hold belongs to the sha256 it was taken on."""
    conn, paper_id = hub
    hold(conn, paper_id, "drop", sha256="f" * 64)
    papers, _ = list_papers(conn, limit=10)
    assert [p.paper.id for p in papers] == [paper_id]


# --- D195: base arXiv ids already in the hub ------------------------------------------------------------


def _arxiv_paper(conn, source_id: str, sha: str) -> int:
    rec = record(sha256=sha)
    rec = dataclasses.replace(rec, paper=dataclasses.replace(rec.paper, source="arxiv", source_id=source_id))
    return persist(conn, rec, run_id=ingest_run(conn))


def test_hub_arxiv_ids_strips_versions_and_includes_held_and_dropped(hub, tmp_path):
    conn, _local = hub
    _arxiv_paper(conn, "arxiv:1706.03762v5", "b" * 64)
    _arxiv_paper(conn, "https://arxiv.org/abs/hep-th/9901001v2", "c" * 64)
    hold(conn, _arxiv_paper(conn, "2005.11401", "d" * 64), None)
    hold(conn, _arxiv_paper(conn, "1409.3215", "e" * 64), "drop")
    assert hub_arxiv_ids(conn, tmp_path / "aliases.json") == {
        "1706.03762", "hep-th/9901001", "2005.11401", "1409.3215",
    }


def test_hub_arxiv_ids_merges_the_alias_file(hub, tmp_path):
    conn, _ = hub
    aliases = tmp_path / "aliases.json"
    aliases.write_text('{\n  "' + "a" * 64 + '": "2408.03314"\n}\n')
    assert hub_arxiv_ids(conn, aliases) == {"2408.03314"}


@pytest.mark.parametrize(("text", "line"), [
    ('{\n  "' + "a" * 64 + '": "2408.03314",\n  "' + "b" * 64 + '": "2408.03314v2"\n}', 3),
    ('{\n  "' + "a" * 64 + '": "2408.03314",\n  "not-a-sha": "1706.03762"\n}', 3),
    ('{\n  "' + "a" * 64 + '": 1706\n}', 2),
    ('{\n  "' + "a" * 64 + '": "2408.03314",\n', 3),
])
def test_a_malformed_alias_entry_is_refused_with_its_line(hub, tmp_path, text, line):
    conn, _ = hub
    aliases = tmp_path / "aliases.json"
    aliases.write_text(text)
    with pytest.raises(AliasError, match=rf"aliases.json:{line}:"):
        hub_arxiv_ids(conn, aliases)


def test_the_hub_base_id_pattern_is_the_fetcher_s_id_without_its_version():
    from src.providers.arxiv import _ID

    assert _ID == rf"(?:{BASE_ARXIV_ID})(?:v\d+)?"
    assert re.fullmatch(BASE_ARXIV_ID, "1706.03762") and not re.fullmatch(BASE_ARXIV_ID, "1706.03762v1")
