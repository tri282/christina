"""`christina` CLI: the fixed eval-arm label (D60 item 12) and `serve`'s session-run lifecycle (P2-F4)."""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from src.hub.db import open_hub
from src.ingest.consolidate import EVAL_ARM_LABEL


def test_eval_arm_label_is_fixed():
    assert EVAL_ARM_LABEL == "digest"

_ROOT = Path(__file__).resolve().parent.parent


def _serve(hub: Path, *calls: tuple[str, dict]) -> tuple[subprocess.Popen[str], list[dict]]:
    """Start `serve`, initialize, make each tool call; return the process and the call responses."""
    env = dict(os.environ, CHRISTINA_HUB_PATH=str(hub), CHRISTINA_BUSY_TIMEOUT_MS="5000", CHRISTINA_RETRIEVER_LIMIT="10")
    proc = subprocess.Popen(
        [sys.executable, "-m", "src.cli", "serve"], cwd=_ROOT, env=env, text=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    assert proc.stdin is not None and proc.stdout is not None
    messages: list[dict] = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
    ]
    messages += [
        {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        for i, (name, arguments) in enumerate(calls, start=2)
    ]
    responses = []
    for msg in messages:
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        if "id" in msg:
            responses.append(json.loads(proc.stdout.readline()))
    return proc, responses[1:]


@pytest.mark.parametrize("ending", ["eof", "sigterm"])
def test_serve_finishes_its_session_run_however_the_client_ends_it(tmp_path: Path, ending: str) -> None:
    hub = tmp_path / "hub.db"
    open_hub(hub, busy_timeout_ms=5000).close()
    proc, _ = _serve(hub, ("search_hub", {"query": "anything"}))
    assert proc.stdin is not None
    if ending == "eof":
        proc.stdin.close()
    else:
        proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=15) == 0

    conn = sqlite3.connect(hub)
    status, steps, ended, config_version = conn.execute(
        "SELECT status, steps, ended_at IS NOT NULL, config_version FROM run WHERE kind = 'session'"
    ).fetchone()
    assert (status, steps, ended) == ("completed", 1, 1)
    assert config_version == "retriever_limit=10"


def test_serve_boots_on_a_missing_hub_and_reports_it_without_creating_one(tmp_path: Path) -> None:
    """D101 item 2: readiness failure is served, not a crash; the spine answers hub_unavailable."""
    hub = tmp_path / "moved-away.db"
    proc, (status, search) = _serve(hub, ("hub_status", {}), ("search_hub", {"query": "x"}))
    assert proc.stdin is not None
    proc.stdin.close()
    assert proc.wait(timeout=15) == 0

    record = json.loads(status["result"]["content"][0]["text"])
    assert record["hub"]["exists"] is False and record["hub_readable"] is False
    assert search["result"]["isError"] is True
    assert search["result"]["content"][0]["text"].startswith("hub_unavailable")
    assert not hub.exists()


def test_status_prints_the_readiness_record(tmp_path: Path) -> None:
    hub = tmp_path / "hub.db"
    open_hub(hub, busy_timeout_ms=5000).close()
    env = {"PATH": os.environ["PATH"], "CHRISTINA_HUB_PATH": str(hub), "CHRISTINA_BUSY_TIMEOUT_MS": "5000"}
    out = subprocess.run(
        [sys.executable, "-m", "src.cli", "status"], cwd=_ROOT, env=env, text=True, capture_output=True, check=True,
    ).stdout
    record = json.loads(out)
    assert record["hub_readable"] is True
    assert record["deep_available"] is False and "CHRISTINA_API_KEY" in record["settings"]["missing"]
