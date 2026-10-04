"""The graph end to end on the fake adapter: anchored output, dedupe, the budget trip, the fan-out."""

from __future__ import annotations

import asyncio
import random
from pathlib import Path

import pytest

from src.hub.db import open_hub
from src.hub.read import resolve_span, verify_hub
from src.hub.retriever import Fts5Retriever
from src.hub.runs import append_steps, finish_run, get_run, get_steps, start_run
from src.ingest.graph import run_ingest
from src.ingest.parse import parse_html, parse_pdf
from src.ingest.state import RunState
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.decide import CHECKS_APPLIED
from src.mediation.executor import CallFailed, Executor
from src.mediation.trace import totals_from_steps
from src.providers.contract import ProviderError
from src.providers.fake import FAKE_CAPS, FakeProvider
from test.test_nodes import ScriptedDecide

PDF = Path("data/probe/attention.pdf")
RUN_ID = "run-1"


def screen_tokens(path: Path) -> int:
    """Tokens the screen leases on this file before any extract call: one Jev call per span (D185)."""
    doc = (parse_html if path.suffix == ".html" else parse_pdf)(path)
    return sum(len(span.text) // 4 for span in doc.spans)


def checkpoints(conn) -> str:
    """The checkpointer's own file, beside whatever hub this connection opened (§IV.3)."""
    hub = conn.execute("PRAGMA database_list").fetchone()["file"]
    return str(Path(hub).with_name("checkpoints.db"))


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    yield c
    c.close()


def ingest(conn, *, max_tokens: int = 200_000, replace: bool = False, run_id: str = RUN_ID,
           fanout_limit: int = 4, skip_consolidate: bool = False, decide: object | None = None) -> tuple[RunState, Executor]:
    provider = FakeProvider(authority_role="system")
    executor = Executor(
        run_id=run_id,
        providers={"cheap": provider, "deep": provider, "decide": decide or FakeProvider(authority_role="system")},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=200, max_wall_s=120.0, max_tokens=max_tokens, max_usd=None), process=SpendCeiling(100.0)),
    )
    state = RunState(run_id=run_id, target=str(PDF), source="local", source_format="pdf",
                     skip_consolidate=skip_consolidate)
    start_run(conn, run_id=run_id, kind="ingest", target=str(PDF), config_version="c1",
              prompt_set_version="p1", code_rev="abc", rate_card="2026-09-15")
    # run_ingest returns a NEW state: LangGraph works on copies, so the object passed in stays stale.
    state = asyncio.run(
        run_ingest(state, conn, executor, path=PDF, checkpoint_path=checkpoints(conn),
                   char_floor=500, char_ceiling=12_000,
                   temperature=0.0, max_output_tokens=512, fanout_limit=fanout_limit, consolidate_max_output_tokens=1024, look_at=0.1, hold_at=0.5, replace=replace)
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


def test_skip_consolidate_extracts_the_spine_without_a_digest_call(conn):
    """D86: an extraction-only ingest commits the spine, makes no digest call, writes no finding,
    and leaves a skip step so the run is never mistaken for a full ingest."""
    state, executor = ingest(conn, skip_consolidate=True)
    assert state.claims and state.paper_id is not None
    assert len(executor.steps) == len(state.spans) + 2 * len(state.sections) + 1
    assert [s.tool for s in executor.steps if s.node == "consolidate"] == ["consolidate:skipped-by-flag"]
    assert conn.execute("SELECT count(*) FROM finding").fetchone()[0] == 0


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
    # One screen call per span (D185), one extract + one summarize per section, + 1: the digest
    # call over the persisted claims (D60).
    assert len(rows) == len(executor.steps) == len(state.spans) + 2 * len(state.sections) + 1
    assert {r["tool"] for r in rows} == {"model.decide", "model.complete:deep", "model.complete:cheap"}
    assert all(r["checks_applied"] == CHECKS_APPLIED for r in rows)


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
    state, executor = ingest(conn, max_tokens=screen_tokens(PDF) + 8_000)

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
    _, executor = ingest(conn, max_tokens=screen_tokens(PDF) + 8_000)
    denied = [s for s in executor.steps if s.decision.startswith("deny")]
    assert denied
    assert all(s.prompt_tokens is None for s in denied)


def test_every_model_step_records_which_prompt_produced_it(conn):
    """§IV.4: a metric taken under two prompt versions is two experiments wearing one name."""
    ingest(conn)
    rows = get_steps(conn, RUN_ID)
    assert {(r["prompt_id"], r["prompt_version"]) for r in rows} == {
        ("screen_question", "1"), ("extract", "8"), ("summarize", "2"), ("digest", "3"),
    }
    assert all(r["prompt_id"] is not None for r in rows)


def test_each_step_is_persisted_as_it_happens(conn):
    """A killed run must leave the trace it paid for: writing the list at the end loses everything."""
    seen: list[int] = []
    provider = FakeProvider(authority_role="system")
    executor = Executor(
        run_id="run-live",
        providers={"cheap": provider, "deep": provider, "decide": FakeProvider(authority_role="system")},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=200, max_wall_s=120.0, max_tokens=200_000, max_usd=None), process=SpendCeiling(100.0)),
    )
    start_run(conn, run_id="run-live", kind="ingest", target=str(PDF), config_version="c1",
              prompt_set_version="p1", code_rev="abc")
    executor.on_step = lambda row: (append_steps(conn, [row]), seen.append(row.seq))[0] and None

    state = RunState(run_id="run-live", target=str(PDF), source="local", source_format="pdf")
    asyncio.run(run_ingest(state, conn, executor, path=PDF, checkpoint_path=checkpoints(conn),
                           char_floor=500, char_ceiling=12_000,
                           temperature=0.0, max_output_tokens=512, fanout_limit=4, consolidate_max_output_tokens=1024, look_at=0.1, hold_at=0.5, replace=False))

    rows = get_steps(conn, "run-live")
    assert len(rows) == len(executor.steps) > 0
    assert seen == [r["seq"] for r in rows]


# --- fan-out (D9, P-1-F32) ------------------------------------------------

SECTIONS = 6
BUDGET = TrajectoryBudget(max_steps=200, max_wall_s=120.0, max_tokens=200_000, max_usd=None)


def paper_html(tmp_path: Path) -> Path:
    """Six top-level sections, each long enough to survive the char floor and yield fake claims."""
    body = "".join(
        f"<section><h2>{i} Section {i}</h2><p>"
        + " ".join(
            f"Section {i} sentence {j} reports a measured improvement of {i}.{j} points on the suite."
            for j in range(6)
        )
        + "</p></section>"
        for i in range(1, SECTIONS + 1)
    )
    path = tmp_path / "paper.html"
    path.write_text(f"<html><head><title>Fanout</title></head><body>{body}</body></html>", encoding="utf-8")
    return path


class OrderedFake:
    """`FakeProvider` with a per-call delay, so the workers finish in an order the test chose.

    A shuffled *input* list would prove nothing: the claim under test is that completion order
    cannot reach the answer, so completion order is what has to move.
    """

    name = "fake"
    model = "fake-1"
    caps = FAKE_CAPS

    def __init__(self, delays: list[float], *, fail: dict[int, Exception] | None = None) -> None:
        self._inner = FakeProvider(authority_role="system")
        self._delays = delays
        self._fail = fail or {}
        self.calls = 0
        self.finished: list[str] = []
        self.in_flight = 0
        self.peak_in_flight = 0

    def estimate_notional(self, req) -> float:
        return 0.0

    async def complete(self, req):
        seq = self.calls
        self.calls += 1
        self.in_flight += 1
        self.peak_in_flight = max(self.peak_in_flight, self.in_flight)
        try:
            await asyncio.sleep(self._delays[seq % len(self._delays)])
            failure = next((e for idx, e in self._fail.items() if f"Section {idx} " in req.messages[-1].content), None)
            if failure is not None:
                raise failure
            response = await self._inner.complete(req)
        finally:
            self.in_flight -= 1
        # Recorded after the await: this is the completion order, not the dispatch order.
        self.finished.append(req.messages[0].content[:80])
        return response


def fanout_ingest(
    tmp_path: Path, provider: OrderedFake, *, run_id: str, fanout_limit: int, budget: TrajectoryBudget = BUDGET
) -> RunState:
    tmp_path.mkdir(parents=True, exist_ok=True)
    conn = open_hub(tmp_path / f"{run_id}.db", busy_timeout_ms=5_000, role="dev")
    executor = Executor(run_id=run_id, providers={"cheap": provider, "deep": provider, "decide": FakeProvider(authority_role="system")}, ledger=BudgetLedger(budget, process=SpendCeiling(100.0)))
    path = paper_html(tmp_path)
    start_run(conn, run_id=run_id, kind="ingest", target=str(path), config_version="c1",
              prompt_set_version="p1", code_rev="abc", rate_card="2026-09-15")
    try:
        return asyncio.run(
            run_ingest(RunState(run_id=run_id, target=str(path), source="local", source_format="html"),
                       conn, executor, path=path, checkpoint_path=tmp_path / "checkpoints.db",
                       char_floor=200, char_ceiling=5_000,
                       temperature=0.0, max_output_tokens=512, fanout_limit=fanout_limit, consolidate_max_output_tokens=1024, look_at=0.1, hold_at=0.5)
        )
    finally:
        conn.close()


def merged_record(state: RunState) -> tuple:
    return (
        [(c.text, c.kind, c.span_index, c.char_start, c.char_end) for c in state.claims],
        [(m.name, m.description, m.span_index) for m in state.methods],
        [(p.section, p.markdown) for p in state.prose],
        list(state.holes),
    )


def test_reduce_is_deterministic_across_shuffled_completion_orders(tmp_path):
    """C3, the gating check: fixed worker outputs, no model, ten completion orders, zero diffs (D9)."""
    rng = random.Random(20260921)
    base = [0.001 * i for i in range(2 * SECTIONS)]
    records, orders = [], []
    for run in range(10):
        delays = base[:]
        rng.shuffle(delays)
        provider = OrderedFake(delays)
        state = fanout_ingest(tmp_path / f"r{run}", provider, run_id=f"run-{run}", fanout_limit=SECTIONS)
        records.append(merged_record(state))
        orders.append(tuple(provider.finished))

    assert len(set(orders)) > 1, "the workers never finished out of order; the test proves nothing"
    assert records.count(records[0]) == 10
    assert records[0][0] and records[0][2]


def test_the_semaphore_bounds_the_number_of_workers_in_flight(tmp_path):
    provider = OrderedFake([0.02] * (2 * SECTIONS))
    state = fanout_ingest(tmp_path, provider, run_id="run-bound", fanout_limit=2)
    assert len(state.sections) == SECTIONS
    assert provider.peak_in_flight == 2  # bounded, and the bound was actually reached
    # Every linear node after the fan-out re-writes the slot; the reducer merges by index, so the
    # results are not duplicated on the way to persist.
    assert len(state.section_results) == SECTIONS


def test_a_held_section_becomes_a_hole_and_the_rest_of_the_paper_survives(tmp_path):
    provider = OrderedFake([0.0] * (2 * SECTIONS), fail={3: ProviderError("upstream 500", status=500)})
    state = fanout_ingest(tmp_path, provider, run_id="run-hold", fanout_limit=SECTIONS)
    assert state.holes == [2]  # section idx is zero-based; the failing heading is "3 Section 3"
    assert state.status == "partial"
    assert len(state.prose) == SECTIONS - 1
    assert state.claims


def test_a_fatal_call_failure_aborts_the_run(tmp_path):
    """A bad key fails every call identically: holding each section in turn buys one fact."""
    provider = OrderedFake([0.0] * (2 * SECTIONS), fail={3: ProviderError("bad key", status=401)})
    with pytest.raises(CallFailed):
        fanout_ingest(tmp_path, provider, run_id="run-fatal", fanout_limit=SECTIONS)


def test_a_budget_trip_reduces_with_the_slots_it_has_and_names_the_ceiling(tmp_path):
    """D12/D13: the trip holds the sections it could not lease, and the run says which ceiling."""
    provider = OrderedFake([0.0] * SECTIONS)
    spans = len(parse_html(paper_html(tmp_path)).spans)
    budget = TrajectoryBudget(max_steps=spans + 3, max_wall_s=120.0, max_tokens=200_000, max_usd=None)
    state = fanout_ingest(tmp_path, provider, run_id="trip", fanout_limit=2, budget=budget)

    assert state.tripped_ceiling == "steps"
    assert state.status == "partial"
    assert state.holes, "the sections that could not lease are held, not silently dropped"
    assert len(state.holes) < SECTIONS, "the slots that did lease still reduce"
    assert provider.calls <= 3


# --- resume (§VIII.4, P-1-F33) --------------------------------------------

HOLD_SECTION_3 = {3: ProviderError("upstream 500", status=500)}
#: A fatal status: it aborts the whole run mid-superstep, which is the crash a resume is for.
FATAL_401 = ProviderError("bad key", status=401)


class CrashAtPersist:
    """A hub connection that dies where a killed process dies: after the fan-out, before COMMIT.

    That is the only state a resume is for. A run that reaches COMMIT leaves a `paper` row, and the
    resume then exits at `dedupe` without re-running anything (§VIII.3).
    """

    def __init__(self, conn) -> None:
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def execute(self, sql, *args):
        if sql.lstrip().upper().startswith("INSERT INTO PAPER"):
            raise RuntimeError("process killed at persist")
        return self._conn.execute(sql, *args)


@pytest.fixture
def resume_hub(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    yield c
    c.close()


def resume_ingest(tmp_path, conn, *, run_id, thread_id, provider, resumed_from=None, crash=False,
                  edit_source: bool = False):
    path = paper_html(tmp_path)
    if edit_source:
        # D149 test: same target path, different bytes - the resumed run's own re-fetch (F12) must
        # see this, not the original bytes `paper_html` just regenerated.
        path.write_text(path.read_text(encoding="utf-8") + "<p>edited after the first run</p>", encoding="utf-8")
    executor = Executor(run_id=run_id, providers={"cheap": provider, "deep": provider, "decide": FakeProvider(authority_role="system")},
                        ledger=BudgetLedger(BUDGET, process=SpendCeiling(100.0)))
    start_run(conn, run_id=run_id, kind="ingest", target=str(path), config_version="c1",
              prompt_set_version="p1", code_rev="abc", rate_card="2026-09-15",
              resumed_from=resumed_from)
    state = RunState(run_id=run_id, target=str(path), source="local", source_format="html",
                     thread_id=thread_id)
    return asyncio.run(
        run_ingest(state, CrashAtPersist(conn) if crash else conn, executor, path=path,
                   checkpoint_path=tmp_path / "checkpoints.db",
                   char_floor=200, char_ceiling=5_000, temperature=0.0, max_output_tokens=512,
                   fanout_limit=SECTIONS, consolidate_max_output_tokens=1024, look_at=0.1, hold_at=0.5)
    )


def crashed_first_run(tmp_path, conn, provider) -> None:
    """One run that extracts five sections, holds the sixth, and is killed before it commits."""
    with pytest.raises(RuntimeError):
        resume_ingest(tmp_path, conn, run_id="run-a", thread_id="run-a", provider=provider,
                      crash=True)


def test_a_held_section_is_retried_on_resume_and_can_succeed(tmp_path, resume_hub):
    crashed_first_run(tmp_path, resume_hub, OrderedFake([0.0] * (2 * SECTIONS), fail=HOLD_SECTION_3))
    healthy = OrderedFake([0.0] * (2 * SECTIONS))

    state = resume_ingest(tmp_path, resume_hub, run_id="run-b", thread_id="run-a",
                          provider=healthy, resumed_from="run-a")

    assert state.holes == []
    assert state.status == "complete"
    assert len(state.prose) == SECTIONS
    assert resume_hub.execute("SELECT status FROM paper").fetchone()["status"] == "complete"


def test_a_section_that_holds_twice_stays_held_and_the_paper_is_partial(tmp_path, resume_hub):
    crashed_first_run(tmp_path, resume_hub, OrderedFake([0.0] * (2 * SECTIONS), fail=HOLD_SECTION_3))
    still_failing = OrderedFake([0.0] * (2 * SECTIONS), fail=HOLD_SECTION_3)

    state = resume_ingest(tmp_path, resume_hub, run_id="run-b", thread_id="run-a",
                          provider=still_failing, resumed_from="run-a")

    assert state.holes == [2]  # zero-based; the failing heading is "3 Section 3"
    assert state.status == "partial"
    assert len(state.prose) == SECTIONS - 1
    assert resume_hub.execute("SELECT status FROM paper").fetchone()["status"] == "partial"


def test_an_extracted_section_is_not_re_run_on_resume(tmp_path, resume_hub):
    """The whole point of the checkpointer: a resume never re-pays for finished LLM work."""
    first = OrderedFake([0.0] * (2 * SECTIONS), fail=HOLD_SECTION_3)
    crashed_first_run(tmp_path, resume_hub, first)
    assert first.calls == 2 * SECTIONS - 1  # the held section never reached summarize; the paper is
    # partial, so consolidate is skipped before the crash (no digest call, D47 item 5)

    second = OrderedFake([0.0] * (2 * SECTIONS))
    resume_ingest(tmp_path, resume_hub, run_id="run-b", thread_id="run-a", provider=second,
                  resumed_from="run-a")

    # extract + summarize for the held section, + 1: consolidate's own digest call (D60).
    assert second.calls == 3, "only the held section is dispatched again: extract + summarize"


def test_the_resumed_run_is_a_new_row_carrying_resumed_from(tmp_path, resume_hub):
    """D2: its token columns are its own, so resume-pays-nothing-twice is a column read."""
    crashed_first_run(tmp_path, resume_hub, OrderedFake([0.0] * (2 * SECTIONS), fail=HOLD_SECTION_3))
    resume_ingest(tmp_path, resume_hub, run_id="run-b", thread_id="run-a",
                  provider=OrderedFake([0.0] * (2 * SECTIONS)), resumed_from="run-a")

    assert get_run(resume_hub, "run-b")["resumed_from"] == "run-a"
    assert get_run(resume_hub, "run-a")["resumed_from"] is None


def test_ingest_section_records_the_final_status_of_every_section(tmp_path, resume_hub):
    crashed_first_run(tmp_path, resume_hub, OrderedFake([0.0] * (2 * SECTIONS), fail=HOLD_SECTION_3))
    resume_ingest(tmp_path, resume_hub, run_id="run-b", thread_id="run-a",
                  provider=OrderedFake([0.0] * (2 * SECTIONS), fail=HOLD_SECTION_3),
                  resumed_from="run-a")

    rows = resume_hub.execute(
        "SELECT idx, status, checkpoint_ref FROM ingest_section WHERE run_id = 'run-b' ORDER BY idx"
    ).fetchall()
    assert [r["status"] for r in rows] == ["extracted", "extracted", "held", *["extracted"] * 3]
    # The checkpoint the rows were derived from is the FIRST run's thread, not this run's id.
    assert {r["checkpoint_ref"] for r in rows} == {"run-a"}


def test_resume_refuses_when_the_source_changed_since_the_first_run(tmp_path, resume_hub):
    """D149: a resume past the fan-out (here, killed at persist) re-enters at `START` with a fresh
    input, so `fetch` re-reads the source; a changed source must refuse rather than re-anchor the
    old run's `section_results`."""
    crashed_first_run(tmp_path, resume_hub, OrderedFake([0.0] * (2 * SECTIONS), fail=HOLD_SECTION_3))
    papers_before = resume_hub.execute("SELECT count(*) AS n FROM paper").fetchone()["n"]

    with pytest.raises(ValueError, match="source changed"):
        resume_ingest(tmp_path, resume_hub, run_id="run-b", thread_id="run-a",
                      provider=OrderedFake([0.0] * (2 * SECTIONS)), resumed_from="run-a", edit_source=True)

    assert resume_hub.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] == papers_before


def test_a_crash_inside_the_fan_out_does_not_re_pay_for_the_workers_that_finished(tmp_path, resume_hub):
    """`P1-F16`, the live defect B3 found: a fan-out's completed workers live in the superstep's
    pending writes until it finishes, so a resume that re-enters with an input discards them and
    re-pays for every section. The thread is continued instead."""
    first = OrderedFake([0.0] * (2 * SECTIONS), fail={2: FATAL_401})
    with pytest.raises(CallFailed):
        resume_ingest(tmp_path, resume_hub, run_id="run-a", thread_id="run-a", provider=first)
    finished = first.calls
    assert finished > 2, "other workers completed before the fatal one aborted the superstep"

    second = OrderedFake([0.0] * (2 * SECTIONS))
    state = resume_ingest(tmp_path, resume_hub, run_id="run-b", thread_id="run-a",
                          provider=second, resumed_from="run-a")

    assert second.calls < 2 * SECTIONS, (
        f"the resume re-paid for everything: {second.calls} calls for {SECTIONS} sections"
    )
    assert state.status in {"complete", "partial"}
    assert len(state.sections) == SECTIONS


def test_every_fan_out_call_names_its_section_in_the_trace(tmp_path, resume_hub):
    """Operator ask 2026-09-21: a killed run must let SQL answer "which section failed?".

    `ingest_section` is written by `persist`, so a run killed before it leaves no row there; the
    incremental `run_step` rows are the only record, and until `worker_idx` they said "an extract
    call failed" without saying which section.
    """
    provider = OrderedFake([0.0] * (2 * SECTIONS), fail=HOLD_SECTION_3)
    executor = Executor(run_id="run-w", providers={"cheap": provider, "deep": provider, "decide": FakeProvider(authority_role="system")},
                        ledger=BudgetLedger(BUDGET, process=SpendCeiling(100.0)))
    path = paper_html(tmp_path)
    start_run(resume_hub, run_id="run-w", kind="ingest", target=str(path), config_version="c1",
              prompt_set_version="p1", code_rev="abc", rate_card="2026-09-15")
    executor.on_step = lambda row: append_steps(resume_hub, [row])
    asyncio.run(
        run_ingest(RunState(run_id="run-w", target=str(path), source="local", source_format="html"),
                   resume_hub, executor, path=path, checkpoint_path=tmp_path / "checkpoints.db",
                   char_floor=200, char_ceiling=5_000, temperature=0.0, max_output_tokens=512,
                   fanout_limit=2, consolidate_max_output_tokens=1024, look_at=0.1, hold_at=0.5)
    )

    failed = resume_hub.execute(
        "SELECT worker_idx, node FROM run_step WHERE error IS NOT NULL AND run_id = 'run-w'"
    ).fetchall()
    # idx 2, not 3: HOLD_SECTION_3 matches the heading text "Section 3", which is the third
    # section and so carries index 2. Being able to see that distinction is the point of the column.
    assert [(r["worker_idx"], r["node"]) for r in failed] == [(2, "extract")], (
        "the failed call names its section, straight from SQL"
    )
    assert all(
        r["worker_idx"] is not None
        for r in resume_hub.execute(
            "SELECT worker_idx FROM run_step WHERE node IN ('extract', 'summarize') AND run_id = 'run-w'"
        )
    ), "every fan-out call carries a worker index"


# --- screen (D185, D186, D187) --------------------------------------------

def test_screen_runs_after_parse_and_before_split(conn):
    state, executor = ingest(conn)
    nodes_in_order = [st.node for st in executor.steps]
    first_extract = nodes_in_order.index("extract")
    assert nodes_in_order[:first_extract] == ["screen"] * len(state.spans)
    assert state.screen is not None and state.screen.hold_reason is None
    assert conn.execute("SELECT count(*) FROM span_screen").fetchone()[0] == len(state.spans)
    assert conn.execute("SELECT count(*) FROM paper_hold").fetchone()[0] == 0


def test_two_screen_failures_on_a_span_fail_the_ingest_before_any_extract(conn):
    provider = FakeProvider(authority_role="system")
    executor = Executor(
        run_id=RUN_ID,
        providers={"cheap": provider, "deep": provider,
                   "decide": ScriptedDecide([ProviderError("HTTP 500", status=500)] * 100)},
        ledger=BudgetLedger(BUDGET, process=SpendCeiling(100.0)),
    )
    start_run(conn, run_id=RUN_ID, kind="ingest", target=str(PDF), config_version="c1",
              prompt_set_version="p1", code_rev="abc")
    with pytest.raises(CallFailed):
        asyncio.run(run_ingest(
            RunState(run_id=RUN_ID, target=str(PDF), source="local", source_format="pdf"), conn, executor,
            path=PDF, checkpoint_path=checkpoints(conn), char_floor=500, char_ceiling=12_000, temperature=0.0,
            max_output_tokens=512, fanout_limit=4, consolidate_max_output_tokens=1024, look_at=0.1, hold_at=0.5,
        ))
    assert {st.node for st in executor.steps} == {"screen"}
    assert provider.calls == 0
    assert conn.execute("SELECT count(*) FROM paper").fetchone()[0] == 0


def test_a_score_at_hold_at_holds_the_paper_with_no_second_look(conn):
    state, executor = ingest(conn, decide=ScriptedDecide([0.5]))
    assert not any(st.node == "screen.second" for st in executor.steps)
    assert state.screen.hold_reason == "score"
    hold = conn.execute("SELECT paper_id, reason, decision FROM paper_hold").fetchone()
    assert (hold["paper_id"], hold["reason"], hold["decision"]) == (state.paper_id, "score", None)
    # Held is routing to the operator: the paper and its spans are kept (no span, no row holds).
    assert conn.execute("SELECT count(*) FROM span WHERE paper_id = ?", (state.paper_id,)).fetchone()[0] == len(state.spans)


# --- ingest-time embedding (D217) -----------------------------------------

EMBED_MODEL = "qwen/qwen3-embedding-8b"


def embed_ingest(tmp_path, conn, *, run_id, embed, mode="on", thread_id=None, provider=None, resumed_from=None):
    path = paper_html(tmp_path)
    provider = provider or OrderedFake([0.0])
    providers = {"cheap": provider, "deep": provider, "decide": FakeProvider(authority_role="system")}
    if embed is not None:
        providers["embed"] = embed
    executor = Executor(run_id=run_id, providers=providers, ledger=BudgetLedger(BUDGET, process=SpendCeiling(100.0)))
    start_run(conn, run_id=run_id, kind="ingest", target=str(path), config_version="c1",
              prompt_set_version="p1", code_rev="abc", rate_card="2026-09-15", resumed_from=resumed_from)
    state = RunState(run_id=run_id, target=str(path), source="local", source_format="html",
                     thread_id=thread_id or run_id)
    final = asyncio.run(
        run_ingest(state, conn, executor, path=path, checkpoint_path=tmp_path / "checkpoints.db",
                   char_floor=200, char_ceiling=5_000, temperature=0.0, max_output_tokens=512,
                   fanout_limit=SECTIONS, consolidate_max_output_tokens=1024, look_at=0.1, hold_at=0.5,
                   embed_model=EMBED_MODEL, embed_mode=mode)
    )
    return final, executor, provider


def embedded_papers(conn) -> set[int]:
    return {r[0] for r in conn.execute("SELECT DISTINCT paper_id FROM embedding")}


def test_ingest_embeds_only_the_new_papers_rows(tmp_path, resume_hub):
    from src.hub.write import persist
    from test.test_executor_embed import FakeEmbedProvider
    from test.test_write import ingest_run, record

    persist(resume_hub, record(), run_id=ingest_run(resume_hub))
    embed = FakeEmbedProvider()

    state, executor, _ = embed_ingest(tmp_path, resume_hub, run_id="run-e", embed=embed)

    assert embedded_papers(resume_hub) == {state.paper_id}
    covered = resume_hub.execute("SELECT count(*) FROM embedding").fetchone()[0]
    assert state.embed_filled == covered == resume_hub.execute(
        "SELECT count(*) FROM spine_fts WHERE paper_id = ?", (state.paper_id,)).fetchone()[0]
    embed_steps = [s for s in executor.steps if s.tier == "embed"]
    assert embed_steps and {(s.node, s.tool) for s in embed_steps} == {("ingest.embed", "model.embed")}


def test_an_embed_failure_leaves_the_paper_complete_and_records_the_cause(tmp_path, resume_hub):
    from test.test_executor_embed import FakeEmbedProvider

    state, executor, _ = embed_ingest(
        tmp_path, resume_hub, run_id="run-f", embed=FakeEmbedProvider(fail=ProviderError("upstream 500", status=500)))

    assert state.embed_error and "embed_unavailable" in state.embed_error
    assert state.status == "complete"
    assert resume_hub.execute("SELECT status FROM paper").fetchone()["status"] == "complete"
    assert embedded_papers(resume_hub) == set()
    assert [s.error is not None for s in executor.steps if s.tier == "embed"] == [True]


def test_unconfigured_embed_notes_the_skip_and_writes_nothing(tmp_path, resume_hub):
    state, executor, _ = embed_ingest(tmp_path, resume_hub, run_id="run-u", embed=None, mode="unconfigured")

    assert state.embed_skipped == "unconfigured" and state.embed_error is None
    assert [s.tool for s in executor.steps if s.node == "ingest.embed"] == ["skip:embed_unconfigured"]
    assert embedded_papers(resume_hub) == set()


def test_no_embed_writes_nothing(tmp_path, resume_hub):
    from test.test_executor_embed import FakeEmbedProvider

    embed = FakeEmbedProvider()
    state, executor, _ = embed_ingest(tmp_path, resume_hub, run_id="run-n", embed=embed, mode="off")

    assert embed.calls == 0 and state.embed_filled is None
    assert not [s for s in executor.steps if s.node == "ingest.embed"]
    assert embedded_papers(resume_hub) == set()


def test_a_run_checkpointed_after_persist_resumes_into_embed_only(tmp_path, resume_hub):
    from test.test_executor_embed import FakeEmbedProvider

    with pytest.raises(RuntimeError):
        embed_ingest(tmp_path, resume_hub, run_id="run-a", embed=FakeEmbedProvider(fail=RuntimeError("killed in embed")))
    assert resume_hub.execute("SELECT count(*) FROM paper").fetchone()[0] == 1
    extract = OrderedFake([0.0])
    embed = FakeEmbedProvider()

    state, executor, _ = embed_ingest(tmp_path, resume_hub, run_id="run-b", thread_id="run-a", embed=embed,
                                      provider=extract, resumed_from="run-a")

    assert extract.calls == 0
    assert embed.calls > 0 and state.embed_error is None
    assert embedded_papers(resume_hub) == {state.paper_id}
    assert {s.node for s in executor.steps} == {"ingest.embed"}
