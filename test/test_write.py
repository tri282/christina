"""Write-side guarantees: one transaction, keystone refused before insert, entity convergence."""

from __future__ import annotations

import sqlite3
from dataclasses import replace

import pytest

from src.hub.db import open_hub
from src.hub.models import (
    ClaimInput,
    DocTextInput,
    FindingInput,
    IngestRecord,
    KeystoneViolation,
    MentionInput,
    MethodInput,
    PaperInput,
    ProseInput,
    ScreenRecord,
    ScreenRow,
    SpanInput,
)
from src.hub.runs import start_run
from src.hub.write import delete_paper, persist, replace_findings

BUSY_TIMEOUT_MS = 5_000
DOC = "Attention is all you need. We propose the Transformer, a model based on attention."


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    yield c
    c.close()


#: D187: every persisted record carries a screen result; this one passes on one Jev row.
PASS_SCREEN = ScreenRecord(rows=[ScreenRow(0, "jev", "typesafe/jev-1.13", "0" * 16, "scored", 0.0)])


def ingest_run(conn: sqlite3.Connection, run_id: str = "r-ingest") -> str:
    """The run row `span_screen.run_id` references; written once per hub."""
    if conn.execute("SELECT 1 FROM run WHERE id = ?", (run_id,)).fetchone() is None:
        start_run(conn, run_id=run_id, kind="ingest", target="attention.pdf",
                  config_version="c", prompt_set_version="p", code_rev="abc")
    return run_id


def hold(conn: sqlite3.Connection, paper_id: int, decision: str | None = None, *, sha256: str | None = None) -> None:
    """A `paper_hold` row for `paper_id` (D187); `decision` None is an open hold. `sha256` defaults
    to the paper's own."""
    conn.execute(
        "INSERT INTO paper_hold (paper_id, paper_sha256, run_id, reason, created_at, decision) "
        "VALUES (?, coalesce(?, (SELECT sha256 FROM paper WHERE id = ?)), 'r-ingest', 'score', "
        "'2026-09-30T00:00:00Z', ?)",
        (paper_id, sha256, paper_id, decision),
    )
    conn.commit()


def record(
    *, sha256: str = "a" * 64, doc: str = DOC, claim_text: str | None = None,
    screen: ScreenRecord | None = PASS_SCREEN,
) -> IngestRecord:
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
        screen=screen,
    )


def test_persist_writes_the_whole_spine(conn):
    paper_id = persist(conn, record(), run_id=ingest_run(conn))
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
        persist(conn, bad, run_id=ingest_run(conn))
    assert conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == 0


def test_a_rows_own_extent_is_stored_next_to_its_span(conn):
    """P1-F7: a page-sized span cannot locate a sentence, so each row carries its own extent."""
    persist(conn, record(), run_id=ingest_run(conn))
    row = conn.execute("SELECT char_start, char_end FROM claim").fetchone()
    assert (row["char_start"], row["char_end"]) == (0, 26)
    mention = conn.execute("SELECT char_start, char_end FROM mention").fetchone()
    assert (mention["char_start"], mention["char_end"]) == (5, 12)


def test_a_mention_that_never_anchored_keeps_a_null_extent(conn):
    """A surface form that cannot be located still belongs to its section, with no extent."""
    unanchored = replace(record(), mentions=[MentionInput("Transformer", "model", "the Transformer", 0)])
    persist(conn, unanchored, run_id=ingest_run(conn))
    row = conn.execute("SELECT char_start, char_end FROM mention").fetchone()
    assert (row["char_start"], row["char_end"]) == (None, None)


def test_an_extent_outside_its_span_is_refused_before_any_write(conn):
    """The extent must sit inside the span it cites, or the citation is to the wrong place."""
    bad = replace(record(), claims=[ClaimInput("Attention suffices.", "assertion", 0, 20, 60)])
    with pytest.raises(KeystoneViolation, match="not inside its span"):
        persist(conn, bad, run_id=ingest_run(conn))
    assert conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == 0


def test_a_failed_persist_leaves_nothing_behind(conn):
    persist(conn, record(sha256="b" * 64), run_id=ingest_run(conn))
    with pytest.raises(sqlite3.IntegrityError):
        persist(conn, record(sha256="b" * 64), run_id=ingest_run(conn))  # duplicate sha256
    assert conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM span").fetchone()["n"] == 1


def test_replace_is_one_delete_and_reinsert(conn):
    persist(conn, record(), run_id=ingest_run(conn))
    persist(conn, record(claim_text="Attention is sufficient."), replace=True, run_id=ingest_run(conn))
    assert conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM span").fetchone()["n"] == 1
    assert conn.execute("SELECT text FROM claim").fetchone()["text"] == "Attention is sufficient."


def test_replace_may_reuse_the_old_paper_id(conn):
    """paper.id has no AUTOINCREMENT, so a replaced paper can inherit the deleted row's id.

    Harmless: identity across a replace is sha256 (D36 anchors on it) and every reference to
    paper.id cascades. Asserted so the behavior is a decision, not a surprise.
    """
    first = persist(conn, record(), run_id=ingest_run(conn))
    second = persist(conn, record(claim_text="Attention is sufficient."), replace=True, run_id=ingest_run(conn))
    assert second == first


def test_two_papers_converge_on_one_entity(conn):
    persist(conn, record(sha256="c" * 64), run_id=ingest_run(conn))
    persist(conn, record(sha256="d" * 64), run_id=ingest_run(conn))
    assert conn.execute("SELECT count(*) AS n FROM entity").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM mention").fetchone()["n"] == 2


def test_delete_paper_reports_whether_it_removed_anything(conn):
    persist(conn, record(sha256="e" * 64), run_id=ingest_run(conn))
    assert delete_paper(conn, "e" * 64) is True
    assert delete_paper(conn, "e" * 64) is False


# --- findings (P1b B0) ------------------------------------------------------

def _run(conn: sqlite3.Connection, run_id: str = "r1") -> None:
    conn.execute(
        "INSERT INTO run (id, kind, target, started_at, status, config_version, prompt_set_version, code_rev) "
        "VALUES (?, 'ingest', 'x.pdf', '2026-09-15T00:00:00Z', 'running', 'c1', 'p1', 'abc-dirty')",
        (run_id,),
    )
    conn.commit()


def two_claim_record(*, sha256: str = "b" * 64) -> IngestRecord:
    """Two claims, no per-row extent (None skips the keystone extent-inside-span check): the point
    here is the finding path, not span anchoring, which test_persist_writes_the_whole_spine covers."""
    return IngestRecord(
        paper=PaperInput(
            source="local", source_id="attention.pdf", source_format="pdf",
            title="Attention Is All You Need", year=2017, sha256=sha256, status="complete",
        ),
        doc_text=DocTextInput(text=DOC, extractor="pypdfium2", extractor_version="5.13.0"),
        spans=[SpanInput("page", "p. 1", 0, len(DOC), DOC)],
        claims=[
            ClaimInput("Attention suffices.", "assertion", 0),
            ClaimInput("Attention is sufficient.", "assertion", 0),
        ],
        screen=PASS_SCREEN,
    )


def test_persist_writes_a_resolved_verbatim_finding(conn):
    _run(conn)
    finding = FindingInput(
        text="Attention suffices.", kind="verbatim", role="result", rules_version="cr3",
        claim_indices=[0, 1], canonical_claim_index=0, title="Attention suffices",
    )
    persist(conn, two_claim_record(), findings=[finding], run_id="r1")
    row = conn.execute("SELECT title, kind, role, rules_version, run_id FROM finding").fetchone()
    assert (row["title"], row["kind"], row["role"], row["rules_version"], row["run_id"]) == (
        "Attention suffices", "verbatim", "result", "cr3", "r1",
    )
    assert conn.execute("SELECT count(*) FROM finding_claim").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM rejects").fetchone()[0] == 0


def test_persist_writes_a_single_claim_verbatim_finding(conn):
    """D61: the support floor is 1 for verbatim."""
    _run(conn)
    finding = FindingInput(
        text="Attention suffices.", kind="verbatim", role="result", rules_version="cr3",
        claim_indices=[0], canonical_claim_index=0,
    )
    persist(conn, two_claim_record(), findings=[finding], run_id="r1")
    assert conn.execute("SELECT count(*) FROM finding").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM finding_claim").fetchone()[0] == 1


def test_persist_rejects_a_verbatim_whose_text_differs_from_its_canonical(conn):
    """D61: verbatim text must be byte-equal to the canonical claim's text."""
    _run(conn)
    finding = FindingInput(
        text="Not what claim 0 says.", kind="verbatim", role="result", rules_version="cr3",
        claim_indices=[0, 1], canonical_claim_index=0,
    )
    persist(conn, two_claim_record(), findings=[finding], run_id="r1")
    assert conn.execute("SELECT count(*) FROM finding").fetchone()[0] == 0
    assert conn.execute("SELECT kind FROM rejects").fetchone()["kind"] == "verbatim_mismatch"


def test_persist_rejects_a_synthesized_finding_with_fewer_than_two_claims(conn):
    _run(conn)
    finding = FindingInput(text="x", kind="synthesized", role="result", rules_version="cr3", claim_indices=[0])
    persist(conn, two_claim_record(), findings=[finding], run_id="r1")
    assert conn.execute("SELECT count(*) FROM finding").fetchone()[0] == 0
    assert conn.execute("SELECT kind FROM rejects").fetchone()["kind"] == "unresolved_support"


def test_persist_rejects_a_finding_with_an_out_of_range_index(conn):
    _run(conn)
    finding = FindingInput(text="x", kind="synthesized", role="result", rules_version="cr3", claim_indices=[0, 5])
    persist(conn, two_claim_record(), findings=[finding], run_id="r1")
    assert conn.execute("SELECT count(*) FROM finding").fetchone()[0] == 0
    assert conn.execute("SELECT kind FROM rejects").fetchone()["kind"] == "unresolved_support"


def test_persist_rejects_a_verbatim_whose_canonical_is_not_in_support(conn):
    _run(conn)
    finding = FindingInput(
        text="x", kind="verbatim", role="result", rules_version="cr3",
        claim_indices=[0, 1], canonical_claim_index=None,
    )
    persist(conn, two_claim_record(), findings=[finding], run_id="r1")
    assert conn.execute("SELECT count(*) FROM finding").fetchone()[0] == 0
    assert conn.execute("SELECT kind FROM rejects").fetchone()["kind"] == "unresolved_support"


def test_persist_findings_requires_a_run_id(conn):
    finding = FindingInput(text="x", kind="synthesized", role="result", rules_version="cr3", claim_indices=[0, 1])
    with pytest.raises(ValueError, match="run_id"):
        persist(conn, two_claim_record(), findings=[finding])


def test_a_second_finding_claim_row_for_one_claim_is_an_integrity_error(conn):
    """D63's backstop: the unique index on finding_claim.claim_id, not trusted app code."""
    _run(conn)
    paper_id = persist(conn, two_claim_record(), run_id=ingest_run(conn))
    claim_ids = [r["id"] for r in conn.execute("SELECT id FROM claim ORDER BY id").fetchall()]
    first_id = conn.execute(
        "INSERT INTO finding (paper_id, text, kind, role, rules_version, run_id, canonical_claim_id) "
        "VALUES (?, 'a', 'verbatim', 'result', 'cr3', 'r1', ?)", (paper_id, claim_ids[0]),
    ).lastrowid
    conn.execute("INSERT INTO finding_claim (finding_id, claim_id) VALUES (?, ?)", (first_id, claim_ids[0]))
    conn.commit()

    second_id = conn.execute(
        "INSERT INTO finding (paper_id, text, kind, role, rules_version, run_id, canonical_claim_id) "
        "VALUES (?, 'b', 'verbatim', 'result', 'cr3', 'r1', ?)", (paper_id, claim_ids[1]),
    ).lastrowid
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO finding_claim (finding_id, claim_id) VALUES (?, ?)", (second_id, claim_ids[0]))


def test_replace_findings_touches_only_finding_tables(conn):
    """D47 (B): the consolidate-entry replace branch deletes and rewrites only that paper's findings."""
    _run(conn, "r1")
    _run(conn, "r2")
    paper_id = persist(conn, two_claim_record(), run_id=ingest_run(conn))
    claim_ids = [r["id"] for r in conn.execute("SELECT id FROM claim ORDER BY id").fetchall()]

    first = FindingInput(
        text="Attention suffices.", kind="verbatim", role="result", rules_version="cr3",
        claim_indices=[0, 1], canonical_claim_index=0,
    )
    replace_findings(conn, paper_id, "r1", claim_ids, [first])
    assert conn.execute("SELECT count(*) FROM finding").fetchone()[0] == 1

    before_spine = {
        table: conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
        for table in ("paper", "span", "claim")
    }
    second = FindingInput(
        text="Attention is sufficient.", kind="verbatim", role="result", rules_version="cr3",
        claim_indices=[0, 1], canonical_claim_index=1,
    )
    replace_findings(conn, paper_id, "r2", claim_ids, [second])
    after_spine = {
        table: conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
        for table in ("paper", "span", "claim")
    }
    assert after_spine == before_spine
    assert conn.execute("SELECT count(*) FROM finding").fetchone()[0] == 1
    assert conn.execute("SELECT run_id FROM finding").fetchone()["run_id"] == "r2"


def test_persist_holds_the_write_lock_immediately(conn, tmp_path):
    """A second connection must not be able to interleave a write mid-persist (P0-F5)."""
    conn.execute("BEGIN IMMEDIATE")
    other = open_hub(tmp_path / "hub.db", busy_timeout_ms=100, role="dev")
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        persist(other, record(sha256="f" * 64), run_id="r-unwritten")
    conn.rollback()
    other.close()


# --- screen (D187) ----------------------------------------------------------

HELD_SCREEN = ScreenRecord(
    rows=[ScreenRow(0, "jev", "typesafe/jev-1.13", "0" * 16, "scored", 0.3),
          ScreenRow(0, "second", "deepseek", "1" * 16, "flag")],
    hold_reason="second_look",
)


def test_persist_writes_the_scores_and_the_hold_with_the_paper(conn):
    paper_id = persist(conn, record(screen=HELD_SCREEN), run_id=ingest_run(conn))
    rows = conn.execute("SELECT span_id, run_id, stage, p, outcome FROM span_screen ORDER BY stage").fetchall()
    span_id = conn.execute("SELECT id FROM span WHERE paper_id = ?", (paper_id,)).fetchone()[0]
    assert [tuple(r) for r in rows] == [(span_id, "r-ingest", "jev", 0.3, "scored"), (span_id, "r-ingest", "second", None, "flag")]
    hold = conn.execute("SELECT paper_id, paper_sha256, run_id, reason, decision FROM paper_hold").fetchone()
    assert tuple(hold) == (paper_id, "a" * 64, "r-ingest", "second_look", None)


def test_a_failure_after_the_spine_insert_leaves_neither_scores_nor_hold(conn):
    bad = record(screen=ScreenRecord(rows=HELD_SCREEN.rows, hold_reason="not-a-reason"))
    with pytest.raises(sqlite3.IntegrityError):
        persist(conn, bad, run_id=ingest_run(conn))
    for table in ("paper", "span", "span_screen", "paper_hold"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table


def test_an_unscreened_record_is_refused_before_any_write(conn):
    with pytest.raises(ValueError, match="unscreened"):
        persist(conn, record(screen=None), run_id=ingest_run(conn))
    assert conn.execute("SELECT count(*) FROM paper").fetchone()[0] == 0


def test_a_screen_result_requires_a_run_id(conn):
    with pytest.raises(ValueError, match="run_id"):
        persist(conn, record())


def test_replace_keeps_the_old_hold_and_writes_a_new_one_for_the_new_paper(conn):
    first = persist(conn, record(screen=HELD_SCREEN), run_id=ingest_run(conn))
    # Not the max id: SQLite reuses a deleted max rowid (`paper.id` has no AUTOINCREMENT).
    persist(conn, record(sha256="b" * 64), run_id=ingest_run(conn))
    second = persist(conn, record(screen=HELD_SCREEN), replace=True, run_id=ingest_run(conn))
    assert first != second
    holds = conn.execute("SELECT paper_id FROM paper_hold ORDER BY id").fetchall()
    assert [h[0] for h in holds] == [first, second]
    # The old paper's rows cascaded with its spans; the other paper's one row stays.
    assert conn.execute("SELECT count(*) FROM span_screen").fetchone()[0] == 3
