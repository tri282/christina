"""D47 option B: the `consolidate`-entry graph path — `load_consolidate_entry`, and `persist`'s
replace/eval branches: spine untouched, only one paper's findings
replaced, an eval run writes nothing.
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

import pytest

from src.hub.db import open_hub
from src.hub.models import ClaimInput, FindingInput
from src.hub.read import verify_hub
from src.hub.runs import start_run
from src.ingest import nodes
from src.ingest.graph import run_ingest
from src.ingest.state import RunState
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import Executor
from src.providers.fake import FakeProvider
from test.test_write import PASS_SCREEN

PDF = Path("data/probe/attention.pdf")


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    yield c
    c.close()


def _persisted_paper(conn, *, run_id: str, target: str) -> int:
    """A paper with 3 claims, committed the ordinary way, so its ids and spans are real."""
    start_run(conn, run_id=run_id, kind="ingest", target=target, config_version="c1",
              prompt_set_version="p1", code_rev="abc")
    s = asyncio.run(nodes.fetch(RunState(run_id=run_id, target=target, source="local", source_format="pdf"), path=PDF))
    s.sha256 = hashlib.sha256(target.encode()).hexdigest()  # distinct papers need distinct sha256 (UNIQUE)
    nodes.parse(s, path=PDF)
    span_text = s.spans[0].text
    s.claims = [
        ClaimInput(span_text[:40], "assertion", 0),
        ClaimInput(span_text[10:60], "assertion", 0),
        ClaimInput(span_text[20:80], "assertion", 0),
    ]
    nodes.scan(s)
    s.screen = PASS_SCREEN
    nodes.persist(s, conn)
    return s.paper_id


def _spine_counts(conn, paper_id: int) -> tuple[int, int, int, int]:
    row = conn.execute(
        "SELECT "
        "(SELECT count(*) FROM claim WHERE paper_id = ?) AS claims, "
        "(SELECT count(*) FROM method WHERE paper_id = ?) AS methods, "
        "(SELECT count(*) FROM mention WHERE paper_id = ?) AS mentions, "
        "(SELECT count(*) FROM span WHERE paper_id = ?) AS spans",
        (paper_id, paper_id, paper_id, paper_id),
    ).fetchone()
    return (row["claims"], row["methods"], row["mentions"], row["spans"])


def test_load_consolidate_entry_reads_the_persisted_claims_in_id_order(conn):
    paper_id = _persisted_paper(conn, run_id="r1", target="t1.pdf")
    state = nodes.load_consolidate_entry(conn, paper_id, run_id="r2")
    assert state.entry == "consolidate"
    assert state.paper_id == paper_id
    assert len(state.claim_texts) == 3
    claim_rows = conn.execute("SELECT text FROM claim WHERE paper_id = ? ORDER BY id", (paper_id,)).fetchall()
    assert state.claim_texts == [r["text"] for r in claim_rows]


def test_ingest_kind_replace_branch_touches_only_this_papers_findings_and_no_spine_row(conn):
    p1 = _persisted_paper(conn, run_id="r1", target="t1.pdf")
    p2 = _persisted_paper(conn, run_id="r2", target="t2.pdf")
    before_p1, before_p2 = _spine_counts(conn, p1), _spine_counts(conn, p2)

    start_run(conn, run_id="c1", kind="ingest", target=f"paper:{p1}", config_version="c1",
              prompt_set_version="p1", code_rev="abc")
    state = nodes.load_consolidate_entry(conn, p1, run_id="c1")
    state.findings = [FindingInput("a finding", "synthesized", "result", "cr3", [0, 1], None)]
    nodes.persist(state, conn)

    assert _spine_counts(conn, p1) == before_p1
    assert _spine_counts(conn, p2) == before_p2
    assert conn.execute("SELECT count(*) AS n FROM finding WHERE paper_id = ?", (p1,)).fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM finding WHERE paper_id = ?", (p2,)).fetchone()["n"] == 0
    assert verify_hub(conn) == []

    # a second consolidate-entry run replaces, never appends
    start_run(conn, run_id="c2", kind="ingest", target=f"paper:{p1}", config_version="c1",
              prompt_set_version="p1", code_rev="abc")
    state2 = nodes.load_consolidate_entry(conn, p1, run_id="c2")
    state2.findings = [FindingInput("a different finding", "synthesized", "result", "cr3", [1, 2], None)]
    nodes.persist(state2, conn)
    rows = conn.execute("SELECT text, run_id FROM finding WHERE paper_id = ?", (p1,)).fetchall()
    assert [r["text"] for r in rows] == ["a different finding"]
    assert rows[0]["run_id"] == "c2"


def test_eval_kind_writes_no_finding_row(conn):
    p1 = _persisted_paper(conn, run_id="r1", target="t1.pdf")
    start_run(conn, run_id="e1", kind="eval", target=f"paper:{p1}", config_version="c1",
              prompt_set_version="p1", code_rev="abc", eval_arm="digest")
    state = nodes.load_consolidate_entry(conn, p1, run_id="e1")
    state.run_kind = "eval"
    state.eval_arm = "digest"
    state.findings = [FindingInput("would-be finding", "synthesized", "result", "cr3", [0, 1], None)]
    nodes.persist(state, conn)
    assert conn.execute("SELECT count(*) AS n FROM finding").fetchone()["n"] == 0


def test_a_partial_paper_carries_status_into_the_entry_state(conn):
    paper_id = _persisted_paper(conn, run_id="r1", target="t1.pdf")
    conn.execute("UPDATE paper SET status = 'partial' WHERE id = ?", (paper_id,))
    conn.commit()
    state = nodes.load_consolidate_entry(conn, paper_id, run_id="r2")
    assert state.status == "partial"


def test_full_graph_run_at_consolidate_entry_leaves_the_spine_untouched(conn, tmp_path):
    paper_id = _persisted_paper(conn, run_id="r1", target="t1.pdf")
    before = _spine_counts(conn, paper_id)

    provider = FakeProvider(authority_role="system")
    executor = Executor(
        run_id="g1", providers={"cheap": provider, "deep": provider},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=50, max_wall_s=60.0, max_tokens=200_000, max_usd=None), process=SpendCeiling(100.0)),
    )
    start_run(conn, run_id="g1", kind="ingest", target=f"paper:{paper_id}", config_version="c1",
              prompt_set_version="p1", code_rev="abc")
    state = nodes.load_consolidate_entry(conn, paper_id, run_id="g1")

    result = asyncio.run(
        run_ingest(
            state, conn, executor, checkpoint_path=tmp_path / "checkpoints.db",
            char_floor=500, char_ceiling=12_000, temperature=0.0, max_output_tokens=512,
            fanout_limit=2, consolidate_max_output_tokens=1024, look_at=0.1, hold_at=0.5,
        )
    )

    assert result.paper_id == paper_id
    assert _spine_counts(conn, paper_id) == before
    assert verify_hub(conn) == []
    for step in executor.steps:
        if step.tool.startswith("model.complete"):
            assert step.tier == "deep"
            assert step.prompt_id is not None
