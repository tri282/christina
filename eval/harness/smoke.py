"""One small cell of concurrent virtual users on the fake provider, every call through the executor.
The calls are scripted: `FakeProvider` cannot drive the real consult graph (`tool_calling="none"`)."""

from __future__ import annotations

import asyncio
import logging
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from eval.harness.bindings import Bindings
from eval.harness.model import Stamped, Workload
from src.hub.db import connect
from src.hub.models import RunStep
from src.mcp.models import GRANULAR_SCHEMAS
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import DEFAULT_SCHEMAS, CallFailed, Denied, Executor
from src.providers.contract import ModelProvider, Request, Response
from src.providers.fake import FakeProvider, FaultProvider

logger = logging.getLogger(__name__)

BUSY_TIMEOUT_MS = 5_000
#: Per user. The zero is the point: a call with a price trips it.
BUDGET = TrajectoryBudget(max_steps=100, max_wall_s=60.0, max_tokens=100_000, max_usd=0.0)

_QUESTION = "attention"
_MODEL_ARGS: dict[str, Any] = {
    "messages": [("user", _QUESTION)], "max_output_tokens": 50, "temperature": 0.0,
}


class LatencyProvider:
    """Wraps any adapter and waits before each completion, so a failed call has waited too.

    ceiling: a constant wait at the workload's p50; P1 fits the distribution.
    """

    def __init__(self, inner: object, *, seconds: float) -> None:
        self._inner = inner
        self._seconds = seconds

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def complete(self, req: Request) -> Response:
        await asyncio.sleep(self._seconds)
        return await self._inner.complete(req)  # type: ignore[attr-defined, no-any-return]


class CallRow(Stamped):
    user: int
    principal: str
    node: str
    tool: str
    decision: str
    latency_ms: float | None
    error: str | None


@dataclass
class SmokeReport:
    """`issued` is counted by the driver and `provider_calls` by the adapters, never from `rows`."""

    rows: list[CallRow] = field(default_factory=list)
    issued: int = 0
    provider_calls: int = 0

    def problems(self) -> list[str]:
        """Empty when no call went around the executor."""
        allowed = sum(r.tool.startswith("model.") and r.decision == "allow" for r in self.rows)
        found = []
        if self.issued != len(self.rows):
            found.append(f"{self.issued} calls issued, {len(self.rows)} trace rows")
        if self.provider_calls != allowed:
            found.append(f"{self.provider_calls} provider calls, {allowed} allowed model rows")
        return found


async def run_smoke(
    *, hub_path: Path, workload: Workload, bindings: Bindings, code_rev: str, time_scale: float, fault: str | None,
) -> SmokeReport:
    """`fault` is a `FaultProvider` spec for the consult calls (`503:1`). The hub is opened read-only."""
    cells = workload.cells()
    if len(cells) != 1:
        raise ValueError(f"{workload.workload_id} has {len(cells)} cells; a smoke run takes one")
    (cell,) = cells

    cheap: object = FakeProvider(authority_role="system")
    if fault is not None:
        cheap = FaultProvider(cheap, fault)
    providers = {
        "cheap": LatencyProvider(cheap, seconds=workload.consult_latency.p50_s * time_scale),
        "deep": LatencyProvider(
            FakeProvider(authority_role="system"), seconds=workload.ingest_latency.p50_s * time_scale,
        ),
    }
    process = SpendCeiling(0.0)
    report = SmokeReport()

    async def virtual_user(user: int) -> None:
        principal = bindings.identity(user)

        def keep(step: RunStep) -> None:
            report.rows.append(CallRow(
                workload_id=workload.workload_id, profile=bindings.profile, code_rev=code_rev, time_scale=time_scale,
                user=user, principal=principal, node=step.node, tool=step.tool, decision=step.decision,
                latency_ms=step.latency_ms, error=step.error,
            ))

        with closing(connect(hub_path, busy_timeout_ms=BUSY_TIMEOUT_MS, read_only=True)) as conn:
            executor = Executor(
                run_id=f"{workload.workload_id}-{user}", providers=cast(dict[str, ModelProvider], providers),
                ledger=BudgetLedger(BUDGET, process=process), schemas=DEFAULT_SCHEMAS | GRANULAR_SCHEMAS,
                hub_conn=conn, on_step=keep,
            )

            async def issue(node: str, tool: str, args: dict[str, Any]) -> None:
                report.issued += 1
                try:
                    await bindings.transport(executor, node, tool, args)
                except (CallFailed, Denied) as exc:
                    logger.info("user %d: %s on %s ended as %s", user, tool, node, exc)

            async def ingest() -> None:
                await issue("extract", "model.complete:deep", _MODEL_ARGS)

            for consult in range(user, workload.consults_per_cell, cell.users):
                await issue("worker", "search_hub", {"query": _QUESTION})
                await issue("worker", "model.complete:cheap", _MODEL_ARGS)
                if cell.with_ingest and (consult + 1) % workload.consults_per_ingest == 0:
                    await bindings.runner(ingest)
            # `worker` does not hold `list_papers`: the denial has to leave a row like any other call.
            await issue("worker", "list_papers", {})

    async with asyncio.TaskGroup() as users:
        for user in range(cell.users):
            users.create_task(virtual_user(user))
    report.provider_calls = sum(provider.calls for provider in providers.values())
    return report
