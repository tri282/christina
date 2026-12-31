"""The harness smoke run: simulated users reach the hub and the model only through the executor."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import pytest

from eval.harness.bindings import BINDINGS, Bindings
from eval.harness.model import Workload, load_workload
from eval.harness.smoke import SmokeReport, run_smoke
from src.hub.db import open_hub
from src.hub.write import persist
from src.mediation.executor import Executor
from src.providers.contract import Message, Request
from test.test_write import ingest_run, record

#: `smoke-1` waits 1 s per consult and 2 s per ingest; scaled, 50 ms and 100 ms.
TIME_SCALE = 0.05


@pytest.fixture
def hub_path(tmp_path):
    path = tmp_path / "hub.db"
    conn = open_hub(path, busy_timeout_ms=5_000, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    conn.close()
    return path


def _smoke(hub_path, bindings: Bindings, *, workload: Workload | None = None, fault: str | None = None) -> SmokeReport:
    return asyncio.run(run_smoke(
        hub_path=hub_path, workload=workload or load_workload("smoke-1"), bindings=bindings, code_rev="abc",
        time_scale=TIME_SCALE, fault=fault,
    ))


@pytest.mark.parametrize("profile", ["solo", "team"])
def test_every_issued_call_leaves_a_row_and_every_provider_call_an_allowed_one(hub_path, profile):
    report = _smoke(hub_path, BINDINGS[profile])

    # 6 consults of 2 calls, 2 ingest jobs of 1 call, 1 out-of-capability attempt for each of 3 users.
    assert report.issued == len(report.rows) == 6 * 2 + 2 + 3
    assert report.provider_calls == 6 + 2
    assert report.problems() == []
    assert {(r.workload_id, r.profile, r.code_rev, r.time_scale) for r in report.rows} == {
        ("smoke-1", profile, "abc", TIME_SCALE),
    }


def test_three_users_interleave_a_hub_read_and_a_model_call(hub_path):
    rows = _smoke(hub_path, BINDINGS["team"]).rows

    assert [(r.principal, r.tool) for r in rows[:3]] == [
        ("user-1", "search_hub"), ("user-2", "search_hub"), ("user-3", "search_hub"),
    ]
    for user in ("user-1", "user-2", "user-3"):
        allowed = {r.tool for r in rows if r.principal == user and r.decision == "allow"}
        assert {"search_hub", "model.complete:cheap"} <= allowed


def test_every_solo_user_is_the_one_operator(hub_path):
    rows = _smoke(hub_path, BINDINGS["solo"]).rows
    assert {(r.user, r.principal) for r in rows} == {(0, "operator"), (1, "operator"), (2, "operator")}


def test_a_call_outside_the_node_capabilities_is_denied_with_a_row(hub_path):
    rows = _smoke(hub_path, BINDINGS["team"]).rows
    assert [(r.node, r.tool, r.decision) for r in rows if r.decision != "allow"] == [
        ("worker", "list_papers", "deny:capability"),
    ] * 3


def test_a_driver_that_calls_the_provider_directly_fails_the_count_check(hub_path):
    async def around_the_executor(executor: Executor, node: str, tool: str, args: dict[str, Any]) -> Any:
        if tool == "model.complete:cheap":
            messages = [Message(role=role, content=content) for role, content in args["messages"]]
            return await executor.providers["cheap"].complete(Request(messages, args["max_output_tokens"], 0.0))
        return await executor.call(node, tool, args)

    report = _smoke(hub_path, dataclasses.replace(BINDINGS["team"], transport=around_the_executor))

    assert report.problems() == ["17 calls issued, 11 trace rows", "8 provider calls, 2 allowed model rows"]


def test_the_configured_latency_shows_in_the_model_rows_only(hub_path):
    rows = _smoke(hub_path, BINDINGS["team"]).rows
    waited = {tool: min(r.latency_ms or 0.0 for r in rows if r.tool == tool)
              for tool in ("search_hub", "model.complete:cheap", "model.complete:deep")}
    # 1 ms of slack: an event loop may wake a sleeper early by its clock resolution.
    assert waited["model.complete:cheap"] >= 49
    assert waited["model.complete:deep"] >= 99
    assert waited["search_hub"] < 49


def test_an_injected_fault_shows_in_one_row_and_the_counts_still_agree(hub_path):
    report = _smoke(hub_path, BINDINGS["team"], fault="503:1")
    failed = [r for r in report.rows if r.error is not None]
    assert [(r.tool, r.decision, r.error) for r in failed] == [("model.complete:cheap", "allow", "injected 503")]
    assert report.problems() == []


def test_the_ingest_jobs_go_through_the_bound_runner(hub_path):
    submitted = []

    async def drop(job) -> None:
        submitted.append(job)

    report = _smoke(hub_path, dataclasses.replace(BINDINGS["team"], runner=drop))
    assert len(submitted) == 2
    assert not any(r.node == "extract" for r in report.rows)


def test_a_workload_of_many_cells_is_refused(hub_path):
    with pytest.raises(ValueError, match="12 cells"):
        _smoke(hub_path, BINDINGS["team"], workload=load_workload("wl-v2-1"))
