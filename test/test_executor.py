"""The executor: no spend without a row, denials are recorded, a budget trip degrades."""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path

import pytest

from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.decide import CHECKS_APPLIED
from src.mediation.executor import (
    CAPABILITIES,
    DEFAULT_SCHEMAS,
    CallFailed,
    Denied,
    Executor,
    SpawnConfig,
)
from src.mediation.wiring import build as build_wiring
from src.providers.contract import (
    FREE,
    UNPRICED,
    Capabilities,
    Cost,
    Message,
    ProviderError,
    Request,
    Response,
    Usage,
)
from src.providers.lookup import (
    ARXIV_HOST,
    OPENALEX_HOST,
    Attempt,
    Candidate,
    Enrichment,
    EnrichResult,
    LookupFailed,
    LookupResult,
)
from src.telemetry import scope

#: A real, non-zero notional cost, so a max_usd ceiling has something to bite on.
PRICED = Cost(usd_actual=0.002, usd_notional=0.002, metered=True, rate_card="test")

CAPS = Capabilities(
    structured_output="native",
    tool_calling="native",
    streaming=False,
    max_context_tokens=131_072,
    max_output_tokens=32_768,
    rate_limit_signal="reset_header",
)


class FakeProvider:
    name = "fake"
    model = "fake-1"
    caps = CAPS
    authority_role = "system"

    def __init__(self, *, fail: Exception | None = None, cost=FREE, degraded=()) -> None:
        self.calls = 0
        self._fail = fail
        self._cost = cost
        self._degraded = list(degraded)

    def estimate_notional(self, req: Request) -> float | None:
        return self._cost.usd_notional

    async def complete(self, req: Request) -> Response:
        self.calls += 1
        if self._fail:
            raise self._fail
        return Response(
            text="ok",
            usage=Usage(prompt_tokens=10, completion_tokens=5, model=self.model, cost=self._cost),
            finish_reason="stop",
            degraded_capabilities=self._degraded,
        )


def executor(provider: FakeProvider | None = None, **budget_overrides) -> tuple[Executor, FakeProvider]:
    p = provider or FakeProvider()
    budget = TrajectoryBudget(
        **({"max_steps": 10, "max_wall_s": 60.0, "max_tokens": 10_000, "max_usd": None} | budget_overrides)
    )
    return Executor(run_id="run-1", providers={"cheap": p, "deep": p}, ledger=BudgetLedger(budget, process=SpendCeiling(100.0))), p


#: What a node passes: a description of the call, never a provider Request. The executor shapes it,
#: so nothing outside mediation imports the providers package (invariant 1).
CALL_ARGS = {"messages": [("user", "hello")], "max_output_tokens": 64, "temperature": 0.0}


def call(ex: Executor, node="extract", tool="model.complete:deep", **args):
    with scope(run_id="run-1", node=node):
        return asyncio.run(ex.call(node, tool, CALL_ARGS | args))


def test_a_model_call_leaves_exactly_one_row():
    ex, provider = executor()
    call(ex)
    assert provider.calls == 1
    assert len(ex.steps) == 1
    row = ex.steps[0]
    assert (row.decision, row.tool, row.node) == ("allow", "model.complete:deep", "extract")
    assert (row.prompt_tokens, row.completion_tokens) == (10, 5)
    assert row.run_id == "run-1"


def test_a_model_call_row_stamps_the_router_reported_upstream():
    """R3 / D161 i: the upstream `complete()` read off the router is on the `model.complete` row."""

    class RoutedProvider(FakeProvider):
        async def complete(self, req: Request) -> Response:
            response = await super().complete(req)
            return dataclasses.replace(response, upstream="Anthropic")

    ex, _ = executor(RoutedProvider())
    call(ex)
    assert ex.steps[0].upstream == "Anthropic"


def test_a_denied_call_never_reaches_the_provider_but_still_leaves_a_row():
    ex, provider = executor()
    with pytest.raises(Denied):
        call(ex, tool="model.complete:cheap")  # extract holds deep only (D39)
    assert provider.calls == 0
    assert ex.steps[0].decision == "deny:capability"


def test_a_denied_hub_status_off_the_session_probe_leaves_a_row():
    ex, _ = executor()
    with pytest.raises(Denied), scope(run_id="run-1", node="worker"):
        asyncio.run(ex.call("worker", "hub_status", {}))
    assert [(s.node, s.tool, s.decision) for s in ex.steps] == [("worker", "hub_status", "deny:capability")]


def test_a_budget_trip_denies_and_records_the_ceiling():
    ex, provider = executor(max_tokens=1)
    with pytest.raises(Denied):
        call(ex)
    assert provider.calls == 0
    assert ex.steps[0].decision == "deny:budget:tokens"


def test_every_row_carries_the_decide_stamps():
    ex, _ = executor()
    call(ex)
    row = ex.steps[0]
    assert row.decide_version and row.checks_applied == CHECKS_APPLIED


def test_a_provider_failure_settles_at_the_reservation_and_marks_the_usage_estimated():
    ex, _ = executor(FakeProvider(fail=ProviderError("boom")))
    with pytest.raises(CallFailed, match="boom"):
        call(ex)
    row = ex.steps[0]
    assert row.error == "boom"
    assert row.usage_estimated is True
    assert ex.ledger.tokens > 0


class _PricedEstimateUnpricedActual(FakeProvider):
    def estimate_notional(self, req: Request) -> float | None:
        return 0.001


def test_an_unpriced_call_reports_no_notional_rather_than_zero():
    ex, _ = executor(_PricedEstimateUnpricedActual(cost=UNPRICED))
    call(ex)
    assert ex.steps[0].usd_notional is None


def test_an_unpriced_estimate_is_denied_by_the_process_ceiling_without_a_run_ceiling():
    """D176: the process ceiling is always set, so the ledger's unpriced trip always applies."""
    ex, provider = executor(FakeProvider(cost=UNPRICED))
    with pytest.raises(Denied, match="unpriced"):
        call(ex)
    assert provider.calls == 0


def test_a_priced_call_passes_a_max_usd_ceiling_it_fits_under():
    """The half nobody asserted: the ceiling must be reachable, not only deniable.

    The executor reserved `args['usd_estimate']`, which no node has ever set, so every call under a
    max_usd ceiling denied as budget:unpriced and the ceiling could only ever refuse. That is the
    R117 shape - a control with a green test for its denial and no test for its pass. The adapter
    holds the rate card, so it prices the pending call.
    """
    ex, provider = executor(FakeProvider(cost=PRICED), max_usd=1.0)
    call(ex)
    assert provider.calls == 1
    assert ex.steps[0].decision == "allow"


def test_an_unpriced_call_under_a_ceiling_is_still_denied():
    ex, provider = executor(FakeProvider(cost=UNPRICED), max_usd=1.0)
    with pytest.raises(Denied, match="unpriced"):
        call(ex)
    assert provider.calls == 0


def test_a_degradation_is_stamped_on_the_row():
    ex, _ = executor(FakeProvider(degraded=["no_system_role"]))
    call(ex)
    assert ex.steps[0].degraded_capability == "no_system_role"


def test_the_proxy_carries_node_identity_and_does_not_filter():
    ex, _ = executor()
    proxy = ex.proxy("extract")
    with scope(run_id="run-1"):
        asyncio.run(proxy.call("model.complete:deep", **CALL_ARGS))
    assert ex.steps[0].node == "extract"

    denied = ex.proxy("summarize")
    with pytest.raises(Denied), scope(run_id="run-1"):
        asyncio.run(denied.call("model.complete:deep", **CALL_ARGS))  # summarize holds cheap only


def test_capabilities_are_declared_per_node():
    assert CAPABILITIES["extract"] == frozenset({"model.complete:deep"})
    assert "model.complete:cheap" not in CAPABILITIES["extract"]


def test_an_auth_failure_is_fatal_not_a_per_unit_failure():
    """A bad key fails every call identically; holding each section in turn learns one fact slowly."""
    ex, _ = executor(FakeProvider(fail=ProviderError("Invalid API Key", status=401)))
    with pytest.raises(CallFailed) as exc:
        call(ex)
    assert exc.value.fatal is True


def test_an_ordinary_provider_failure_is_not_fatal():
    ex, _ = executor(FakeProvider(fail=ProviderError("upstream hiccup", status=503)))
    with pytest.raises(CallFailed) as exc:
        call(ex)
    assert exc.value.fatal is False


def test_an_unschedulable_reservation_leaves_a_row_and_is_fatal():
    """A request bigger than the whole per-minute ceiling can never be scheduled.

    It must still leave a run_step: a failure visible only in stdout is a failure the hub cannot
    account for.
    """
    from src.providers.limits import LimitError

    ex, _ = executor(FakeProvider(fail=LimitError("single request needs ~8950 tokens")))
    with pytest.raises(CallFailed) as exc:
        call(ex)
    assert exc.value.fatal is True
    assert exc.value.unschedulable is True
    assert len(ex.steps) == 1
    assert "8950" in (ex.steps[0].error or "")


# --- cancellation (D13) ---------------------------------------------------

class SlowProvider(FakeProvider):
    """A provider that hangs until released, so a call can be cancelled while genuinely in flight."""

    def __init__(self) -> None:
        super().__init__()
        self.released = asyncio.Event()
        self.cancelled = 0

    async def complete(self, req: Request) -> Response:
        self.calls += 1
        try:
            await self.released.wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        return await super().complete(req)


def test_an_in_flight_call_settles_at_its_reservation_when_the_run_is_cancelled():
    """D13: a cancelled call returns nothing to settle from, so the reservation stands as the upper
    bound and the row says the usage is an estimate."""
    provider = SlowProvider()
    ex, _ = executor(provider)
    reserved = _estimate_for(CALL_ARGS)

    async def scenario():
        call_task = asyncio.create_task(ex.call("extract", "model.complete:deep", CALL_ARGS))
        while provider.calls == 0:
            await asyncio.sleep(0)
        ex.cancel.set()
        with pytest.raises(CallFailed, match="cancelled"):
            await call_task

    with scope(run_id="run-1", node="extract"):
        asyncio.run(scenario())

    assert provider.cancelled == 1, "the provider task is cancelled, not left running"
    assert ex.ledger.tokens == reserved, "the reservation is kept, never released"
    assert ex.steps[0].usage_estimated is True
    assert "cancelled" in (ex.steps[0].error or "")


def test_a_budget_trip_cancels_the_calls_already_in_flight():
    """A ceiling that waits for the call it tripped on is not a ceiling."""
    provider = SlowProvider()
    ex, _ = executor(provider, max_steps=1)

    async def scenario():
        in_flight = asyncio.create_task(ex.call("extract", "model.complete:deep", CALL_ARGS))
        while provider.calls == 0:
            await asyncio.sleep(0)
        with pytest.raises(Denied):
            await ex.call("extract", "model.complete:deep", CALL_ARGS)
        assert ex.cancel.is_set()
        with pytest.raises(CallFailed, match="cancelled on steps"):
            await in_flight

    with scope(run_id="run-1", node="extract"):
        asyncio.run(scenario())


def test_concurrent_workers_cannot_both_pass_a_check_only_one_fits_inside():
    """Budget atomicity: the whole check-and-reserve is under one lock, so N workers racing a ceiling
    that admits k of them leave exactly k allowed rows."""
    provider = FakeProvider()
    per_call = _estimate_for(CALL_ARGS)
    ex, _ = executor(provider, max_tokens=per_call * 3, max_steps=100)

    async def scenario():
        results = await asyncio.gather(
            *(ex.call("extract", "model.complete:deep", CALL_ARGS) for _ in range(10)),
            return_exceptions=True,
        )
        return [r for r in results if not isinstance(r, BaseException)]

    with scope(run_id="run-1", node="extract"):
        allowed = asyncio.run(scenario())

    assert len(allowed) == 3
    assert provider.calls == 3, "a denied call never reaches the provider"
    assert sum(1 for s in ex.steps if s.decision == "allow") == 3


# --- step 4: the per-worker repeat memo, at the executor (D112) --------------------------------


def test_a_repeated_call_is_served_from_the_memo_with_no_second_dispatch():
    ex, provider = executor()
    ex.loop_n = 5

    with scope(run_id="run-1", node="worker"):
        first = asyncio.run(ex.call("worker", "model.complete:cheap", CALL_ARGS, worker_idx=0))
        second = asyncio.run(ex.call("worker", "model.complete:cheap", CALL_ARGS, worker_idx=0))

    assert provider.calls == 1, "a memoised call must not reach the provider a second time"
    assert second is first
    assert [s.decision for s in ex.steps] == ["allow", "allow:memo"]


def test_the_memo_is_scoped_per_worker_idx():
    """Worker 1's identical call is not served from worker 0's memo (D112: scoped per (node,
    worker_idx))."""
    ex, provider = executor()
    ex.loop_n = 5

    with scope(run_id="run-1", node="worker"):
        asyncio.run(ex.call("worker", "model.complete:cheap", CALL_ARGS, worker_idx=0))
        asyncio.run(ex.call("worker", "model.complete:cheap", CALL_ARGS, worker_idx=1))

    assert provider.calls == 2
    assert [s.decision for s in ex.steps] == ["allow", "allow"]


def test_a_memo_hit_reaching_loop_n_is_denied_loop():
    ex, provider = executor()
    ex.loop_n = 2

    async def scenario():
        with scope(run_id="run-1", node="worker"):
            await ex.call("worker", "model.complete:cheap", CALL_ARGS, worker_idx=0)  # allow
            await ex.call("worker", "model.complete:cheap", CALL_ARGS, worker_idx=0)  # allow:memo, hit 1
            await ex.call("worker", "model.complete:cheap", CALL_ARGS, worker_idx=0)  # hit 2 >= loop_n

    with pytest.raises(Denied) as exc_info:
        asyncio.run(scenario())

    assert exc_info.value.decision.decision == "deny:loop"
    assert provider.calls == 1
    assert [s.decision for s in ex.steps] == ["allow", "allow:memo", "deny:loop"]


def test_an_ingest_or_session_executor_carries_no_loop_threshold():
    ex, provider = executor()  # the default: loop_n unset
    assert ex.loop_n is None
    with scope(run_id="run-1", node="worker"):
        asyncio.run(ex.call("worker", "model.complete:cheap", CALL_ARGS, worker_idx=0))
        asyncio.run(ex.call("worker", "model.complete:cheap", CALL_ARGS, worker_idx=0))
    # loop_n is None: step 4 does not apply, a repeated call is an ordinary allow, dispatched again.
    assert provider.calls == 2
    assert [s.decision for s in ex.steps] == ["allow", "allow"]


def _estimate_for(args: dict) -> int:
    from src.mediation.executor import _estimate

    return _estimate(
        Request(
            messages=[Message(role=r, content=c) for r, c in args["messages"]],
            max_output_tokens=args["max_output_tokens"],
            temperature=args["temperature"],
        )
    )


# --- the approval and the spawn (D116) ----------------------------------------------------------

def test_approve_and_spawn_each_have_exactly_one_holder():
    assert [n for n, caps in CAPABILITIES.items() if "approve" in caps] == ["approve"]
    assert [n for n, caps in CAPABILITIES.items() if "ingest.spawn" in caps] == ["spawn"]
    assert CAPABILITIES["approve"] == frozenset({"approve"})
    assert CAPABILITIES["spawn"] == frozenset({"ingest.spawn"})
    assert CAPABILITIES["propose"] == frozenset({"model.complete:deep"})


class _FakeLauncher:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], Path]] = []

    def __call__(self, argv: list[str], log_path: Path) -> int:
        self.calls.append((argv, log_path))
        return 4242


def _spawn_executor(tmp_path: Path, *, approved, max_usd=0.06, max_steps=40) -> tuple[Executor, _FakeLauncher]:
    launcher = _FakeLauncher()
    ex = Executor(
        run_id="resume-1", providers={},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=max_steps, max_wall_s=60.0, max_tokens=0, max_usd=0.05), process=SpendCeiling(100.0)),
        approved_targets=approved,
        spawn=SpawnConfig(max_steps=65, max_wall_s=1000.0, max_tokens=225000, max_usd=max_usd,
                          log_dir=tmp_path / "logs", launcher=launcher),
    )
    return ex, launcher


def test_approve_returns_needs_approval_with_a_row_instead_of_raising():
    ex = Executor(run_id="r", providers={}, ledger=BudgetLedger(TrajectoryBudget(1, 1.0, 1, None), process=SpendCeiling(100.0)))
    ex.issued_ids["arxiv"] = {"1706.03762"}
    decision = asyncio.run(ex.call("approve", "approve", {"targets": ["1706.03762"]}))
    assert decision.decision == "needs_approval"
    assert [(s.node, s.tool, s.decision) for s in ex.steps] == [("approve", "approve", "needs_approval")]


def test_approve_of_an_unissued_arxiv_id_is_denied_identity():
    """D195 (i): `approve` carries state, so a target no lookup issued denies the whole call."""
    ex = Executor(run_id="r", providers={}, ledger=BudgetLedger(TrajectoryBudget(1, 1.0, 1, None), process=SpendCeiling(100.0)))
    ex.issued_ids["arxiv"] = {"1706.03762"}
    with pytest.raises(Denied) as exc_info:
        asyncio.run(ex.call("approve", "approve", {"targets": ["1706.03762", "2403.00001"]}))
    assert exc_info.value.decision.decision == "deny:identity"
    assert "approve" in ex.nodes_with_state


@pytest.mark.parametrize("args", [
    {"query": "attention", "page": 2},  # a page with no pinned engine
    {"query": "attention", "engine": "arxiv", "sort": "cited_by_count:desc"},  # sort off OpenAlex
    {"query": "attention", "engine": "openalex", "sort": "publication_date:desc"},  # not the constant
    {"query": "attention", "engine": "openalex", "page": 1},  # page 1 is the unpinned call
    {"query": "attention", "engine": "bing"},
])
def test_lookup_paging_args_are_refused_before_any_client_call(args):
    client = FakeLookup(result=ANSWER)
    ex = _lookup_executor(client)
    with pytest.raises(Denied) as exc_info:
        asyncio.run(ex.call("approve.lookup", "paper.lookup", args))
    assert exc_info.value.decision.decision.startswith("deny:schema")
    assert client.calls == []


def test_a_page_request_reaches_the_client_pinned_and_rows_its_parameters():
    client = FakeLookup(result=ANSWER)
    ex = _lookup_executor(client)
    args = {"query": "attention", "engine": "openalex", "page": 2, "sort": "cited_by_count:desc"}
    asyncio.run(ex.call("approve.lookup", "paper.lookup", args))
    assert client.calls == [("lookup", "attention", ("engine", "openalex"), ("page", 2), ("sort", "cited_by_count:desc"))]
    assert ex.steps[-1].args_json == '{"engine":"openalex","page":2,"query":"attention","sort":"cited_by_count:desc"}'


def test_an_approved_spawn_launches_the_child_with_the_ceilings_and_both_ids(tmp_path):
    ex, launcher = _spawn_executor(tmp_path, approved=frozenset({"1706.03762"}))
    child = asyncio.run(ex.call("spawn", "ingest.spawn", {"target": "1706.03762"}))

    (argv, log_path), = launcher.calls
    assert argv == [
        "ingest", "1706.03762", "--max-steps", "65", "--max-wall-s", "1000.0", "--max-tokens", "225000",
        "--max-usd", "0.06", "--parent-run", "resume-1", "--run-id", child["run_id"],
    ]
    assert log_path == tmp_path / "logs" / f"{child['run_id']}.log"
    assert child["pid"] == 4242 and len(child["run_id"]) == 32
    row = ex.steps[-1]
    assert (row.node, row.tool, row.decision, row.decide_version) == ("spawn", "ingest.spawn", "approved", "p3.3")
    assert ex.ledger.steps == 1  # one lease, one step


def test_an_unset_usd_ceiling_passes_no_max_usd_flag(tmp_path):
    ex, launcher = _spawn_executor(tmp_path, approved=frozenset({"1706.03762"}), max_usd=None)
    asyncio.run(ex.call("spawn", "ingest.spawn", {"target": "1706.03762"}))
    assert "--max-usd" not in launcher.calls[0][0]


def test_a_rejected_spawn_writes_its_row_and_launches_nothing(tmp_path):
    ex, launcher = _spawn_executor(tmp_path, approved=frozenset({"1706.03762"}))
    with pytest.raises(Denied) as exc_info:
        asyncio.run(ex.call("spawn", "ingest.spawn", {"target": "2403.00001"}))
    assert exc_info.value.decision.decision == "rejected"
    assert launcher.calls == []
    assert ex.steps[-1].decision == "rejected"


def test_a_spawn_over_the_step_ceiling_is_a_budget_denial(tmp_path):
    ex, launcher = _spawn_executor(tmp_path, approved=frozenset({"1706.03762"}), max_steps=0)
    with pytest.raises(Denied) as exc_info:
        asyncio.run(ex.call("spawn", "ingest.spawn", {"target": "1706.03762"}))
    assert exc_info.value.decision.decision == "deny:budget:steps"
    assert launcher.calls == []


def test_a_spawn_with_no_spawner_bound_fails_with_a_row():
    ex = Executor(run_id="r", providers={}, ledger=BudgetLedger(TrajectoryBudget(1, 1.0, 1, None), process=SpendCeiling(100.0)),
                  approved_targets=frozenset({"1706.03762"}))
    with pytest.raises(CallFailed):
        asyncio.run(ex.call("spawn", "ingest.spawn", {"target": "1706.03762"}))
    assert ex.steps[-1].error == "no spawner bound to this run"


def test_approve_and_spawn_have_argument_schemas():
    assert {"approve", "ingest.spawn"} <= DEFAULT_SCHEMAS.keys()


# --- D194, D207, gap ruling P1: paper.lookup and paper.enrich ----------------------------------------------

def _cand(arxiv_id: str) -> Candidate:
    return Candidate(arxiv_id=arxiv_id, title="t", authors=["a"], published="2024-01-01", abstract="")


class FakeLookup:
    def __init__(self, *, result: LookupResult | None = None, fail: LookupFailed | None = None,
                 enriched: EnrichResult | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self._result, self._fail, self._enriched = result, fail, enriched

    async def lookup(self, query: str, **paging) -> LookupResult:
        self.calls.append(("lookup", query, *sorted(paging.items())))
        if self._fail is not None:
            raise self._fail
        assert self._result is not None
        return self._result

    async def by_id(self, arxiv_id: str) -> Candidate | None:
        raise AssertionError("by_id is not a tool")

    async def enrich(self, arxiv_id: str, title: str) -> EnrichResult:
        self.calls.append(("enrich", arxiv_id, title))
        if self._fail is not None:
            raise self._fail
        assert self._enriched is not None
        return self._enriched


def _lookup_executor(client: FakeLookup | None, **budget) -> Executor:
    ex, _ = executor(**budget)
    ex.lookup = client
    return ex


ANSWER = LookupResult([_cand("1706.03762"), _cand("2102.05095")], "openalex", False, 3,
                      [Attempt(OPENALEX_HOST, 812.5)])


def test_a_lookup_row_carries_query_refs_host_and_a_real_zero():
    ex = _lookup_executor(FakeLookup(result=ANSWER))
    out = asyncio.run(ex.call("discover", "paper.lookup", {"query": "attention"}))
    [row] = ex.steps
    assert (row.node, row.tool, row.decision, row.decide_version) == ("discover", "paper.lookup", "allow", "p3.3")
    assert row.args_json == '{"query":"attention"}'
    assert row.result_refs == '["1706.03762", "2102.05095"]'
    assert (row.upstream, row.latency_ms, row.error) == (OPENALEX_HOST, 812.5, None)
    assert (row.usd_actual, row.usd_notional) == (0.0, 0.0)
    assert ex.ledger.steps == 1 and ex.ledger.tokens == 0
    assert ex.issued_ids["arxiv"] == {"1706.03762", "2102.05095"}
    assert (out["engine"], out["failover"], out["dropped"]) == ("openalex", False, 3)
    assert [c["arxiv_id"] for c in out["candidates"]] == ["1706.03762", "2102.05095"]


def test_a_failover_writes_both_attempts_under_one_lease():
    answered = LookupResult([_cand("1409.3215")], "arxiv", True, 0, [
        Attempt(OPENALEX_HOST, 30.0, "quota: HTTP 429 from api.openalex.org"),
        Attempt(ARXIV_HOST, 900.0, None, failover=True, failover_reason="quota"),
    ])
    ex = _lookup_executor(FakeLookup(result=answered))
    asyncio.run(ex.call("discover", "paper.lookup", {"query": "seq2seq"}))
    failed, ok = ex.steps
    assert (failed.upstream, failed.error, failed.args_json, failed.result_refs) == (
        OPENALEX_HOST, "quota: HTTP 429 from api.openalex.org", '{"query":"seq2seq"}', None,
    )
    assert (ok.upstream, ok.error, ok.args_json, ok.result_refs) == (
        ARXIV_HOST, None, '{"failover":true,"failover_reason":"quota","query":"seq2seq"}', '["1409.3215"]',
    )
    assert ex.ledger.steps == 1


def test_a_skipped_exhausted_openalex_writes_only_the_answering_row():
    skipped = LookupResult([_cand("1409.3215")], "arxiv", True, 0,
                           [Attempt(ARXIV_HOST, 700.0, None, failover=True, failover_reason="quota")])
    ex = _lookup_executor(FakeLookup(result=skipped))
    asyncio.run(ex.call("discover", "paper.lookup", {"query": "seq2seq"}))
    [row] = ex.steps
    assert (row.upstream, row.args_json) == (ARXIV_HOST, '{"failover":true,"failover_reason":"quota","query":"seq2seq"}')


def test_a_failed_lookup_rows_every_attempt_and_raises_call_failed():
    fail = LookupFailed("transport", "HTTP 502 from export.arxiv.org", host=ARXIV_HOST, status=502)
    fail.attempts = [Attempt(OPENALEX_HOST, 5.0, "transport: HTTP 503"), Attempt(ARXIV_HOST, 6.0, str(fail), True)]
    ex = _lookup_executor(FakeLookup(fail=fail))
    with pytest.raises(CallFailed, match="^transport"):
        asyncio.run(ex.call("approve.lookup", "paper.lookup", {"query": "attention"}))
    assert [(s.node, s.upstream, s.error.split(":")[0]) for s in ex.steps] == [
        ("approve.lookup", OPENALEX_HOST, "transport"), ("approve.lookup", ARXIV_HOST, "transport"),
    ]
    assert "arxiv" not in ex.issued_ids


def test_a_budget_deny_comes_before_any_client_call():
    client = FakeLookup(result=ANSWER)
    ex = _lookup_executor(client, max_steps=0)
    with pytest.raises(Denied):
        asyncio.run(ex.call("discover", "paper.lookup", {"query": "attention"}))
    assert client.calls == []
    assert [s.decision for s in ex.steps] == ["deny:budget:steps"]


def test_no_bound_client_raises_and_a_dry_run_binds_none():
    ex = _lookup_executor(None)
    with pytest.raises(CallFailed, match="a dry run does not reach the network"):
        asyncio.run(ex.call("discover", "paper.lookup", {"query": "attention"}))
    wiring = _lookup_build(dry_run=True)
    assert wiring.executor.lookup is None


def test_an_enrichment_row_records_its_path_and_never_the_title():
    enriched = EnrichResult(Enrichment(arxiv_id="2505.14652", path="title", cited_by_count=9, institutions=["U"],
                                       fwci=None, is_retracted=False), "title")
    client = FakeLookup(enriched=enriched)
    ex = _lookup_executor(client)
    out = asyncio.run(ex.call("approve.lookup", "paper.enrich", {"arxiv_id": "2505.14652", "title": "General Reasoner"}))
    [row] = ex.steps
    assert row.args_json == '{"arxiv_id":"2505.14652","path":"title"}'
    assert (row.upstream, row.error, row.usd_notional) == (OPENALEX_HOST, None, 0.0)
    assert out["cited_by_count"] == 9
    assert client.calls == [("enrich", "2505.14652", "General Reasoner")]


def test_an_unmatched_enrichment_is_its_own_error():
    ex = _lookup_executor(FakeLookup(enriched=EnrichResult(None, "title")))
    with pytest.raises(CallFailed, match="^unmatched$"):
        asyncio.run(ex.call("approve.lookup", "paper.enrich", {"arxiv_id": "2505.14652", "title": "x y z"}))
    assert (ex.steps[0].error, ex.steps[0].args_json) == ("unmatched", '{"arxiv_id":"2505.14652","path":"title"}')


def _lookup_build(*, dry_run: bool, run_id: str = "r1", **lookup):
    return build_wiring(
        run_id=run_id, provider="groq", tier_cheap_model="m1", tier_deep_model="m2",
        tier_cheap_authority_role="system", tier_deep_authority_role="system",
        base_url="https://api.groq.com/openai/v1", api_key="k", user_agent="christina/0.1",
        rate_card_path="pricing/2026-09-15.json",
        budget=TrajectoryBudget(max_steps=5, max_wall_s=10.0, max_tokens=1_000, max_usd=None), dry_run=dry_run,
        rpd_cheap=2_000, rpd_deep=2_000, process_max_usd=0.25,
        **({"paper_lookup": "on", "lookup_engine": "openalex", "lookup_rpd_openalex": 100, "lookup_rpd_arxiv": 200,
            "lookup_results_per_query": 10} | lookup),
    )


def test_two_builds_share_one_limiter_scope_per_host():
    """D174's cache: the consult run (`discover`) and the approve resume (`approve.lookup`) of one
    process draw on the same two `("lookup", host)` windows."""
    consult, resume = _lookup_build(dry_run=False), _lookup_build(dry_run=False, run_id="r2")
    assert consult.executor.lookup is not None and resume.executor.lookup is not None
    a, b = consult.executor.lookup.limiters, resume.executor.lookup.limiters  # type: ignore[attr-defined]
    assert set(a) == {OPENALEX_HOST, ARXIV_HOST}
    assert all(a[h] is b[h] for h in a) and a[OPENALEX_HOST] is not a[ARXIV_HOST]
    assert (a[OPENALEX_HOST].rpd, a[ARXIV_HOST].rpd) == (100, 200)


def test_lookup_on_without_its_rpd_refuses_to_build():
    with pytest.raises(ValueError, match="D208"):
        _lookup_build(dry_run=False, lookup_rpd_arxiv=None)


def test_lookup_off_binds_no_client():
    assert _lookup_build(dry_run=False, paper_lookup="off").executor.lookup is None
