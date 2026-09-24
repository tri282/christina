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


def _serve_one_call(hub: Path) -> subprocess.Popen[str]:
    env = dict(os.environ, CHRISTINA_HUB_PATH=str(hub), CHRISTINA_BUSY_TIMEOUT_MS="5000", CHRISTINA_RETRIEVER_LIMIT="10")
    proc = subprocess.Popen(
        [sys.executable, "-m", "src.cli", "serve"], cwd=_ROOT, env=env, text=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    assert proc.stdin is not None and proc.stdout is not None
    for msg in (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "search_hub", "arguments": {"query": "anything"}}},
    ):
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        if "id" in msg:
            proc.stdout.readline()
    return proc


@pytest.mark.parametrize("ending", ["eof", "sigterm"])
def test_serve_finishes_its_session_run_however_the_client_ends_it(tmp_path: Path, ending: str) -> None:
    hub = tmp_path / "hub.db"
    open_hub(hub, busy_timeout_ms=5000).close()
    proc = _serve_one_call(hub)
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
