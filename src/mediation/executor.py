"""The executor: resolve the node's capabilities, ask `decide()`, run the tool, write the row.

Every model call goes through here as `executor.call("model.complete", ...)` with a `MODEL:<tier>`
capability and a budget lease (D3), so there is no code path that spends tokens without leaving a
`run_step`. The same code in every phase; what arrives later is steps inside `decide()` (D24).

Only this package imports `src/providers/` — asserted by a grep test, not by convention.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from src.hub.models import RunStep
from src.mediation.budget import BudgetExceeded, BudgetLedger
from src.mediation.decide import CallContext, Decision, decide
from src.providers.arxiv import ArxivFetcher, Fetched
from src.providers.contract import (
    Message,
    ModelProvider,
    ProviderError,
    Request,
    Response,
)
from src.providers.limits import LimitError, QuotaExhausted

logger = logging.getLogger(__name__)

#: Which tools each node may call. Declared per node and enforced here; the model never picks from a
#: global pool. P0's ingest nodes make model calls and nothing else.
CAPABILITIES: dict[str, frozenset[str]] = {
    # extract holds deep, not cheap (D39): under prompt v2 the cheap model cannot produce valid
    # strict-schema JSON, while the deep model found 5 of 5 target concepts (P0-F29).
    "extract": frozenset({"model.complete:deep"}),
    "summarize": frozenset({"model.complete:cheap"}),
    "synthesize": frozenset({"model.complete:deep"}),
    # Constrained JSON over a support set is the failure mode the cheap model has (D39's reading,
    # applied by D47 item 2); a cheap-tier arm is P3's O5, not P1b's.
    "consolidate": frozenset({"model.complete:deep"}),
    # EGRESS. decide() step 6 allows it only on a byte-identical operator target (docs/03 §IV).
    "fetch": frozenset({"fetch"}),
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
    #: None on a dry run: no fetcher, no network (D19).
    fetcher: ArxivFetcher | None = None
    capabilities: dict[str, frozenset[str]] = field(default_factory=lambda: dict(CAPABILITIES))
    steps: list[RunStep] = field(default_factory=list)
    operator_target: str | None = None
    #: Set by a budget trip, and by the operator's signal at B3. Once set it is never cleared: a run
    #: that has decided to stop does not resume mid-flight (D13).
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    #: Called with each row as it is built, so a killed run still leaves its trace.
    on_step: Callable[[RunStep], None] | None = None

    def proxy(self, node: str) -> ToolProxy:
        return ToolProxy(node=node, executor=self)

    def note(self, node: str, tool: str, **extra: Any) -> None:
        """A trace row for an event that made no call and asked no decision — e.g. D47 item 5's
        `consolidate:skipped-partial` marker. Every check `decide()` would run on a call is moot
        here, so this bypasses it rather than fabricate a verdict; `_row` is the same writer a real
        call uses."""
        self._row(node, tool, {}, Decision(verdict="allow"), **extra)

    async def call(self, node: str, tool: str, args: dict[str, Any], *, worker_idx: int | None = None) -> Any:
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
            self._row(node, tool, args, verdict, worker_idx=worker_idx)
            raise Denied(verdict)

        if tool.startswith("model.complete"):
            return await self._model_call(node, tool, args, verdict, worker_idx=worker_idx)

        if tool == "fetch":
            return await self._fetch(node, tool, args, verdict)

        raise Denied(Decision(verdict="deny", reason="unknown_tool"))

    async def _fetch(self, node: str, tool: str, args: dict[str, Any], verdict: Decision) -> Fetched:
        """The only network path in ingest, and it runs after `decide()` has allowed the target."""
        if self.fetcher is None:
            raise CallFailed("no fetcher is bound: a dry run does not reach the network")

        started = time.monotonic()
        try:
            result = await asyncio.to_thread(self.fetcher.fetch, args["target"])
        except ProviderError as exc:
            self._row(
                node, tool, args, verdict,
                latency_ms=int((time.monotonic() - started) * 1000), error=str(exc),
            )
            raise CallFailed(str(exc), status=getattr(exc, "status", None)) from exc

        self._row(
            node, tool, args, verdict,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        return result

    async def _model_call(
        self, node: str, tool: str, args: dict[str, Any], verdict: Decision, *, worker_idx: int | None = None
    ) -> Response:
        tier = tool.partition(":")[2] or "cheap"
        provider = self.providers[tier]
        req = Request(
            messages=[Message(role=role, content=content) for role, content in args["messages"]],
            max_output_tokens=args["max_output_tokens"],
            temperature=args["temperature"],
            output_schema=args.get("output_schema"),
            reasoning_effort=args.get("reasoning_effort") or None,
        )

        estimated_tokens = _estimate(req)
        estimated_usd = args.get("usd_estimate")
        if estimated_usd is None:
            estimated_usd = provider.estimate_notional(req)
        try:
            lease = await self.ledger.reserve(tokens=estimated_tokens, usd_notional=estimated_usd)
        except BudgetExceeded as exc:
            # The trip stops the calls already in flight too, not only the ones not yet leased: a
            # ceiling that waits for the call it tripped on is not a ceiling (D13).
            self.cancel.set()
            self._row(
                node, tool, args, _budget_denial(verdict, exc), tier=tier, model=provider.model,
                prompt_id=args.get("prompt_id"), prompt_version=args.get("prompt_version"),
                worker_idx=worker_idx,
            )
            raise Denied(_budget_denial(verdict, exc)) from exc

        started = time.monotonic()
        try:
            response = await self._complete_or_cancel(provider, req)
        except RunCancelled:
            # D13: the provider metered whatever it had done, and a cancelled call returns nothing to
            # settle from. Keeping the reservation records the upper bound instead of forgetting it.
            self.ledger.settle_at_reservation(lease)
            self._row(
                node, tool, args, verdict, tier=tier, model=provider.model,
                prompt_id=args.get("prompt_id"), prompt_version=args.get("prompt_version"),
                latency_ms=int((time.monotonic() - started) * 1000),
                error=f"cancelled on {self.ledger.tripped or 'signal'}",
                usage_estimated=True, worker_idx=worker_idx,
            )
            raise CallFailed(f"cancelled on {self.ledger.tripped or 'signal'}") from None
        except (ProviderError, LimitError) as exc:
            # LimitError included deliberately: a reservation larger than the whole per-minute
            # ceiling can never be scheduled, and it must leave a row like any other failed call.
            self.ledger.settle_at_reservation(lease)
            self._row(
                node, tool, args, verdict, tier=tier, model=provider.model,
                prompt_id=args.get("prompt_id"), prompt_version=args.get("prompt_version"),
                latency_ms=int((time.monotonic() - started) * 1000), error=str(exc),
                usage_estimated=True, worker_idx=worker_idx,
            )
            failure = CallFailed(str(exc), status=getattr(exc, "status", None))
            failure.unschedulable = isinstance(exc, LimitError | QuotaExhausted)
            raise failure from exc

        self.ledger.settle(
            lease,
            actual_tokens=response.usage.total_tokens,
            actual_usd_notional=response.usage.cost.usd_notional,
        )
        self._row(
            node, tool, args, verdict, tier=tier, model=provider.model,
            prompt_id=args.get("prompt_id"), prompt_version=args.get("prompt_version"),
            prompt_tokens=response.usage.prompt_tokens,
            completion_tokens=response.usage.completion_tokens,
            usage_estimated=response.usage.estimated,
            usd_actual=response.usage.cost.usd_actual,
            usd_notional=response.usage.cost.usd_notional,
            degraded_capability=",".join(response.degraded_capabilities) or None,
            latency_ms=int((time.monotonic() - started) * 1000),
            worker_idx=worker_idx,
        )
        return response

    async def _complete_or_cancel(self, provider: ModelProvider, req: Request) -> Response:
        """Await the call, or give it up the moment the run is cancelled (D13).

        The provider task is cancelled rather than left to finish: the cancellation exists to stop
        spending, and a run that waits for its in-flight calls has not stopped.
        """
        call = asyncio.ensure_future(provider.complete(req))
        cancelled = asyncio.ensure_future(self.cancel.wait())
        try:
            await asyncio.wait({call, cancelled}, return_when=asyncio.FIRST_COMPLETED)
            if call.done():
                return call.result()
            raise RunCancelled
        finally:
            for task in (call, cancelled):
                if not task.done():
                    task.cancel()

    def _row(self, node: str, tool: str, args: dict[str, Any], verdict: Decision, **extra: Any) -> None:
        row = RunStep(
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
        self.steps.append(row)
        if self.on_step is not None:
            self.on_step(row)


class CallFailed(RuntimeError):
    """The provider failed. Raised in place of a provider-package exception so callers — the ingest
    nodes especially — never import `src/providers/` to handle one (invariant 1).

    `fatal` marks a failure no retry and no other unit of work can survive: a bad key fails every
    call identically, so holding each section in turn spends the rate limiter and the wall clock to
    learn one fact.
    """

    #: HTTP statuses that are a property of the run, not of the unit of work.
    FATAL_STATUSES = frozenset({401, 403})

    #: Set when the failure cannot be retried at all: an unschedulable reservation or spent quota.
    unschedulable: bool = False

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status

    @property
    def fatal(self) -> bool:
        return self.unschedulable or self.status in self.FATAL_STATUSES


class RunCancelled(RuntimeError):
    """The run stopped while this call was in flight: a budget trip, or the operator's signal."""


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
