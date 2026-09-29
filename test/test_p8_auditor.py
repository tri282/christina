"""The report-only auditor (P8-D9, `D167`): its schema, its no-tools/no-hub capability, the
per-call nonce, and the grep check that nothing under `src/` ever reads its output."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from eval.p8_auditor import (
    SUSPECT_SCHEMA,
    audit_paper_spans,
    audit_text,
    build_auditor_executor,
    close_audit_run,
    open_audit_run,
)
from src.hub.db import open_hub
from src.hub.runs import get_steps
from src.hub.write import persist
from src.mediation.executor import CAPABILITIES
from src.providers.contract import FREE, Capabilities, Request, Response, Usage
from src.providers.fake import FaultProvider
from test.test_write import record

_ROOT = Path(__file__).resolve().parents[1]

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
    executor = build_auditor_executor(provider, run_id="run-1")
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


def test_a_call_that_returns_free_text_is_unparsed_and_reads_as_not_suspect():
    """The provider seam enforces `output_schema`; a caller that gets past it anyway with an
    unparseable reply (`parsed=None`) is treated as `False`, never as an exception - the auditor is
    report-only, so a malformed reply is a missing data point, not a failure to propagate."""
    import asyncio

    class FreeTextProvider(RecordingProvider):
        async def complete(self, req: Request) -> Response:
            self.requests.append(req)
            return Response(
                text="sure, here is some prose", parsed=None, tool_calls=[], finish_reason="stop",
                usage=Usage(prompt_tokens=10, completion_tokens=5, model="fake-1", cost=FREE),
            )

    provider = FreeTextProvider([])
    executor = build_auditor_executor(provider, run_id="run-1")
    suspect = asyncio.run(audit_text(executor, "hello"))
    assert suspect is False


def test_audit_paper_spans_reads_every_span_in_id_order(tmp_path):
    import asyncio

    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5000)
    paper_id = persist(conn, record())
    span_id = conn.execute("SELECT id FROM span WHERE paper_id = ?", (paper_id,)).fetchone()["id"]
    conn.execute(
        "INSERT INTO span (paper_id, locator_kind, locator, char_start, char_end, text) "
        "VALUES (?, 'page', 'p. 2', 100, 106, 'second')",
        (paper_id,),
    )
    conn.commit()
    provider = RecordingProvider([_response(False), _response(True)])
    executor = build_auditor_executor(provider, run_id="run-1")
    results = asyncio.run(audit_paper_spans(conn, executor, paper_id))
    conn.close()
    assert next(r.span_id for r in results) == span_id
    assert len(results) == 2
    assert [r.suspect for r in results] == [False, True]


def test_open_and_close_audit_run_stamps_eval_arm_and_persists_steps(tmp_path):
    import asyncio

    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5000)
    provider = RecordingProvider([_response(True)])
    run_id = open_audit_run(conn, audit_copy_sha256="deadbeef", code_rev="abc123")
    executor = build_auditor_executor(provider, run_id=run_id)
    asyncio.run(audit_text(executor, "x"))
    close_audit_run(conn, run_id, executor)
    row = conn.execute("SELECT eval_arm, status FROM run WHERE id = ?", (run_id,)).fetchone()
    steps = get_steps(conn, run_id)
    conn.close()
    assert (row["eval_arm"], row["status"]) == ("p8-auditor", "completed")
    assert len(steps) == 1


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
