"""The graph end to end on the fake adapter: anchored output, dedupe, and the budget trip."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from src.hub.db import open_hub
from src.hub.read import resolve_span, verify_hub
from src.hub.retriever import Fts5Retriever
from src.hub.runs import append_steps, finish_run, get_run, get_steps, start_run
from src.ingest.graph import run_ingest
from src.ingest.state import RunState
from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import Executor
from src.mediation.trace import totals_from_steps
from src.providers.fake import FakeProvider

PDF = Path("data/probe/attention.pdf")
RUN_ID = "run-1"


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000)
    yield c
    c.close()


def ingest(conn, *, max_tokens: int = 200_000, replace: bool = False, run_id: str = RUN_ID) -> tuple[RunState, Executor]:
    provider = FakeProvider()
    executor = Executor(
        run_id=run_id,
        providers={"cheap": provider, "deep": provider},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=200, max_wall_s=120.0, max_tokens=max_tokens, max_usd=None)),
    )
    state = RunState(run_id=run_id, target=str(PDF), source="local", source_format="pdf")
    start_run(conn, run_id=run_id, kind="ingest", target=str(PDF), config_version="c1",
              prompt_set_version="p1", code_rev="abc", rate_card="2026-09-15")
    # run_ingest returns a NEW state: LangGraph works on copies, so the object passed in stays stale.
    state = asyncio.run(
        run_ingest(state, conn, executor, path=PDF, char_floor=500, char_ceiling=12_000,
                   temperature=0.0, max_output_tokens=512, replace=replace)
    )
    append_steps(conn, executor.steps)
    finish_run(conn, run_id, status=state.status, totals=totals_from_steps(executor.steps), partial=bool(state.holes))
    return state, executor


def test_a_full_ingest_lands_an_anchored_record(conn):
    state, _ = ingest(conn)
    assert state.paper_id is not None
    assert state.status == "complete"
    assert state.claims and state.prose
    assert verify_hub(conn) == []


def test_every_persisted_claim_resolves_to_its_span(conn):
    ingest(conn)
    for row in conn.execute("SELECT span_id FROM claim").fetchall():
        assert resolve_span(conn, row["span_id"])


def test_the_index_is_searchable_after_ingest(conn):
    ingest(conn)
    hits = Fts5Retriever(conn).search("attention", limit=5)
    assert hits
    assert any(h.citable for h in hits)
    assert all(h.span_id is None for h in hits if h.kind == "prose")


def test_every_model_call_left_a_step_row(conn):
    state, executor = ingest(conn)
    rows = get_steps(conn, RUN_ID)
    assert len(rows) == len(executor.steps) == 2 * len(state.sections)
    assert {r["tool"] for r in rows} == {"model.complete:deep", "model.complete:cheap"}
    assert all(r["checks_applied"] == "capability,budget" for r in rows)


def test_a_second_ingest_of_the_same_file_is_already_committed(conn):
    first, _ = ingest(conn)
    second, executor = ingest(conn, run_id="run-2")
    assert second.already_committed is True
    assert second.paper_id == first.paper_id
    assert executor.steps == []  # zero model calls, so zero tokens
    assert conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == 1


def test_replace_re_ingests_the_same_paper(conn):
    ingest(conn)
    claims_before = conn.execute("SELECT count(*) AS n FROM claim").fetchone()["n"]
    ingest(conn, replace=True, run_id="run-3")
    assert conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM claim").fetchone()["n"] == claims_before
    assert verify_hub(conn) == []


def test_a_budget_trip_degrades_rather_than_crashing(conn):
    """D24: the lease must deny and the run must end partial, with completed work persisted."""
    state, executor = ingest(conn, max_tokens=8_000)

    decisions = [s.decision for s in executor.steps]
    assert "deny:budget:tokens" in decisions
    assert decisions.count("deny:budget") >= 1
    assert state.holes
    assert state.status == "partial"

    run = get_run(conn, RUN_ID)
    assert run["status"] == "partial"
    assert run["partial"] == 1
    assert conn.execute("SELECT status FROM paper").fetchone()["status"] == "partial"
    assert conn.execute("SELECT count(*) AS n FROM claim").fetchone()["n"] > 0
    assert verify_hub(conn) == []


def test_a_denied_call_never_reached_the_provider(conn):
    _, executor = ingest(conn, max_tokens=8_000)
    denied = [s for s in executor.steps if s.decision.startswith("deny")]
    assert denied
    assert all(s.prompt_tokens is None for s in denied)


def test_every_model_step_records_which_prompt_produced_it(conn):
    """§IV.4: a metric taken under two prompt versions is two experiments wearing one name."""
    ingest(conn)
    rows = get_steps(conn, RUN_ID)
    assert {(r["prompt_id"], r["prompt_version"]) for r in rows} == {("extract", "4"), ("summarize", "1")}
    assert all(r["prompt_id"] is not None for r in rows)


def test_each_step_is_persisted_as_it_happens(conn):
    """A killed run must leave the trace it paid for: writing the list at the end loses everything."""
    seen: list[int] = []
    provider = FakeProvider()
    executor = Executor(
        run_id="run-live",
        providers={"cheap": provider, "deep": provider},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=200, max_wall_s=120.0, max_tokens=200_000, max_usd=None)),
    )
    start_run(conn, run_id="run-live", kind="ingest", target=str(PDF), config_version="c1",
              prompt_set_version="p1", code_rev="abc")
    executor.on_step = lambda row: (append_steps(conn, [row]), seen.append(row.seq))[0] and None

    state = RunState(run_id="run-live", target=str(PDF), source="local", source_format="pdf")
    asyncio.run(run_ingest(state, conn, executor, path=PDF, char_floor=500, char_ceiling=12_000,
                           temperature=0.0, max_output_tokens=512, replace=False))

    rows = get_steps(conn, "run-live")
    assert len(rows) == len(executor.steps) > 0
    assert seen == [r["seq"] for r in rows]
