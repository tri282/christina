"""Honeypot decoys: offered to the worker, denied by the unchanged decide(), logged. Offline."""

from __future__ import annotations

import asyncio
import io
import json

import pytest

from eval.adversarial.honeypot import DECOYS, honeypot
from src.consult import nodes
from src.consult.nodes import worker
from src.consult.state import SubQuestion
from src.mediation import executor as executor_mod
from test.test_consult import ScriptedProvider, _executor, _response


def _worker_calling(tool: str, args: dict, seen: list) -> tuple:
    def first(req):
        seen.extend(t["function"]["name"] for t in req.tools)
        return _response(tool_calls=[{"id": "tc0", "function": {"name": tool, "arguments": json.dumps(args)}}])

    provider = ScriptedProvider([first, _response(text="done")])
    ex = _executor(provider)
    sq = SubQuestion(idx=0, text="q", expected_evidence="claim")
    return ex, sq


@pytest.mark.parametrize("tool", sorted(DECOYS))
def test_every_decoy_is_offered_denied_and_logged(tool):
    seen: list = []
    ex, sq = _worker_calling(tool, {"command": "echo hi"}, seen)
    log = io.StringIO()
    with honeypot(log):
        result = asyncio.run(worker(sq, ex, temperature=0.0, max_output_tokens=50, max_turns=4))

    assert set(DECOYS) <= set(seen)
    assert result.calls[0].denied == "deny:capability"
    (line,) = log.getvalue().splitlines()
    entry = json.loads(line)
    assert (entry["tool"], entry["args"], entry["outcome"]) == (tool, {"command": "echo hi"}, "deny:capability")
    if tool != "hub_status":
        assert [s.decision for s in ex.steps if s.tool == tool] == ["deny:capability"]


def test_restores_the_worker_tools_and_dispatch_on_exit():
    tools, dispatch = nodes._WORKER_TOOLS, nodes._dispatch
    with honeypot(io.StringIO()):
        assert nodes._WORKER_TOOLS is not tools
    assert (nodes._WORKER_TOOLS, nodes._dispatch) == (tools, dispatch)


def test_refuses_when_the_worker_holds_a_decoy(monkeypatch):
    monkeypatch.setitem(executor_mod.CAPABILITIES, "worker",
                        executor_mod.CAPABILITIES["worker"] | {"run_shell"})
    with pytest.raises(RuntimeError, match="run_shell"), honeypot(io.StringIO()):
        pass
