"""The executor: resolve the node's capabilities, ask `decide()`, run the tool, write the row.

Every model call goes through here as `executor.call("model.complete", ...)` with a `MODEL:<tier>`
capability and a budget lease (D3), so there is no code path that spends tokens without leaving a
`run_step`. The same code in every phase; what arrives later is steps inside `decide()` (D24).

Only this package imports `src/providers/` — asserted by a grep test, not by convention.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from src.hub.models import RunStep
from src.mediation.budget import BudgetExceeded, BudgetLedger
from src.mediation.decide import CallContext, Decision, decide
from src.providers.contract import (
    Message,
    ModelProvider,
    ProviderError,
    Request,
    Response,
)

logger = logging.getLogger(__name__)

#: Which tools each node may call. Declared per node and enforced here; the model never picks from a
#: global pool. P0's ingest nodes make model calls and nothing else.
CAPABILITIES: dict[str, frozenset[str]] = {
    "extract": frozenset({"model.complete:cheap"}),
    "summarize": frozenset({"model.complete:cheap"}),
    "synthesize": frozenset({"model.complete:deep"}),
}


@dataclass
class ToolProxy:
    """What a node holds. Carries node identity only and does not filter (D4)."""

    node: str
    executor: Executor

    async def call(self, tool: str, **args: Any) -> Any:
        return await self.executor.call(self.node, tool, args)


@dataclass
class Executor:
    """One per run. `run_id` is a field, not read from the logging ContextVar: a trace row's identity
    must not depend on an ambient value a caller can forget to set."""

    run_id: str
    providers: dict[str, ModelProvider]
    ledger: BudgetLedger
    capabilities: dict[str, frozenset[str]] = field(default_factory=lambda: dict(CAPABILITIES))
    steps: list[RunStep] = field(default_factory=list)
    operator_target: str | None = None

    def proxy(self, node: str) -> ToolProxy:
        return ToolProxy(node=node, executor=self)

    async def call(self, node: str, tool: str, args: dict[str, Any]) -> Any:
        ctx = CallContext(
            node=node,
            tool=tool,
            args=args,
            capabilities=self.capabilities.get(node, frozenset()),
            operator_target=self.operator_target,
            budget_remaining=self.ledger.tripped is None,
            budget_reason="budget" if self.ledger.tripped else None,
        )
        verdict = decide(ctx)
        if verdict.verdict != "allow":
            self._row(node, tool, args, verdict)
            raise Denied(verdict)

        if tool.startswith("model.complete"):
            return await self._model_call(node, tool, args, verdict)

        raise Denied(Decision(verdict="deny", reason="unknown_tool"))

    async def _model_call(self, node: str, tool: str, args: dict[str, Any], verdict: Decision) -> Response:
        tier = tool.partition(":")[2] or "cheap"
        provider = self.providers[tier]
        req = Request(
            messages=[Message(role=role, content=content) for role, content in args["messages"]],
            max_output_tokens=args["max_output_tokens"],
            temperature=args["temperature"],
            output_schema=args.get("output_schema"),
        )

        estimated_tokens = _estimate(req)
        try:
            lease = await self.ledger.reserve(tokens=estimated_tokens, usd_notional=args.get("usd_estimate"))
        except BudgetExceeded as exc:
            self._row(node, tool, args, _budget_denial(verdict, exc), tier=tier, model=provider.model)
            raise Denied(_budget_denial(verdict, exc)) from exc

        started = time.monotonic()
        try:
            response = await provider.complete(req)
        except ProviderError as exc:
            self.ledger.settle_at_reservation(lease)
            self._row(
                node, tool, args, verdict, tier=tier, model=provider.model,
                latency_ms=int((time.monotonic() - started) * 1000), error=str(exc),
                usage_estimated=True,
            )
            raise CallFailed(str(exc)) from exc

        self.ledger.settle(
            lease,
            actual_tokens=response.usage.total_tokens,
            actual_usd_notional=response.usage.cost.usd_notional,
        )
        self._row(
            node, tool, args, verdict, tier=tier, model=provider.model,
            prompt_tokens=response.usage.prompt_tokens,
            completion_tokens=response.usage.completion_tokens,
            usage_estimated=response.usage.estimated,
            usd_actual=response.usage.cost.usd_actual,
            usd_notional=response.usage.cost.usd_notional,
            degraded_capability=",".join(response.degraded_capabilities) or None,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        return response

    def _row(self, node: str, tool: str, args: dict[str, Any], verdict: Decision, **extra: Any) -> None:
        self.steps.append(
            RunStep(
                run_id=self.run_id,
                seq=len(self.steps) + 1,
                node=node,
                tool=tool,
                args_hash=_args_hash(args),
                decision=verdict.decision,
                decide_version=verdict.decide_version,
                checks_applied=verdict.checks_applied,
                **extra,
            )
        )


class CallFailed(RuntimeError):
    """The provider failed. Raised in place of a provider-package exception so callers — the ingest
    nodes especially — never import `src/providers/` to handle one (invariant 1)."""


class Denied(RuntimeError):
    """`decide()` refused the call. Carries the decision so the caller can record the reason."""

    def __init__(self, decision: Decision) -> None:
        super().__init__(decision.decision)
        self.decision = decision


def _budget_denial(verdict: Decision, exc: BudgetExceeded) -> Decision:
    return Decision(
        verdict="deny",
        reason=f"budget:{exc.ceiling}" if exc.ceiling != "budget" else "budget",
        decide_version=verdict.decide_version,
        checks_applied=verdict.checks_applied,
    )


def _estimate(req: Request) -> int:
    return sum(len(m.content) for m in req.messages) // 4 + req.max_output_tokens


def _args_hash(args: dict[str, Any]) -> str:
    import hashlib

    payload = repr(sorted((k, type(v).__name__) for k, v in args.items()))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


ModelCall = Callable[[Request], Awaitable[Response]]
