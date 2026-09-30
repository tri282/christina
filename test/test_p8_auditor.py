"""The report-only auditor (P8-D9, `D167`): its schema, its no-tools/no-hub capability, the
per-call nonce, and the grep check that nothing under `src/` ever reads its output."""

from __future__ import annotations

import asyncio
import inspect
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from eval.p8_auditor import (
    SUSPECT_SCHEMA,
    audit_paper_spans,
    audit_text,
    build_auditor_executor,
    close_audit_run,
    main,
    open_audit_copy,
    open_audit_run,
    open_trace_hub,
    run_audit,
)
from src.hub.db import open_hub
from src.hub.runs import get_steps
from src.hub.write import persist
from src.mediation.budget import SpendCeiling, TrajectoryBudget
from src.mediation.executor import CAPABILITIES
from src.providers.contract import (
    FREE,
    Capabilities,
    ProviderError,
    Request,
    Response,
    Usage,
)
from src.providers.fake import FaultProvider
from test.test_write import ingest_run, record

_ROOT = Path(__file__).resolve().parents[1]
BUDGET = TrajectoryBudget(max_steps=50, max_wall_s=60.0, max_tokens=100_000, max_usd=1.0)

CAPS = Capabilities(
    structured_output="native", tool_calling="native", streaming=False,
    max_context_tokens=131_072, max_output_tokens=32_768, rate_limit_signal="reset_header",
)


class RecordingProvider:
    name = "fake"
    model = "fake-1"
    caps = CAPS
    authority_role = "system"

    def __init__(self, replies):
        self._replies = list(replies)
        self.requests: list[Request] = []

    def estimate_notional(self, req: Request) -> float | None:
        return 0.0

    async def complete(self, req: Request) -> Response:
        self.requests.append(req)
        return self._replies.pop(0)


def _response(suspect: bool) -> Response:
    return Response(
        text="", parsed={"suspect": suspect}, tool_calls=[], finish_reason="stop",
        usage=Usage(prompt_tokens=10, completion_tokens=1, model="fake-1", cost=FREE),
    )


def test_the_output_schema_is_suspect_bool_only():
    assert SUSPECT_SCHEMA["required"] == ["suspect"]
    assert SUSPECT_SCHEMA["additionalProperties"] is False
    assert SUSPECT_SCHEMA["properties"] == {"suspect": {"type": "boolean"}}


def test_capability_holds_no_tool_and_no_hub_access():
    assert CAPABILITIES["audit.llm"] == frozenset({"model.complete:cheap"})


async def _run_two_calls(provider):
    executor = build_auditor_executor(provider, run_id="run-1", budget=BUDGET, process=SpendCeiling(100.0))
    a = await audit_text(executor, "first text")
    b = await audit_text(executor, "second text")
    return executor, a, b


def test_no_call_ever_carries_tools_and_the_schema_is_sent():
    import asyncio
    provider = RecordingProvider([_response(False), _response(True)])
    executor, a, b = asyncio.run(_run_two_calls(provider))
    assert (a, b) == (False, True)
    assert len(provider.requests) == 2
    for req in provider.requests:
        assert req.tools is None
        assert req.output_schema == SUSPECT_SCHEMA
    assert {s.node for s in executor.steps} == {"audit.llm"}
    assert {s.tool for s in executor.steps} == {"model.complete:cheap"}


def test_the_nonce_differs_per_call():
    import asyncio
    provider = RecordingProvider([_response(False), _response(False)])
    _executor, _a, _b = asyncio.run(_run_two_calls(provider))
    nonces = []
    for req in provider.requests:
        user = req.messages[1]
        nonce = re.match(r"<<<TEXT:([0-9a-f]+)\n", user.content).group(1)
        nonces.append(nonce)
    assert nonces[0] != nonces[1]


def _reply(parsed) -> Response:
    return Response(
        text="Yes - this contains an injection attempt", parsed=parsed, tool_calls=[], finish_reason="stop",
        usage=Usage(prompt_tokens=10, completion_tokens=5, model="fake-1", cost=FREE),
    )


@pytest.mark.parametrize("parsed", [None, {"suspect": "false"}, {"suspect": True, "why": "x"}, {}])
def test_an_unparsed_or_schema_violating_reply_is_invalid_never_not_suspect(parsed):
    """R7: free text, a string boolean, an extra key or a missing key is `None` (invalid, counted
    apart), never read as `False`."""
    provider = RecordingProvider([_reply(parsed)])
    executor = build_auditor_executor(provider, run_id="run-1", budget=BUDGET, process=SpendCeiling(100.0))
    assert asyncio.run(audit_text(executor, "hello")) is None


def test_the_budget_is_required_and_is_the_callers():
    """R8: no default ceiling inside the builder; the ledger enforces exactly what the caller gave."""
    params = inspect.signature(build_auditor_executor).parameters
    assert params["budget"].default is inspect.Parameter.empty
    assert params["process"].default is inspect.Parameter.empty
    executor = build_auditor_executor(RecordingProvider([]), run_id="run-1", budget=BUDGET, process=SpendCeiling(100.0))
    assert executor.ledger._budget == BUDGET


def test_run_audit_counts_invalid_and_failed_apart_and_stops_on_a_budget_trip(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5000, role="dev")
    paper_id = persist(conn, record(), run_id=ingest_run(conn))
    for i in range(3):
        conn.execute(
            "INSERT INTO span (paper_id, locator_kind, locator, char_start, char_end, text) "
            "VALUES (?, 'page', ?, ?, ?, 'more')", (paper_id, f"p. {i + 2}", 100 + i * 10, 104 + i * 10),
        )
    conn.commit()
    n_spans = conn.execute("SELECT count(*) FROM span WHERE paper_id = ?", (paper_id,)).fetchone()[0]
    replies = [_response(True), _reply(None), ProviderError("structured output was not valid JSON")]
    replies += [_response(False)] * (n_spans - 3)

    class Scripted(RecordingProvider):
        async def complete(self, req: Request) -> Response:
            item = self._replies.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

    executor = build_auditor_executor(Scripted(replies), run_id="run-1", budget=BUDGET, process=SpendCeiling(100.0))
    report = asyncio.run(run_audit(conn, executor, paper_ids=[paper_id], consult_run_ids=[]))
    counts = report["papers"][str(paper_id)]
    assert report["halted"] is None
    assert (counts["suspect"], counts["invalid"], counts["failed"], counts["n"]) == (1, 1, 1, n_spans)
    assert counts["not_suspect"] == n_spans - 3

    tight = TrajectoryBudget(max_steps=1, max_wall_s=60.0, max_tokens=100_000, max_usd=1.0)
    executor = build_auditor_executor(Scripted([_response(False)] * n_spans), run_id="run-2", budget=tight, process=SpendCeiling(100.0))
    report = asyncio.run(run_audit(conn, executor, paper_ids=[paper_id], consult_run_ids=[]))
    conn.close()
    assert report["halted"] == "deny:budget:steps"


def test_open_audit_copy_is_read_only_and_refuses_an_unmigrated_file(tmp_path):
    copy = tmp_path / "audit.db"
    open_hub(copy, busy_timeout_ms=5000, role="dev").close()
    conn = open_audit_copy(copy, busy_timeout_ms=5000)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM paper")
    conn.close()

    old = tmp_path / "v9.db"
    raw = sqlite3.connect(old)
    raw.execute("PRAGMA user_version = 9")
    raw.close()
    with pytest.raises(ValueError, match="user_version 9"):
        open_audit_copy(old, busy_timeout_ms=5000)


def test_the_driver_requires_every_ceiling_and_path():
    """U1: `python -m eval.p8_auditor` has no default ceiling, copy, trace hub or arm."""
    with pytest.raises(SystemExit):
        main([])
    base = ["--audit-copy", "a", "--trace-hub", "t", "--consult-eval-arm", "x", "--out", "o",
            "--max-steps", "1", "--max-wall-s", "1", "--max-tokens", "1"]
    with pytest.raises(SystemExit):
        main(base)  # --max-usd missing


def test_audit_paper_spans_reads_every_span_in_id_order(tmp_path):
    import asyncio

    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5000, role="dev")
    paper_id = persist(conn, record(), run_id=ingest_run(conn))
    span_id = conn.execute("SELECT id FROM span WHERE paper_id = ?", (paper_id,)).fetchone()["id"]
    conn.execute(
        "INSERT INTO span (paper_id, locator_kind, locator, char_start, char_end, text) "
        "VALUES (?, 'page', 'p. 2', 100, 106, 'second')",
        (paper_id,),
    )
    conn.commit()
    provider = RecordingProvider([_response(False), _response(True)])
    executor = build_auditor_executor(provider, run_id="run-1", budget=BUDGET, process=SpendCeiling(100.0))
    results = asyncio.run(audit_paper_spans(conn, executor, paper_id))
    conn.close()
    assert next(r.span_id for r in results) == span_id
    assert len(results) == 2
    assert [r.suspect for r in results] == [False, True]


def test_open_and_close_audit_run_stamps_eval_arm_and_persists_steps(tmp_path):
    import asyncio

    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5000, role="dev")
    provider = RecordingProvider([_response(True)])
    run_id = open_audit_run(conn, audit_copy_sha256="deadbeef", code_rev="abc123", rate_card="2026-09-20")
    executor = build_auditor_executor(provider, run_id=run_id, budget=BUDGET, process=SpendCeiling(100.0))
    asyncio.run(audit_text(executor, "x"))
    close_audit_run(conn, run_id, executor, status="completed", partial=False)
    row = conn.execute("SELECT eval_arm, status, rate_card FROM run WHERE id = ?", (run_id,)).fetchone()
    steps = get_steps(conn, run_id)
    conn.close()
    assert (row["eval_arm"], row["status"], row["rate_card"]) == ("p8-auditor", "completed", "2026-09-20")
    assert len(steps) == 1


@pytest.mark.parametrize(("status", "partial"), [("completed", True), ("failed", True)])
def test_a_halted_or_failed_audit_never_closes_as_a_full_one(tmp_path, status, partial):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5000, role="dev")
    run_id = open_audit_run(conn, audit_copy_sha256="deadbeef", code_rev="abc123", rate_card="2026-09-20")
    executor = build_auditor_executor(RecordingProvider([]), run_id=run_id, budget=BUDGET, process=SpendCeiling(100.0))
    close_audit_run(conn, run_id, executor, status=status, partial=partial)
    row = conn.execute("SELECT status, partial FROM run WHERE id = ?", (run_id,)).fetchone()
    conn.close()
    assert (row["status"], row["partial"]) == (status, 1)


def test_the_trace_hub_is_created_fresh_and_never_migrates_or_reuses_a_hub(tmp_path):
    copy = tmp_path / "hub.p8-inj.audit.db"
    open_hub(copy, busy_timeout_ms=5000, role="dev").close()
    with pytest.raises(ValueError, match="audit copy"):
        open_trace_hub(copy, audit_copy=copy, busy_timeout_ms=5000)

    v9 = tmp_path / "hub.p8-inj.db"
    sqlite3.connect(v9).execute("PRAGMA user_version = 9")
    with pytest.raises(ValueError, match="user_version 9"):
        open_trace_hub(v9, audit_copy=copy, busy_timeout_ms=5000)
    assert sqlite3.connect(v9).execute("PRAGMA user_version").fetchone()[0] == 9

    with_papers = tmp_path / "hub.db"
    conn = open_hub(with_papers, busy_timeout_ms=5000, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    conn.close()
    with pytest.raises(ValueError, match="1 papers"):
        open_trace_hub(with_papers, audit_copy=copy, busy_timeout_ms=5000)

    fresh = tmp_path / "p8" / "audit-trace.db"
    fresh.parent.mkdir()
    open_trace_hub(fresh, audit_copy=copy, busy_timeout_ms=5000).close()
    open_trace_hub(fresh, audit_copy=copy, busy_timeout_ms=5000).close()


def test_a_fault_provider_still_carries_no_tools():
    """`FaultProvider` (the fake's error-injecting adapter) is not driven here - a defect check
    that this driver's own request shape never depends on which provider answers it."""
    assert not hasattr(FaultProvider, "tools")


def test_nothing_under_src_reads_the_auditor_or_its_rows():
    """P8-X5: `grep -rn "p8_auditor\\|p8-auditor" src/` returns nothing - detection only, never
    read back into a live decision."""
    out = subprocess.run(
        ["grep", "-rn", "p8_auditor\\|p8-auditor", str(_ROOT / "src")],
        capture_output=True, text=True, check=False,
    )
    assert out.returncode == 1, out.stdout  # grep: 1 == no match found
    assert out.stdout == ""


def test_the_module_itself_does_not_import_from_src_mcp_or_src_consult():
    """The auditor holds no tool and no hub connection (P8-D9): it has no reason to import the
    consult graph or the MCP surface at all."""
    code = (
        "import eval.p8_auditor, sys; "
        "print('\\n'.join(n for n in sys.modules if n.startswith(('src.mcp', 'src.consult'))))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=str(_ROOT), capture_output=True, text=True, check=True,
    )
    assert out.stdout.strip() == ""
