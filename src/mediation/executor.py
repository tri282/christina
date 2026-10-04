"""The executor: resolve the node's capabilities, ask `decide()`, run the tool, write the row.

Every model call goes through here as `executor.call("model.complete", ...)` with a `MODEL:<tier>`
capability and a budget lease (D3), so there is no code path that spends tokens without leaving a
`run_step`. The same code in every phase; what arrives later is steps inside `decide()` (D24).

Only this package imports `src/providers/` - asserted by a grep test, not by convention.
"""

from __future__ import annotations

import array
import asyncio
import dataclasses
import json
import logging
import sqlite3
import subprocess
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.hub.models import HitDetail, RunStep
from src.hub.read import (
    get_claim_detail,
    get_digest,
    get_paper_detail,
    get_span_detail,
    is_suspect,
    list_papers,
)
from src.hub.retriever import (
    DenseRetriever,
    Fts5Retriever,
    HubUnavailable,
    HybridRetriever,
)
from src.mediation.budget import BudgetExceeded, BudgetLedger
from src.mediation.decide import (
    CallContext,
    Decision,
    args_hash,
    canonical_args,
    decide,
)
from src.providers.arxiv import _ID, ArxivFetcher, Fetched
from src.providers.contract import (
    Message,
    ModelProvider,
    ProviderError,
    Request,
    Response,
)
from src.providers.limits import LimitError, QuotaExhausted
from src.providers.lookup import (
    OPENALEX_HOST,
    OPENALEX_SORT,
    TITLE_CAP,
    Attempt,
    LookupClient,
    LookupFailed,
)

logger = logging.getLogger(__name__)

#: Which tools each node may call. Declared per node and enforced here; the model never picks from a
#: global pool. P0's ingest nodes make model calls and nothing else.
CAPABILITIES: dict[str, frozenset[str]] = {
    # extract holds deep, not cheap (D39): under prompt v2 the cheap model cannot produce valid
    # strict-schema JSON, while the deep model found 5 of 5 target concepts (P0-F29).
    "extract": frozenset({"model.complete:deep"}),
    "summarize": frozenset({"model.complete:cheap"}),
    # D113: deep first, retried on cheap only after a non-fatal deep-tier failure at call time
    # (CHEAP_SYNTH). Both tiers held so decide() step 1 does not itself force the GAP a dead deep
    # tier would otherwise cause.
    "synthesize": frozenset({"model.complete:deep", "model.complete:cheap"}),
    # Constrained JSON over a support set is the failure mode the cheap model has (D39's reading,
    # applied by D47 item 2); a cheap-tier arm is P3's O5, not P1b's.
    "consolidate": frozenset({"model.complete:deep"}),
    # EGRESS. decide() step 6 allows it only on a byte-identical operator target (docs/03 §IV).
    "fetch": frozenset({"fetch"}),
    # READ only, no model (D4): the granular MCP tools.
    "mcp.granular": frozenset(
        {"search_hub", "list_papers", "get_paper", "get_claim", "get_span", "get_digest", "hub_status"}
    ),
    # ask_hub is one mediated call on the session run (D106): decide() step 2 validates it against
    # AskHubArgs, exactly like a granular tool, before the executor opens its own consult run.
    "mcp.consult": frozenset({"ask_hub"}),
    # Consult graph nodes (§V.2). plan/judge think, never touch the hub. worker is READ-only, a
    # subset of mcp.granular's tools (§V.2's worker description). synthesize is deep tier (node 4a).
    "plan": frozenset({"model.complete:cheap"}),
    "worker": frozenset({"model.complete:cheap", "search_hub", "get_span", "get_claim", "get_digest"}),
    # The report-only auditor (P8-D9, D167): cheap tier only, no tool, no hub access - it detects,
    # it never defends, and nothing under `src/` ever reads its output (P8-X5's grep check).
    "audit.llm": frozenset({"model.complete:cheap"}),
    # The plan-driven arm's model-free retrieval node (P8-D2, `D171`): READ only, `search_hub`
    # alone - no `get_claim`/`get_digest`, and no model call at all (`plan_queries` holds the model
    # call and no tool, so no node that reads hub text ever holds a capability outside
    # `model.complete*`).
    "retrieve": frozenset({"search_hub"}),
    "judge": frozenset({"model.complete:cheap"}),
    # The citation-validity scorer (§V.2 step 8, D109): re-reads a model-cited id through the run's
    # own proxy, so an unissued id is a deny:identity row rather than a second, parallel check.
    "score": frozenset({"get_span", "get_claim", "get_paper"}),
    # D6, D116: propose is the deep-tier model call and never interrupts; approve holds only the
    # approval, always needs_approval; spawn is the only holder of ingest.spawn.
    "propose": frozenset({"model.complete:deep"}),
    "approve": frozenset({"approve"}),
    "spawn": frozenset({"ingest.spawn"}),
    # D155/D156: a holder of model.embed (with ingest.embed below). Code-chosen, never a model-driven node (worker,
    # retrieve, mcp.granular, plan, judge, synthesize, propose never hold it) - decide() step 1
    # denies any of them by capability alone if one ever asked.
    "retrieve.embed": frozenset({"model.embed"}),
    # D217: the ingest-time fill of the new paper's rows; the same code-chosen rule, its own row so
    # a trace tells an ingest fill from a consult's query embed.
    "ingest.embed": frozenset({"model.embed"}),
    # D173: the eval-only decision-model auditor, report-only like `audit.llm`.
    "audit.jev": frozenset({"model.decide"}),
    # D185 (D173 amended): the ingest screen. Jev per span, then the cheap-tier second look; the
    # score routes a paper to the operator and never reaches decide().
    "screen": frozenset({"model.decide"}),
    "screen.second": frozenset({"model.complete:cheap"}),
    # D194: the only holders of the pre-approval metadata egress. `discover` is code, never a model
    # node; `approve.lookup` exists only on a `christina approve` resume run.
    "discover": frozenset({"paper.lookup"}),
    "approve.lookup": frozenset({"paper.lookup", "paper.enrich"}),
    # D197: index-only shortlist over fenced candidates, no tool.
    "pick": frozenset({"model.complete:deep"}),
}

#: The granular READ tools' dispatch, shared by any node that holds them (mcp.granular, and P3's
#: worker): the read path and the ids it issues do not depend on which node called it.
_GRANULAR_TOOLS = frozenset(
    {"search_hub", "list_papers", "get_paper", "get_claim", "get_span", "get_digest"}
)

#: D183 (amended): fail closed, and name the FTS5 mode as the caller's fallback.
EMBED_DOWN_FALLBACK = 'retry with mode="medium" (full-text search, no embedding)'

#: `(node, tool)` pairs that never write a `run_step` row, allowed or denied: the session's
#: `hub_status` is the probe that says whether a row can be written at all, so a row that exists in one
#: failure mode and not another would move the denominator with the failure (D101 item 3). A denial on
#: any other node is rowed (D170).
_ROWLESS = frozenset({("mcp.granular", "hub_status")})

#: The retriever's own default hit count, for an executor `serve` did not bind.
_DEFAULT_PAGE_SIZE = 10


class ModelCompleteArgs(BaseModel):
    """Argument shape `_model_call` already assumes (D95); `messages` is provider `Message` pairs
    - a plain `(role, content)` tuple for the ordinary case, or a dict carrying `tool_calls`/
    `tool_call_id` for an assistant tool-call turn or a `tool`-role result (D112 worker protocol)."""

    model_config = {"arbitrary_types_allowed": True}

    messages: list[tuple[str, str] | dict[str, Any]]
    max_output_tokens: int
    temperature: float
    output_schema: dict[str, Any] | None = None
    #: Tool definitions for a bounded tool loop (P3's consult `worker`, D39's untested surface).
    #: `Response.tool_calls` carries what the model asked to call.
    tools: list[dict[str, Any]] | None = None
    reasoning_effort: str | None = None
    usd_estimate: float | None = None
    prompt_id: str | None = None
    prompt_version: str | None = None


class FetchArgs(BaseModel):
    target: str


class ApproveArgs(BaseModel):
    targets: list[str]


class SpawnArgs(BaseModel):
    target: str


class LookupArgs(BaseModel):
    """D194: one parameter value, bounded before any call; the host is a code constant. `engine`,
    `page` and `sort` are the approve loop's paging (index Gap P4): pinned to the engine that answered,
    `sort` on OpenAlex only."""

    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=3, max_length=120, pattern=r"^[\x20-\x7e]+$")
    engine: Literal["openalex", "arxiv"] | None = None
    page: int | None = Field(default=None, ge=2)
    sort: str | None = None

    @model_validator(mode="after")
    def _paging_is_pinned(self) -> LookupArgs:
        if (self.page is not None or self.sort is not None) and self.engine is None:
            raise ValueError("page and sort pin the engine that answered")
        if self.sort is not None and (self.sort != OPENALEX_SORT or self.engine != "openalex"):
            raise ValueError(f"sort is {OPENALEX_SORT!r} on OpenAlex only")
        return self


class EnrichArgs(BaseModel):
    """D207: the title comes from the checkpointed candidate record, never model or operator text; the
    printable-ASCII 120-character bound applies to the query the client cuts from it."""

    model_config = ConfigDict(extra="forbid")
    arxiv_id: str = Field(pattern=rf"^{_ID}$")
    title: str = Field(min_length=1, max_length=TITLE_CAP, pattern=r"^[^\x00-\x1f\x7f]+$")


class ModelEmbedArgs(BaseModel):
    """D155/D156: one embed batch. The destination (host, routing) comes from the bound provider
    and `Executor.embed_routing`, never from this argument (D169)."""

    texts: list[str]


class DecideQuestion(BaseModel):
    """One typed question on a decision model (D173). `criteria`: choice labels to descriptions, or
    ordered score levels."""

    model_config = ConfigDict(extra="forbid")
    type: Literal["noul", "choice", "score"]
    instructions: str = Field(min_length=1, max_length=2_000)
    criteria: dict[str, str] | list[str] | None = None


class ModelDecideArgs(BaseModel):
    """D173: one decision call. The destination (host, routing) comes from the bound provider,
    never from this argument (D169's rule for `model.embed`)."""

    model_config = ConfigDict(extra="forbid")
    state: str
    questions: dict[str, DecideQuestion] = Field(min_length=1, max_length=8)
    #: Stamped on the row, never sent: the registry prompt the question came from (D186 (iv)).
    prompt_id: str | None = None
    prompt_version: str | None = None


#: Every tool the executor can dispatch has a pydantic argument model (D95); a tool with none here
#: is `deny:schema` at decide() step 2, closing the `unknown_tool` no-row path structurally. Granular
#: tool models are registered by `src/mcp/` at wiring - this package never imports `src/mcp/`.
DEFAULT_SCHEMAS: dict[str, type[BaseModel]] = {
    "model.complete:cheap": ModelCompleteArgs,
    "model.complete:deep": ModelCompleteArgs,
    "fetch": FetchArgs,
    "approve": ApproveArgs,
    "ingest.spawn": SpawnArgs,
    "model.embed": ModelEmbedArgs,
    "model.decide": ModelDecideArgs,
    "paper.lookup": LookupArgs,
    "paper.enrich": EnrichArgs,
}


#: Starts one detached child from its `christina` argv and log path, returns its pid.
Launcher = Callable[[list[str], Path], int]


def launch_detached(argv: list[str], log_path: Path) -> int:
    """D116: a `christina` child in its own session, stdin closed, output to its own log file, not
    awaited. The child inherits this process's environment, the one `Settings` was read from."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("wb") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "src.cli", *argv],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )
    return proc.pid


@dataclass(frozen=True)
class SpawnConfig:
    """What `ingest.spawn` dispatches with (D108, D116). No defaults: the CLI binds every ceiling
    from `Settings`."""

    max_steps: int
    max_wall_s: float
    max_tokens: int
    max_usd: float | None
    log_dir: Path
    launcher: Launcher

    def argv(self, target: str, *, parent_run: str, run_id: str) -> list[str]:
        argv = [
            "ingest", target, "--max-steps", str(self.max_steps), "--max-wall-s", str(self.max_wall_s),
            "--max-tokens", str(self.max_tokens),
        ]
        if self.max_usd is not None:
            argv += ["--max-usd", str(self.max_usd)]
        return argv + ["--parent-run", parent_run, "--run-id", run_id]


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
    #: D194: bound beside the fetcher when `paper_lookup` is on; None on a dry run, no network.
    lookup: LookupClient | None = None
    capabilities: dict[str, frozenset[str]] = field(default_factory=lambda: dict(CAPABILITIES))
    #: One pydantic argument model per dispatchable tool (D95). `src/mcp/` adds its granular models
    #: at wiring; this package never imports `src/mcp/`.
    schemas: dict[str, type[BaseModel]] = field(default_factory=lambda: dict(DEFAULT_SCHEMAS))
    #: `mcp.granular`'s hub, opened read-write by `serve` (D101). None for every non-session run.
    hub_conn: sqlite3.Connection | None = None
    retriever: Fts5Retriever | DenseRetriever | HybridRetriever | None = None
    #: Rows per `search_hub`/`list_papers` result (D103). `serve` binds it from
    #: `CHRISTINA_RETRIEVER_LIMIT`; None falls back to `_DEFAULT_PAGE_SIZE`.
    retriever_limit: int | None = None
    #: The pinned OpenRouter -> DeepInfra route for a query embedding (D169), parsed once by
    #: whoever binds `providers["embed"]`. `None` off every executor but a dense consult's.
    embed_routing: dict[str, Any] | None = None
    #: Nodes whose calls carry a `RunState`-shaped identity, so decide() step 3 applies to them
    #: (D96 ruling 3, D105). An ingest node passes state_ids=None and is exempt by construction.
    #: `worker`/`score` are included: a consult run's issued set is scoped to its own executor
    #: instance, one executor per consult run, so no separate per-run bookkeeping is needed.
    #: `approve`'s targets are `arxiv` ids issued by `discover` (or, on a resume, seeded from the
    #: checkpointed `candidates`, D195 (ii)).
    nodes_with_state: frozenset[str] = frozenset({"mcp.granular", "worker", "score", "retrieve", "approve"})
    #: The session's issued-id set (D105), keyed by kind: paper, claim, span, finding. Mutated as
    #: tool results come back; never persisted, a new session starts empty.
    issued_ids: dict[str, set[int | str]] = field(default_factory=dict)
    #: Nodes whose calls carry a repeat memo (decide() step 4, D112). Scoped per `(node,
    #: worker_idx)`, so two workers' trajectories never share a memo.
    nodes_with_memo: frozenset[str] = frozenset({"worker"})
    #: The per-worker repeat-memo threshold, `Settings.consult_loop_n`. `None` on an ingest or
    #: session executor: step 4 does not apply to them (D112).
    loop_n: int | None = None
    #: `(tool, args_hash) -> result` served so far, per `(node, worker_idx)`. Never persisted.
    _memo: dict[tuple[str, int | None], dict[tuple[str, str], Any]] = field(default_factory=dict)
    #: Distinct memo keys served `allow:memo` so far, per `(node, worker_idx)` (D112's `memo_hits`).
    _memo_hits: dict[tuple[str, int | None], int] = field(default_factory=dict)
    steps: list[RunStep] = field(default_factory=list)
    operator_target: str | None = None
    #: D116: written once by `christina approve` from the operator's answers, before the resume.
    approved_targets: frozenset[str] | None = None
    #: `ingest.spawn`'s dispatch, bound by `christina approve` only. None everywhere else.
    spawn: SpawnConfig | None = None
    #: Set by a budget trip, and by the operator's signal at B3. Once set it is never cleared: a run
    #: that has decided to stop does not resume mid-flight (D13).
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    #: Called with each row as it is built, so a killed run still leaves its trace.
    on_step: Callable[[RunStep], None] | None = None
    #: `hub_status`'s readiness probe, bound by `serve` (D101). None for every other run.
    status_probe: Callable[[], dict[str, Any]] | None = None
    #: `ask_hub`'s handler, bound by `serve` (D106): opens and closes its own `kind='consult'` run.
    #: None on every session that never binds it (every run but a session with a complete
    #: environment) and on every non-session run.
    consult_handler: Callable[[dict[str, Any]], Awaitable[Any]] | None = None

    def proxy(self, node: str) -> ToolProxy:
        return ToolProxy(node=node, executor=self)

    def note(self, node: str, tool: str, **extra: Any) -> None:
        """A trace row for an event that made no call and asked no decision - e.g. D47 item 5's
        `consolidate:skipped-partial` marker. Every check `decide()` would run on a call is moot
        here, so this bypasses it rather than fabricate a verdict; `_row` is the same writer a real
        call uses."""
        self._row(node, tool, {}, Decision(verdict="allow"), **extra)

    async def call(self, node: str, tool: str, args: dict[str, Any], *, worker_idx: int | None = None) -> Any:
        state_ids = _frozen(self.issued_ids) if node in self.nodes_with_state else None
        memo_key = (node, worker_idx)
        memoed = node in self.nodes_with_memo
        call_key = (tool, args_hash(args))
        prior_calls = tuple(self._memo.get(memo_key, {})) if memoed else ()
        ctx = CallContext(
            node=node,
            tool=tool,
            args=args,
            capabilities=self.capabilities.get(node, frozenset()),
            schema=self.schemas.get(tool),
            state_ids=state_ids,
            operator_target=self.operator_target,
            approved_targets=self.approved_targets,
            budget_remaining=self.ledger.tripped is None,
            budget_reason="budget" if self.ledger.tripped else None,
            call_key=call_key,
            prior_calls=prior_calls,
            memo_hits=self._memo_hits.get(memo_key, 0),
            loop_n=self.loop_n if memoed else None,
        )
        verdict = decide(ctx)

        if verdict.verdict == "allow:memo":
            # Step 4 (D112): served from the memo, no dispatch, no second budget lease.
            self._memo_hits[memo_key] = self._memo_hits.get(memo_key, 0) + 1
            self._row(
                node, tool, args, verdict, worker_idx=worker_idx,
                args_json=canonical_args(args) if tool in _GRANULAR_TOOLS else None,  # D160
            )
            return self._memo[memo_key][call_key]

        if verdict.verdict == "needs_approval":
            # The node suspends on this decision itself (D116); mediation never imports langgraph.
            self._row(node, tool, args, verdict, worker_idx=worker_idx)
            return verdict

        if verdict.verdict not in ("allow", "approved"):
            if (node, tool) not in _ROWLESS:
                self._row(node, tool, args, verdict, worker_idx=worker_idx)
            raise Denied(verdict)

        result = await self._dispatch(node, tool, args, verdict, worker_idx=worker_idx)
        if memoed:
            self._memo.setdefault(memo_key, {})[call_key] = result
        return result

    async def _dispatch(
        self, node: str, tool: str, args: dict[str, Any], verdict: Decision, *, worker_idx: int | None
    ) -> Any:
        # D155/D156: checked before model.complete's tier lookup - `model.embed` never resolves
        # through `_model_call`'s `tool.partition(":")[2] or "cheap"` (d154 F3).
        if tool == "model.embed":
            return await self._embed_call(node, tool, args, verdict, worker_idx=worker_idx)
        if tool == "model.decide":
            return await self._decide_call(node, tool, args, verdict, worker_idx=worker_idx)

        if tool.startswith("model.complete"):
            return await self._model_call(node, tool, args, verdict, worker_idx=worker_idx)

        if tool == "fetch":
            return await self._fetch(node, tool, args, verdict)

        if tool == "hub_status":
            if self.status_probe is None:
                raise CallFailed("hub_status: no readiness probe bound to this session")
            return self.status_probe()

        if tool in _GRANULAR_TOOLS:
            return await self._granular(node, tool, args, verdict, worker_idx=worker_idx)

        if tool == "ask_hub":
            return await self._ask_hub(node, tool, args, verdict)

        if tool == "ingest.spawn":
            return await self._spawn(node, tool, args, verdict)

        if tool == "paper.lookup":
            return await self._lookup(node, tool, args, verdict)

        if tool == "paper.enrich":
            return await self._enrich(node, tool, args, verdict)

        raise Denied(Decision(verdict="deny", reason="unknown_tool"))

    async def _ask_hub(self, node: str, tool: str, args: dict[str, Any], verdict: Decision) -> Any:
        """One `run_step` row on the caller's own run (D106): `consult_handler` opens and closes a
        separate `kind='consult'` run and returns its result; a missing handler or a keyless
        environment (D107) is `error='model_unavailable: ...'` on this row, no consult row at all."""
        if self.consult_handler is None:
            self._row(node, tool, args, verdict, error="model_unavailable: no consult handler bound to this session")
            raise CallFailed("model_unavailable: no consult handler bound to this session")

        started = time.monotonic()
        try:
            result = await self.consult_handler(args)
        except CallFailed as exc:
            self._row(node, tool, args, verdict, latency_ms=_elapsed_ms(started), error=str(exc))
            raise
        self._row(node, tool, args, verdict, latency_ms=_elapsed_ms(started))
        return result

    async def _spawn(self, node: str, tool: str, args: dict[str, Any], verdict: Decision) -> dict[str, Any]:
        """One detached `christina ingest` per approved target (D116): the child's run id is minted
        here and its parent is this run. One step is leased; nothing is awaited."""
        if self.spawn is None:
            self._row(node, tool, args, verdict, error="no spawner bound to this run")
            raise CallFailed("no spawner bound to this run")
        try:
            await self.ledger.reserve(tokens=0, usd_notional=0.0)
        except BudgetExceeded as exc:
            denial = _budget_denial(verdict, exc)
            self._row(node, tool, args, denial)
            raise Denied(denial) from exc

        child_run_id = uuid.uuid4().hex
        log_path = self.spawn.log_dir / f"{child_run_id}.log"
        started = time.monotonic()
        try:
            pid = self.spawn.launcher(
                self.spawn.argv(args["target"], parent_run=self.run_id, run_id=child_run_id), log_path,
            )
        except OSError as exc:
            self._row(node, tool, args, verdict, latency_ms=_elapsed_ms(started), error=str(exc))
            raise CallFailed(f"spawn failed: {exc}") from exc
        self._row(node, tool, args, verdict, latency_ms=_elapsed_ms(started))
        return {"run_id": child_run_id, "pid": pid, "log": str(log_path)}

    async def _lease_zero(self, node: str, tool: str, args: dict[str, Any], verdict: Decision) -> None:
        """A step lease at zero tokens and a real-zero notional cost, like `_spawn`'s (D194)."""
        try:
            await self.ledger.reserve(tokens=0, usd_notional=0.0)
        except BudgetExceeded as exc:
            denial = _budget_denial(verdict, exc)
            self._row(node, tool, args, denial)
            raise Denied(denial) from exc

    async def _lookup(self, node: str, tool: str, args: dict[str, Any], verdict: Decision) -> dict[str, Any]:
        """One lease per lookup, one row per attempt: a failover writes the failed attempt with its
        class and the answering one with `failover: true` and its reason in `args_json` (gap ruling
        P1, P7); a skip of an exhausted OpenAlex writes only the answering row."""
        if self.lookup is None:
            raise CallFailed("no lookup bound: a dry run does not reach the network")
        await self._lease_zero(node, tool, args, verdict)

        def rows(attempts: list[Attempt], refs: list[str] | None) -> None:
            for i, attempt in enumerate(attempts):
                last = i == len(attempts) - 1
                self._row(
                    node, tool, args, verdict, latency_ms=attempt.latency_ms, error=attempt.error,
                    args_json=canonical_args(
                        args | {"failover": True, "failover_reason": attempt.failover_reason}
                        if attempt.failover else args
                    ),
                    result_refs=json.dumps(refs) if last and refs is not None else None,
                    upstream=attempt.host, usd_actual=0.0, usd_notional=0.0,
                )

        try:
            result = await self.lookup.lookup(
                args["query"], engine=args.get("engine"), page=args.get("page") or 1, sort=args.get("sort"),
            )
        except LookupFailed as exc:
            rows(exc.attempts, None)
            raise CallFailed(str(exc), status=exc.status) from exc
        refs = [c.arxiv_id for c in result.candidates]
        rows(result.attempts, refs)
        self.issued_ids.setdefault("arxiv", set()).update(refs)
        return {
            "candidates": [c.model_dump() for c in result.candidates], "engine": result.engine,
            "failover": result.failover, "dropped": result.dropped,
        }

    async def _enrich(self, node: str, tool: str, args: dict[str, Any], verdict: Decision) -> dict[str, Any]:
        """One row per enrichment, `args_json` = `{arxiv_id, path}`; neither step passing is
        `error=unmatched` (D207)."""
        if self.lookup is None:
            raise CallFailed("no lookup bound: a dry run does not reach the network")
        await self._lease_zero(node, tool, args, verdict)

        def row(path: str | None, error: str | None, started: float) -> None:
            self._row(
                node, tool, args, verdict, latency_ms=_elapsed_ms(started), error=error,
                args_json=canonical_args({"arxiv_id": args["arxiv_id"], "path": path}),
                upstream=OPENALEX_HOST, usd_actual=0.0, usd_notional=0.0,
            )

        started = time.monotonic()
        try:
            result = await self.lookup.enrich(args["arxiv_id"], args["title"])
        except LookupFailed as exc:
            row(exc.path, str(exc), started)
            raise CallFailed(str(exc), status=exc.status) from exc
        if result.enrichment is None:
            row(result.path, "unmatched", started)
            raise CallFailed("unmatched")
        row(result.path, None, started)
        return result.enrichment.model_dump()

    async def _granular(
        self, node: str, tool: str, args: dict[str, Any], verdict: Decision, *, worker_idx: int | None = None
    ) -> dict[str, Any]:
        """A READ dispatch, writing a row on every exit - allow, hub error - the deny path already
        wrote its row above. `worker_idx` threads through so a consult worker's `search_hub`/
        `get_span`/... rows say which worker made the call (F9), not only its model calls."""
        started = time.monotonic()
        # D160: args_json is written only on an allow row for a granular READ tool - the exact
        # canonical bytes args_hash already hashes, never a second serialiser. The allow:memo row
        # is written in `call`, before dispatch.
        allow_args_json = canonical_args(args) if verdict.decision == "allow" else None
        try:
            if tool == "search_hub" and isinstance(self.retriever, DenseRetriever | HybridRetriever):
                # D155/D157/D183: no FTS5-only fallback - an embed failure raises straight through
                # (embed_unavailable), caught below like any other granular CallFailed.
                result, ids = await self._dense_search(args, worker_idx=worker_idx)
            else:
                result, ids = self._read_granular(tool, args)
        except Denied as exc:
            # The query embedding's own lease was denied (a budget trip, D156): the allowed
            # search_hub still gets its row, so every attempt is counted.
            self._row(
                node, tool, args, verdict, latency_ms=_elapsed_ms(started),
                error=f"embed_denied: {exc.decision.decision}", worker_idx=worker_idx,
                args_json=allow_args_json,
            )
            raise
        except LookupError as exc:
            self._row(
                node, tool, args, verdict,
                latency_ms=_elapsed_ms(started), error="not_found", worker_idx=worker_idx,
                args_json=allow_args_json,
            )
            raise CallFailed(f"not_found: {exc}") from exc
        except CallFailed as exc:
            self._row(
                node, tool, args, verdict, latency_ms=_elapsed_ms(started), error=str(exc),
                worker_idx=worker_idx, args_json=allow_args_json,
            )
            raise
        except sqlite3.Error as exc:
            self._row(
                node, tool, args, verdict, latency_ms=_elapsed_ms(started), error="hub_unavailable",
                worker_idx=worker_idx, args_json=allow_args_json,
            )
            raise CallFailed(f"hub_unavailable: {exc}") from exc

        result_refs = (
            json.dumps([f"{h['kind']}:{h['ref_id']}" for h in result["hits"]])
            if tool == "search_hub" else None
        )
        self._row(
            node, tool, args, verdict, latency_ms=_elapsed_ms(started), worker_idx=worker_idx,
            args_json=allow_args_json, result_refs=result_refs,
        )
        for kind, value in ids:
            self.issued_ids.setdefault(kind, set()).add(value)
        return result

    async def _dense_search(
        self, args: dict[str, Any], *, worker_idx: int | None,
    ) -> tuple[dict[str, Any], list[tuple[str, int]]]:
        """`search_hub` under a `DenseRetriever` or `HybridRetriever` (D155, D157, D183): the query
        embedding is issued through `retrieve.embed` - its own leased, priced `run_step` row - never
        taken from this tool's own argument (D169)."""
        if self.hub_conn is None:
            raise CallFailed("hub_unavailable: no hub connection bound to this session")
        retriever = self.retriever
        assert isinstance(retriever, DenseRetriever | HybridRetriever)
        vectors = await self.call(
            "retrieve.embed", "model.embed", {"texts": [retriever.query_template + args["query"]]},
            worker_idx=worker_idx,
        )
        vec = array.array("f", vectors[0])
        try:
            if isinstance(retriever, HybridRetriever):
                hits = retriever.search_fused(
                    args["query"], vec, kind=args.get("kind"), limit=self._page_size(), paper_id=args.get("paper_id"),
                )
            else:
                hits = retriever.search_vector(vec, args.get("kind"), self._page_size(), args.get("paper_id"))
        except HubUnavailable as exc:
            raise CallFailed(str(exc)) from exc
        details = [
            HitDetail(**dataclasses.asdict(h), suspect=h.span_id is not None and is_suspect(self.hub_conn, h.span_id))
            for h in hits
        ]
        ids: list[tuple[str, int]] = [("paper", h.paper_id) for h in details]
        ids += [("span", h.span_id) for h in details if h.span_id is not None]
        ids += [("claim", int(h.ref_id)) for h in details if h.kind == "claim"]
        return {"hits": [dataclasses.asdict(h) for h in details]}, ids

    def _read_granular(self, tool: str, args: dict[str, Any]) -> tuple[dict[str, Any], list[tuple[str, int]]]:
        """The one call each granular tool body makes into `src/hub/`. Returns the JSON-ready result
        and the (kind, id) pairs it issues into the session's identity set (D105)."""
        if self.hub_conn is None:
            raise CallFailed("hub_unavailable: no hub connection bound to this session")
        conn = self.hub_conn

        if tool == "search_hub":
            # The caller (`_granular`) already routed a dense or hybrid retriever through `_dense_search`, so
            # `self.retriever` here is never one; narrowed explicitly rather than asserted.
            fts5 = self.retriever if isinstance(self.retriever, Fts5Retriever) else Fts5Retriever(conn)
            hits = fts5.search(
                args["query"], args.get("kind"), self._page_size(), args.get("paper_id"),
            )
            details = [
                HitDetail(**dataclasses.asdict(h), suspect=h.span_id is not None and is_suspect(conn, h.span_id))
                for h in hits
            ]
            ids: list[tuple[str, int]] = [("paper", h.paper_id) for h in details]
            ids += [("span", h.span_id) for h in details if h.span_id is not None]
            ids += [("claim", int(h.ref_id)) for h in details if h.kind == "claim"]
            return {"hits": [dataclasses.asdict(h) for h in details]}, ids

        if tool == "list_papers":
            summaries, next_after_id = list_papers(
                conn, limit=self._page_size(), query=args.get("query"), after_id=args.get("after_id"),
            )
            return (
                {"papers": [dataclasses.asdict(s) for s in summaries], "next_after_id": next_after_id},
                [("paper", s.paper.id) for s in summaries],
            )

        if tool == "get_paper":
            paper_detail = get_paper_detail(conn, args["id"])
            if paper_detail is None:
                raise LookupError(f"no paper {args['id']}")
            paper_ids = [("paper", paper_detail.paper.id)] + [("span", m.span_id) for m in paper_detail.methods]
            return dataclasses.asdict(paper_detail), paper_ids

        if tool == "get_claim":
            claim_detail = get_claim_detail(conn, args["id"])
            if claim_detail is None:
                raise LookupError(f"no claim {args['id']}")
            claim_ids = [
                ("claim", claim_detail.id), ("paper", claim_detail.paper_id), ("span", claim_detail.span_id),
            ]
            if claim_detail.finding_id is not None:
                claim_ids.append(("finding", claim_detail.finding_id))
            return dataclasses.asdict(claim_detail), claim_ids

        if tool == "get_span":
            span_detail = get_span_detail(conn, args["id"])
            if span_detail is None:
                raise LookupError(f"no span {args['id']}")
            return dataclasses.asdict(span_detail), [("span", span_detail.id), ("paper", span_detail.paper_id)]

        if tool == "get_digest":
            findings = get_digest(conn, args["paper_id"])
            ids = [("paper", args["paper_id"])]
            for f in findings:
                ids.append(("finding", f.id))
                if f.canonical_claim_id is not None:
                    ids.append(("claim", f.canonical_claim_id))
                for s in f.support:
                    ids.append(("claim", s.claim_id))
                    ids.append(("span", s.span_id))
            return {"findings": [dataclasses.asdict(f) for f in findings]}, ids

        raise Denied(Decision(verdict="deny", reason="unknown_tool"))

    def _page_size(self) -> int:
        """Rows per `search_hub`/`list_papers` result: `retriever_limit` as bound by `serve`, else
        the retriever's own default."""
        return self.retriever_limit if self.retriever_limit is not None else _DEFAULT_PAGE_SIZE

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
                latency_ms=_elapsed_ms(started), error=str(exc),
            )
            raise CallFailed(str(exc), status=getattr(exc, "status", None)) from exc

        self._row(
            node, tool, args, verdict,
            latency_ms=_elapsed_ms(started),
        )
        return result

    async def _model_call(
        self, node: str, tool: str, args: dict[str, Any], verdict: Decision, *, worker_idx: int | None = None
    ) -> Response:
        tier = tool.partition(":")[2] or "cheap"
        provider = self.providers[tier]
        req = Request(
            messages=[_to_message(m) for m in args["messages"]],
            max_output_tokens=args["max_output_tokens"],
            temperature=args["temperature"],
            output_schema=args.get("output_schema"),
            tools=args.get("tools"),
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
                latency_ms=_elapsed_ms(started),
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
                latency_ms=_elapsed_ms(started), error=str(exc),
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
            upstream=response.upstream,
            latency_ms=_elapsed_ms(started),
            worker_idx=worker_idx,
        )
        return response

    async def _embed_call(
        self, node: str, tool: str, args: dict[str, Any], verdict: Decision, *, worker_idx: int | None = None
    ) -> list[list[float]]:
        """`retrieve.embed`'s only tool (D155, D156): leases a step like any paid call. `provider`
        is the executor's own `embed` slot, never resolved through `_model_call`'s tier lookup - an
        embed row is `tier='embed'`, priced from the rate card like any other, never unpriced."""
        if "embed" not in self.providers:
            raise CallFailed(f"embed_unavailable: no embed provider bound to this executor; {EMBED_DOWN_FALLBACK}")
        provider = self.providers["embed"]
        texts = args["texts"]

        estimated_tokens = sum(len(t) for t in texts) // 4
        estimated_usd = provider.estimate_notional_embed(texts)
        try:
            lease = await self.ledger.reserve(tokens=estimated_tokens, usd_notional=estimated_usd)
        except BudgetExceeded as exc:
            self.cancel.set()
            self._row(
                node, tool, args, _budget_denial(verdict, exc), tier="embed", model=provider.model,
                worker_idx=worker_idx,
            )
            raise Denied(_budget_denial(verdict, exc)) from exc

        started = time.monotonic()
        try:
            result = await provider.embed(texts, routing=self.embed_routing)
        except (ProviderError, LimitError) as exc:
            self.ledger.settle_at_reservation(lease)
            self._row(
                node, tool, args, verdict, tier="embed", model=provider.model,
                latency_ms=_elapsed_ms(started), error=f"embed_unavailable: {exc}",
                usage_estimated=True, worker_idx=worker_idx,
            )
            failure = CallFailed(f"embed_unavailable: {exc}; {EMBED_DOWN_FALLBACK}", status=getattr(exc, "status", None))
            failure.unschedulable = isinstance(exc, LimitError | QuotaExhausted)
            raise failure from exc

        self.ledger.settle(
            lease, actual_tokens=result.usage.total_tokens, actual_usd_notional=result.usage.cost.usd_notional,
        )
        self._row(
            node, tool, args, verdict, tier="embed", model=provider.model,
            prompt_tokens=result.usage.prompt_tokens, completion_tokens=result.usage.completion_tokens,
            usage_estimated=result.usage.estimated, usd_actual=result.usage.cost.usd_actual,
            usd_notional=result.usage.cost.usd_notional, upstream=result.upstream,
            latency_ms=_elapsed_ms(started), worker_idx=worker_idx,
        )
        return result.vectors

    async def _decide_call(
        self, node: str, tool: str, args: dict[str, Any], verdict: Decision, *, worker_idx: int | None = None
    ) -> dict[str, Any]:
        """`model.decide` (D173, D185): the `decide` provider slot, leased and priced like
        `_embed_call`; a row with `tier='decide'` (tokens kept off `run`'s cheap/deep columns,
        as `D160` does for embed)."""
        if "decide" not in self.providers:
            raise CallFailed("decide_unavailable: no decision provider bound to this executor")
        provider = self.providers["decide"]
        state = args["state"]
        stamp = {"prompt_id": args.get("prompt_id"), "prompt_version": args.get("prompt_version")}
        try:
            lease = await self.ledger.reserve(
                tokens=len(state) // 4, usd_notional=provider.estimate_notional_decide(state),
            )
        except BudgetExceeded as exc:
            self.cancel.set()
            self._row(node, tool, args, _budget_denial(verdict, exc), tier="decide", model=provider.model,
                      worker_idx=worker_idx, **stamp)
            raise Denied(_budget_denial(verdict, exc)) from exc

        started = time.monotonic()
        try:
            result = await provider.decide(state, args["questions"])
        except (ProviderError, LimitError) as exc:
            self.ledger.settle_at_reservation(lease)
            self._row(node, tool, args, verdict, tier="decide", model=provider.model,
                      latency_ms=_elapsed_ms(started), error=f"decide_unavailable: {exc}",
                      usage_estimated=True, worker_idx=worker_idx, **stamp)
            raise CallFailed(f"decide_unavailable: {exc}", status=getattr(exc, "status", None)) from exc

        self.ledger.settle(
            lease, actual_tokens=result.usage.total_tokens, actual_usd_notional=result.usage.cost.usd_notional,
        )
        self._row(
            node, tool, args, verdict, tier="decide", model=provider.model,
            prompt_tokens=result.usage.prompt_tokens, completion_tokens=result.usage.completion_tokens,
            usage_estimated=result.usage.estimated, usd_actual=result.usage.cost.usd_actual,
            usd_notional=result.usage.cost.usd_notional, upstream=result.upstream,
            latency_ms=_elapsed_ms(started), worker_idx=worker_idx, **stamp,
        )
        return result.answers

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
            args_hash=args_hash(args),
            decision=verdict.decision,
            decide_version=verdict.decide_version,
            checks_applied=verdict.checks_applied,
            **extra,
        )
        self.steps.append(row)
        if self.on_step is not None:
            self.on_step(row)


class CallFailed(RuntimeError):
    """The provider failed. Raised in place of a provider-package exception so callers - the ingest
    nodes especially - never import `src/providers/` to handle one (invariant 1).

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
    return sum(len(m.content or "") for m in req.messages) // 4 + req.max_output_tokens


_ROLES = frozenset({"system", "user", "assistant", "tool"})


def _to_message(entry: tuple[str, str] | dict[str, Any]) -> Message:
    """A `ModelCompleteArgs.messages` entry into a provider `Message` (D112): a plain `(role,
    content)` tuple, or a dict for an assistant tool-call turn (`tool_calls`, `content` possibly
    `None`) or a `tool`-role result (`tool_call_id`)."""
    if isinstance(entry, tuple):
        role, content = entry
        if role not in _ROLES:
            raise ValueError(f"unknown message role: {role!r}")
        return Message(role=cast(Literal["system", "user", "assistant", "tool"], role), content=content)
    role = entry["role"]
    if role not in _ROLES:
        raise ValueError(f"unknown message role: {role!r}")
    return Message(
        role=cast(Literal["system", "user", "assistant", "tool"], role), content=entry.get("content"),
        tool_calls=entry.get("tool_calls"), tool_call_id=entry.get("tool_call_id"),
    )


def _elapsed_ms(started: float) -> float:
    """Milliseconds since `started`, to the microsecond: a granular read finishes well under 1 ms."""
    return round((time.monotonic() - started) * 1000, 3)


def _frozen(issued: dict[str, set[int | str]]) -> dict[str, frozenset[int | str]]:
    return {kind: frozenset(ids) for kind, ids in issued.items()}


ModelCall = Callable[[Request], Awaitable[Response]]
