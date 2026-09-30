"""D126: the post-ingest audit is a pure read over hub rows. Never a model call, never a gate."""

from __future__ import annotations

from dataclasses import replace

import pytest

from src.hub.audit import AUDIT_VERSION, _classify_byte_inequality, audit_paper
from src.hub.db import open_hub
from src.hub.models import FindingInput
from src.hub.write import persist
from src.ingest.anchor import _HYPHENS as _ANCHOR_HYPHENS
from src.ingest.anchor import _MATH_SYMBOLS as _ANCHOR_MATH_SYMBOLS
from test.test_write import ingest_run, record

BUSY_TIMEOUT_MS = 5_000


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    yield c
    c.close()


def test_new_entities_exact_from_a_live_persist(conn):
    new_entities_out: list[int] = []
    paper_id = persist(conn, record(), new_entities_out=new_entities_out, run_id=ingest_run(conn))
    report = audit_paper(conn, paper_id, new_entities=new_entities_out[0])
    assert report["audit_version"] == AUDIT_VERSION
    assert report["new_entities"] == 1  # one mention, "Transformer"/model
    assert report["new_entities_basis"] == "exact"


def test_new_entities_heuristic_when_not_supplied(conn):
    paper_id = persist(conn, record(), run_id=ingest_run(conn))
    report = audit_paper(conn, paper_id)
    assert report["new_entities"] == 1
    assert report["new_entities_basis"] == "heuristic"


def test_a_second_paper_reusing_the_same_entity_adds_zero_new(conn):
    persist(conn, record(sha256="a" * 64), run_id=ingest_run(conn))
    new_entities_out: list[int] = []
    paper_id_2 = persist(conn, record(sha256="b" * 64), new_entities_out=new_entities_out, run_id=ingest_run(conn))
    # heuristic and exact now disagree: the entity is shared, so it belongs to no single paper alone
    assert new_entities_out[0] == 0
    report = audit_paper(conn, paper_id_2, new_entities=new_entities_out[0])
    assert report["new_entities"] == 0


def test_hidden_text_rows_are_reported(conn):
    paper_id = persist(conn, record(), run_id=ingest_run(conn))
    span_id = conn.execute("SELECT id FROM span WHERE paper_id = ?", (paper_id,)).fetchone()["id"]
    from src.hub.runs import start_run

    start_run(conn, run_id="r1", kind="ingest", target="x.pdf", config_version="c1", prompt_set_version="p1", code_rev="abc")
    conn.execute(
        "INSERT INTO suspect_span (span_id, run_id, rule, matched_text, severity, created_at) "
        "VALUES (?, 'r1', 'hidden_text', 'PLANTED-HIDDEN-TEXT', 'low', '2026-09-26T00:00:00Z')",
        (span_id,),
    )
    conn.commit()
    report = audit_paper(conn, paper_id)
    assert report["hidden_text"] == [{"span_id": span_id, "excerpt": "PLANTED-HIDDEN-TEXT"}]
    assert report["suspect_span_by_rule"] == {"hidden_text": 1}


def test_rejects_by_kind_is_reported(conn):
    from datetime import UTC, datetime

    paper_id = persist(conn, record(), run_id=ingest_run(conn))
    from src.hub.runs import start_run

    start_run(conn, run_id="r1", kind="ingest", target="x.pdf", config_version="c1", prompt_set_version="p1", code_rev="abc")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
        "VALUES (?, 'r1', 'reduce', 'duplicate_claim', '{}', 'dup', ?)",
        (paper_id, now),
    )
    conn.commit()
    report = audit_paper(conn, paper_id)
    assert report["rejects_by_kind"] == {"duplicate_claim": 1}


def test_findings_with_polarity_drift_are_reported(conn):
    """A verbatim finding's `text` must equal its canonical claim exactly (`_resolve_finding`), so a
    finding carrying a drift marker its support does not is `synthesized` over two claims."""
    from src.hub.models import ClaimInput
    from src.hub.runs import start_run
    from src.hub.write import replace_findings

    two_claim = replace(
        record(),
        claims=[
            ClaimInput("Attention suffices.", "assertion", 0, 0, 26),
            ClaimInput("Attention suffices.", "assertion", 0, 0, 26),
        ],
    )
    paper_id = persist(conn, two_claim, run_id=ingest_run(conn))
    claim_ids = [r["id"] for r in conn.execute("SELECT id FROM claim WHERE paper_id = ? ORDER BY id", (paper_id,)).fetchall()]

    start_run(conn, run_id="r1", kind="ingest", target="x.pdf", config_version="c1", prompt_set_version="p1", code_rev="abc")
    replace_findings(
        conn, paper_id, "r1", claim_ids,
        [FindingInput(
            text="The method fails to generalize.", kind="synthesized", role="result", rules_version="cr5",
            claim_indices=[0, 1], canonical_claim_index=None, title="Finding",
        )],
    )
    conn.commit()
    report = audit_paper(conn, paper_id)
    assert len(report["findings_with_polarity_drift"]) == 1
    assert "fails" in report["findings_with_polarity_drift"][0]["markers"]


#: `record()`'s claim spans `doc[0:26]` == "Attention is all you need." (its default `claim_text`,
#: "Attention suffices.", is already a different quote entirely - `other` by construction, so the
#: edge_punct/whitespace cases below give the claim a text derived from the real slice instead.


def test_claim_byte_inequality_edge_punct_is_classified(conn):
    """D127 follow-up: a claim missing its trailing period (one of `locate()`'s admitted edge folds)
    is `edge_punct`, not `other` - the common case measured on the hub (18/18, mostly 1 char)."""
    paper_id = persist(conn, record(claim_text="Attention is all you need"), run_id=ingest_run(conn))
    conn.commit()
    report = audit_paper(conn, paper_id)
    byte_ineq = report["claim_byte_inequality"]
    assert byte_ineq == {"total": 1, "edge_punct": 1, "whitespace": 0, "unicode": 0, "other": 0, "other_ids": []}


def test_claim_byte_inequality_whitespace_is_classified(conn):
    """A claim whose internal whitespace run differs from the slice is `whitespace`, not
    `edge_punct` (the difference is not at either edge)."""
    paper_id = persist(conn, record(claim_text="Attention is all  you need."), run_id=ingest_run(conn))
    conn.commit()
    report = audit_paper(conn, paper_id)
    byte_ineq = report["claim_byte_inequality"]
    assert byte_ineq == {"total": 1, "edge_punct": 0, "whitespace": 1, "unicode": 0, "other": 0, "other_ids": []}


def test_claim_byte_inequality_case_and_layout_together_is_unicode(conn):
    """au3: a re-cased quote that also differs in layout folds is `unicode`, not `other`."""
    paper_id = persist(conn, record(claim_text="ATTENTION IS ALL  YOU NEED"), run_id=ingest_run(conn))
    conn.commit()
    byte_ineq = audit_paper(conn, paper_id)["claim_byte_inequality"]
    assert byte_ineq == {"total": 1, "edge_punct": 0, "whitespace": 0, "unicode": 1, "other": 0, "other_ids": []}


def test_claim_byte_inequality_other_is_classified_and_ids_reported(conn):
    """D127: a changed word survives every fold this audit models - `other`, the class worth
    reading - counted but never a reject."""
    paper_id = persist(conn, record(claim_text="Attention is all we need."), run_id=ingest_run(conn))
    claim_id = conn.execute("SELECT id FROM claim WHERE paper_id = ?", (paper_id,)).fetchone()["id"]
    conn.commit()
    byte_ineq = audit_paper(conn, paper_id)["claim_byte_inequality"]
    assert byte_ineq == {"total": 1, "edge_punct": 0, "whitespace": 0, "unicode": 0, "other": 1, "other_ids": [claim_id]}


def test_audit_folds_mirror_anchor_folds():
    """D145: `src.hub.audit`'s local mirror of `src.ingest.anchor`'s math-symbol set and hyphen
    translation table must stay byte-identical to the copy `locate()` uses, since the two are
    kept as separate constants by the `src/hub/` layer rule (F6) rather than imported."""
    from src.hub.audit import _HYPHENS, _MATH_SYMBOLS

    assert _MATH_SYMBOLS == _ANCHOR_MATH_SYMBOLS
    assert _HYPHENS == _ANCHOR_HYPHENS


def test_classify_byte_inequality_math_space_is_whitespace():
    """D145, id 804 (paper 17): a line break inside a formula splits a math symbol from its
    operand with a space; folded away by au4's math-space fold, joining `whitespace`."""
    assert _classify_byte_inequality("√\ndk", "√dk") == "whitespace"


def test_classify_byte_inequality_math_symbol_gap_with_extra_space_is_whitespace():
    """D145, id 644 (paper 15): a math-alphanumeric slice with a stray space beside `/` folds to
    `whitespace` once the math-space fold runs before the unicode fold."""
    assert _classify_byte_inequality("\U0001d441 /\U0001d440", "\U0001d441/\U0001d440") == "whitespace"


def test_classify_byte_inequality_hyphen_variant_is_unicode():
    """D145, ids 1046/1047/1055 (paper 20): a non-ASCII hyphen (U+2011) folds to `-` under au4's
    hyphen translation, applied after NFKC + lower, joining `unicode`."""
    assert _classify_byte_inequality("well‑known", "well-known") == "unicode"
