"""Write-side guarantees: one transaction, keystone refused before insert, entity convergence."""

from __future__ import annotations

import sqlite3
from dataclasses import replace

import pytest

from src.hub.db import open_hub
from src.hub.models import (
    ClaimInput,
    DocTextInput,
    IngestRecord,
    KeystoneViolation,
    MentionInput,
    MethodInput,
    PaperInput,
    ProseInput,
    SpanInput,
)
from src.hub.write import delete_paper, persist

BUSY_TIMEOUT_MS = 5_000
DOC = "Attention is all you need. We propose the Transformer, a model based on attention."


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS)
    yield c
    c.close()


def record(*, sha256: str = "a" * 64, doc: str = DOC, claim_text: str | None = None) -> IngestRecord:
    span_text = doc[0:26]
    return IngestRecord(
        paper=PaperInput(
            source="local",
            source_id="attention.pdf",
            source_format="pdf",
            title="Attention Is All You Need",
            year=2017,
            sha256=sha256,
            status="complete",
        ),
        doc_text=DocTextInput(text=doc, extractor="pypdfium2", extractor_version="5.13.0"),
        spans=[SpanInput("page", "p. 1", 0, len(span_text), span_text)],
        claims=[ClaimInput(claim_text or "Attention suffices.", "assertion", 0, 0, 26)],
        methods=[MethodInput("Transformer", "An attention-based sequence model.", 0, 5, 20)],
        mentions=[MentionInput("Transformer", "model", "the Transformer", 0, 5, 12)],
        prose=[ProseInput("summary", "A summary of the paper.")],
    )


def test_persist_writes_the_whole_spine(conn):
    paper_id = persist(conn, record())
    counts = {
        table: conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
        for table in ("paper", "doc_text", "span", "claim", "method", "mention", "prose", "entity")
    }
    assert counts == dict.fromkeys(counts, 1)
    assert conn.execute("SELECT chars FROM doc_text WHERE paper_id = ?", (paper_id,)).fetchone()[0] == len(DOC)


def test_a_span_that_does_not_slice_doc_text_is_refused_before_any_write(conn):
    bad = IngestRecord(
        paper=record().paper,
        doc_text=DocTextInput(text=DOC, extractor="pypdfium2", extractor_version="5.13.0"),
        spans=[SpanInput("page", "p. 1", 0, 5, "WRONG")],
    )
    with pytest.raises(KeystoneViolation):
        persist(conn, bad)
    assert conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == 0


def test_a_rows_own_extent_is_stored_next_to_its_span(conn):
    """P1-F7: a page-sized span cannot locate a sentence, so each row carries its own extent."""
    persist(conn, record())
    row = conn.execute("SELECT char_start, char_end FROM claim").fetchone()
    assert (row["char_start"], row["char_end"]) == (0, 26)
    mention = conn.execute("SELECT char_start, char_end FROM mention").fetchone()
    assert (mention["char_start"], mention["char_end"]) == (5, 12)


def test_a_mention_that_never_anchored_keeps_a_null_extent(conn):
    """A surface form that cannot be located still belongs to its section, with no extent."""
    unanchored = replace(record(), mentions=[MentionInput("Transformer", "model", "the Transformer", 0)])
    persist(conn, unanchored)
    row = conn.execute("SELECT char_start, char_end FROM mention").fetchone()
    assert (row["char_start"], row["char_end"]) == (None, None)


def test_an_extent_outside_its_span_is_refused_before_any_write(conn):
    """The extent must sit inside the span it cites, or the citation is to the wrong place."""
    bad = replace(record(), claims=[ClaimInput("Attention suffices.", "assertion", 0, 20, 60)])
    with pytest.raises(KeystoneViolation, match="not inside its span"):
        persist(conn, bad)
    assert conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == 0


def test_a_failed_persist_leaves_nothing_behind(conn):
    persist(conn, record(sha256="b" * 64))
    with pytest.raises(sqlite3.IntegrityError):
        persist(conn, record(sha256="b" * 64))  # duplicate sha256
    assert conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM span").fetchone()["n"] == 1


def test_replace_is_one_delete_and_reinsert(conn):
    persist(conn, record())
    persist(conn, record(claim_text="Attention is sufficient."), replace=True)
    assert conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM span").fetchone()["n"] == 1
    assert conn.execute("SELECT text FROM claim").fetchone()["text"] == "Attention is sufficient."


def test_replace_may_reuse_the_old_paper_id(conn):
    """paper.id has no AUTOINCREMENT, so a replaced paper can inherit the deleted row's id.

    Harmless: identity across a replace is sha256 (D36 anchors on it) and every reference to
    paper.id cascades. Asserted so the behavior is a decision, not a surprise.
    """
    first = persist(conn, record())
    second = persist(conn, record(claim_text="Attention is sufficient."), replace=True)
    assert second == first


def test_two_papers_converge_on_one_entity(conn):
    persist(conn, record(sha256="c" * 64))
    persist(conn, record(sha256="d" * 64))
    assert conn.execute("SELECT count(*) AS n FROM entity").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM mention").fetchone()["n"] == 2


def test_delete_paper_reports_whether_it_removed_anything(conn):
    persist(conn, record(sha256="e" * 64))
    assert delete_paper(conn, "e" * 64) is True
    assert delete_paper(conn, "e" * 64) is False


def test_persist_holds_the_write_lock_immediately(conn, tmp_path):
    """A second connection must not be able to interleave a write mid-persist (P0-F5)."""
    conn.execute("BEGIN IMMEDIATE")
    other = open_hub(tmp_path / "hub.db", busy_timeout_ms=100)
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        persist(other, record(sha256="f" * 64))
    conn.rollback()
    other.close()
