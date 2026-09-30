"""D76's extract-acceptance report and D84's method-vs-gold counts. Both read-only off a hub built
with `persist`; one fixture paper covers the shapes each function branches on.
"""

from __future__ import annotations

import pytest

from eval.extract_acceptance import score_paper as score_acceptance
from eval.methods_vs_gold import score_paper as score_methods
from eval.score_recall import Anchor, GoldClaim
from src.hub.db import open_hub
from src.hub.models import (
    ClaimInput,
    DocTextInput,
    IngestRecord,
    MethodInput,
    PaperInput,
    SpanInput,
)
from src.hub.write import persist
from test.test_write import PASS_SCREEN, ingest_run

BUSY_TIMEOUT_MS = 5_000
SHA = "a" * 64
FMT = "pdf"
# claim 0 sits at [0, 17); method 0 duplicates it exactly; method 1 covers gold g3 alone (missed).
DOC = "Sentence A there. Sentence B here. Sentence C alone."


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    yield c
    c.close()


def _span(text: str) -> tuple[int, int]:
    start = DOC.index(text)
    return start, start + len(text)


@pytest.fixture
def paper_id(conn) -> int:
    span_text = DOC
    a_start, a_end = _span("Sentence A there.")
    record = IngestRecord(
        paper=PaperInput(
            source="local", source_id="x.pdf", source_format=FMT, title="T", year=2020,
            sha256=SHA, status="complete",
        ),
        doc_text=DocTextInput(text=DOC, extractor="pypdfium2", extractor_version="5.13.0"),
        spans=[SpanInput("page", "p. 1", 0, len(span_text), span_text)],
        claims=[ClaimInput("Sentence A there.", "assertion", 0, a_start, a_end)],
        methods=[
            # method 0: same extent as the claim -> method_dup.
            MethodInput("Widget", "Sentence A there.", 0, a_start, a_end),
            # method 1: a mechanism the claim bar never captured -> covers g3 (method-only).
            MethodInput("Gadget", "Sentence C alone.", 0, *_span("Sentence C alone.")),
        ],
        screen=PASS_SCREEN,
    )
    return persist(conn, record, run_id=ingest_run(conn))


def _gold(gold_id: str, text: str, *, idea: str | None) -> GoldClaim:
    start, end = _span(text)
    return GoldClaim(
        gold_id=gold_id, text=text, merge_group=None,
        anchors=[Anchor(source_format=FMT, paper_sha256=SHA, char_start=start, char_end=end)],
        idea=idea,
    )


# g1 -> covered by the claim; g2 -> unreachable (never extracted anywhere); g3 -> covered only by
# a method, its own idea unit.
GOLD = [
    _gold("g1-missed-01", "Sentence A there.", idea="i1"),
    _gold("g2", "Sentence B here.", idea="i2"),
    _gold("g3", "Sentence C alone.", idea="i3"),
]


def test_extract_acceptance_reports_reachable_and_matched(conn, paper_id):
    row = score_acceptance(conn, paper_id, GOLD)
    assert row.reachable_ideas == 1  # only i1 has a member the claim covers
    assert row.ideas_total == 3
    assert row.gold_matched == 1
    assert row.gold_total == 3


def test_extract_acceptance_counts_missed_prefixed_claims_separately(conn, paper_id):
    row = score_acceptance(conn, paper_id, GOLD)
    assert row.missed_total == 1
    assert row.missed_matched == 1  # g1-missed-01 is the one claim-covered gold row


def test_extract_acceptance_unresolvable_span_defaults_to_zero_with_no_rejects(conn, paper_id):
    row = score_acceptance(conn, paper_id, GOLD)
    assert row.unresolvable_span == 0
    assert row.proposed_claims is None  # no rejects row for this paper -> no run_id to trace


def test_methods_vs_gold_flags_a_method_only_idea(conn, paper_id):
    row = score_methods(conn, paper_id, GOLD)
    assert row.method_only_ideas == 1  # i3 (g3) has a method extent, no claim extent
    assert row.method_only_members == 1
    assert row.gold_members_with_idea == 3


def test_methods_vs_gold_counts_a_duplicate_extent(conn, paper_id):
    row = score_methods(conn, paper_id, GOLD)
    assert row.method_rows == 2
    assert row.method_dup == 1  # method 0 shares claim 0's exact extent
