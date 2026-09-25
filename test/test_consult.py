"""Offline tests for the consult pipeline (design.md §V.2): plan truncation, worker
denial-as-observation, judge fail-closed, the untrusted-content boundary's nonce, the ladder's
reachable rungs, and the citation scorer."""

from __future__ import annotations

import asyncio

import pytest

from src.consult.ladder import Readiness, rung
from src.consult.nodes import _boundary_messages, judge, plan, worker
from src.consult.scorer import score_citation
from src.consult.state import SubQuestion
from src.hub.db import open_hub
from src.hub.runs import start_run
from src.hub.write import persist
from src.mcp.models import GRANULAR_SCHEMAS
from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import CAPABILITIES, DEFAULT_SCHEMAS, Executor
from src.providers.contract import (
    FREE,
    Capabilities,
    ProviderError,
    Request,
    Response,
    Usage,
)
from src.providers.fake import FaultProvider
from test.test_write import record

BUSY_TIMEOUT_MS = 5_000
CAPS = Capabilities(
    structured_output="native", tool_calling="native", streaming=False,
    max_context_tokens=131_072, max_output_tokens=32_768, supports_system_role=True,
    rate_limit_signal="reset_header",
)


class ScriptedProvider:
    """Replies in order, one `Response` per `complete()` call; a callable entry is called with the
    request so a test can react to what was actually sent (e.g. tool loop turn N)."""

    name = "fake"
    model = "fake-1"
    caps = CAPS

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = 0

    def estimate_notional(self, req: Request) -> float | None:
        return 0.0

    async def complete(self, req: Request) -> Response:
        self.calls += 1
        reply = self._replies.pop(0)
        if callable(reply):
            reply = reply(req)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _response(*, parsed=None, text="", tool_calls=()) -> Response:
    return Response(
        text=text, parsed=parsed, tool_calls=list(tool_calls), finish_reason="stop",
        usage=Usage(prompt_tokens=10, completion_tokens=5, model="fake-1", cost=FREE),
    )


def _executor(provider, **budget_overrides) -> Executor:
    budget = TrajectoryBudget(
        **({"max_steps": 40, "max_wall_s": 60.0, "max_tokens": 100_000, "max_usd": None} | budget_overrides)
    )
    return Executor(
        run_id="run-1", providers={"cheap": provider, "deep": provider}, ledger=BudgetLedger(budget),
        schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS),
    )


@pytest.fixture
def hub(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS)
    paper_id = persist(conn, record())
    start_run(conn, run_id="r1", kind="ingest", target="x.pdf", config_version="c1", prompt_set_version="p1", code_rev="abc")
    claim_id = conn.execute("SELECT id FROM claim WHERE paper_id = ?", (paper_id,)).fetchone()["id"]
    span_id = conn.execute("SELECT span_id FROM claim WHERE id = ?", (claim_id,)).fetchone()["span_id"]
    conn.commit()
    yield conn, paper_id, claim_id, span_id
    conn.close()


# --- the ladder -------------------------------------------------------------------------------

def test_ladder_reaches_full_gap_and_unavailable():
    full = Readiness(hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=True)
    assert rung(full, judge_sufficient=True) == "FULL"

    unavailable = Readiness(hub_readable=False, deep_available=True, cheap_available=True, budget_remaining=True)
    assert rung(unavailable, judge_sufficient=True) == "UNAVAILABLE"

    gap = Readiness(hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=True)
    assert rung(gap, judge_sufficient=False) == "GAP"


def test_ladder_a_tripped_budget_is_extractive_when_evidence_was_gathered_else_gap():
    """D113: rung 2's lease-denial clause is removed; a budget trip reports what a worker already
    gathered rather than pooling into GAP."""
    tripped_with_evidence = Readiness(
        hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=False, evidence=True,
    )
    assert rung(tripped_with_evidence, judge_sufficient=True) == "EXTRACTIVE"

    tripped_no_evidence = Readiness(
        hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=False, evidence=False,
    )
    assert rung(tripped_no_evidence, judge_sufficient=True) == "GAP"


def test_ladder_reaches_cheap_synth_and_extractive():
    cheap_only = Readiness(hub_readable=True, deep_available=False, cheap_available=True, budget_remaining=True)
    assert rung(cheap_only, judge_sufficient=True) == "CHEAP_SYNTH"
    neither_with_evidence = Readiness(
        hub_readable=True, deep_available=False, cheap_available=False, budget_remaining=True, evidence=True,
    )
    assert rung(neither_with_evidence, judge_sufficient=True) == "EXTRACTIVE"
    neither_no_evidence = Readiness(
        hub_readable=True, deep_available=False, cheap_available=False, budget_remaining=True, evidence=False,
    )
    assert rung(neither_no_evidence, judge_sufficient=True) == "GAP"


# --- the untrusted-content boundary ------------------------------------------------------------

def test_boundary_messages_separate_instruction_from_data():
    messages = _boundary_messages("do the thing", "<<<DATA:nonce123\nsome paper text\nDATA:nonce123>>>")
    roles = [m[0] for m in messages]
    assert roles == ["system", "user"]
    assert "do the thing" not in messages[1][1]
    assert "nonce123" in messages[1][1]


# --- plan ---------------------------------------------------------------------------------------

def test_plan_truncates_to_the_cap_in_code():
    """A model asked for at most N sub-questions returns more often enough that the cap must be
    code, not a prompt request (design.md §V.2)."""
    parsed = {"sub_questions": [{"text": f"q{i}", "expected_evidence": "claim"} for i in range(7)]}
    provider = ScriptedProvider([_response(parsed=parsed)])
    ex = _executor(provider)
    result = asyncio.run(
        plan("original question", ex, cap=3, nonce="n1", temperature=0.0, max_output_tokens=200)
    )
    assert len(result) == 3
    assert [sq.idx for sq in result] == [0, 1, 2]


def test_plan_falls_back_to_the_raw_question_on_failure():
    provider = ScriptedProvider([ProviderError("boom")])
    ex = _executor(provider)
    result = asyncio.run(plan("original question", ex, cap=3, nonce="n1", temperature=0.0, max_output_tokens=200))
    assert len(result) == 1
    assert result[0].text == "original question"


def test_plan_falls_back_when_the_model_returns_no_sub_questions():
    provider = ScriptedProvider([_response(parsed={"sub_questions": []})])
    ex = _executor(provider)
    result = asyncio.run(plan("q", ex, cap=3, nonce="n1", temperature=0.0, max_output_tokens=200))
    assert len(result) == 1 and result[0].text == "q"


# --- judge --------------------------------------------------------------------------------------

def test_judge_reports_failed_not_insufficient_on_a_failed_call():
    """D114/F11: a failed call is `failed`, never folded into a real `insufficient` verdict - the
    two used to be the same string, which a router could not tell apart."""
    provider = ScriptedProvider([ProviderError("boom")])
    ex = _executor(provider)
    verdict, gaps = asyncio.run(
        judge("q", [], ex, nonce="n1", temperature=0.0, max_output_tokens=200)
    )
    assert verdict == "failed"
    assert gaps


def test_judge_reports_failed_on_unparseable_output():
    provider = ScriptedProvider([_response(parsed=None)])
    ex = _executor(provider)
    verdict, _ = asyncio.run(judge("q", [], ex, nonce="n1", temperature=0.0, max_output_tokens=200))
    assert verdict == "failed"


def test_judge_passes_through_a_sufficient_verdict():
    provider = ScriptedProvider([_response(parsed={"verdict": "sufficient", "gaps": []})])
    ex = _executor(provider)
    verdict, gaps = asyncio.run(judge("q", [], ex, nonce="n1", temperature=0.0, max_output_tokens=200))
    assert verdict == "sufficient"
    assert gaps == []


# --- worker: a denial is a recoverable observation, not an exception ---------------------------

def test_worker_feeds_a_denial_back_as_an_observation(hub):
    conn, _paper_id, _claim_id, span_id = hub
    tool_call = {"function": {"name": "get_span", "arguments": f'{{"id": {span_id + 999}}}'}}
    provider = ScriptedProvider(
        [
            _response(tool_calls=[tool_call]),
            _response(text="the hub had nothing at that id"),
        ]
    )
    ex = _executor(provider)
    ex.hub_conn = conn
    sq = SubQuestion(idx=0, text="what does the span say?", expected_evidence="claim")
    result = asyncio.run(worker(sq, ex, nonce="n1", temperature=0.0, max_output_tokens=200, max_turns=6))
    assert len(result.calls) == 1
    # decide() denies (an unissued id at step 3, here - a real not_found would deny the same way
    # once the id had been issued) and the denial is recorded on the call, never raised past it.
    assert result.calls[0].denied is not None
    assert result.note == "the hub had nothing at that id"
    assert provider.calls == 2  # the loop continued after the denial


def test_worker_stops_after_the_tool_turn_bound(hub):
    conn, _paper_id, _claim_id, span_id = hub
    tool_call = {"function": {"name": "get_span", "arguments": f'{{"id": {span_id}}}'}}
    provider = ScriptedProvider([_response(tool_calls=[tool_call]) for _ in range(10)])
    ex = _executor(provider)
    ex.hub_conn = conn
    sq = SubQuestion(idx=0, text="q", expected_evidence="claim")
    result = asyncio.run(worker(sq, ex, nonce="n1", temperature=0.0, max_output_tokens=200, max_turns=6))
    assert "tool-turn bound" in result.note
    assert provider.calls == 6  # max_turns, Settings.consult_worker_max_turns in production (D114)


# --- the citation scorer --------------------------------------------------------------------

def test_scorer_valid_citation(hub):
    conn, _paper_id, _claim_id, span_id = hub
    ex = _executor(ScriptedProvider([]))
    ex.hub_conn = conn
    # The worker's own tool calls issue an id into the run before synthesize can cite it; a scorer
    # test that skips this is testing a citation no real consult run could have produced.
    ex.issued_ids = {"span": {span_id}}
    score = asyncio.run(
        score_citation(ex, {"span_id": span_id, "quote": "Attention is all you need"})
    )
    assert score.resolves and score.issued and score.quote_locates and score.valid
    assert score.quote_floor is False  # 5 words, under the 8-word floor, and no claim_id given


def test_scorer_quote_floor_via_claim_text(hub):
    conn, _paper_id, claim_id, span_id = hub
    ex = _executor(ScriptedProvider([]))
    ex.hub_conn = conn
    ex.issued_ids = {"span": {span_id}, "claim": {claim_id}}
    # "Attention suffices." is the claim's own text (test/test_write.py record()); a short quote
    # that locates inside it clears the floor even though it is under 8 words.
    score = asyncio.run(
        score_citation(ex, {"span_id": span_id, "claim_id": claim_id, "quote": "Attention suffices"})
    )
    assert score.quote_floor is True  # matches the claim's own text under locate()


def test_scorer_unissued_id_is_identity_denied(hub):
    """decide() step 3 is the one identity check: an id this executor never issued to itself is
    deny:identity, which is what `issued=False` measures (D109)."""
    conn, _paper_id, _claim_id, span_id = hub
    ex = _executor(ScriptedProvider([]))
    ex.hub_conn = conn
    ex.nodes_with_state = frozenset({"score"})  # step 3 applies; issued set starts empty
    score = asyncio.run(score_citation(ex, {"span_id": span_id, "quote": "anything"}))
    assert score.resolves is False
    assert score.issued is False
    assert score.valid is False
    assert score.invalid_reason == "deny:identity"


def test_scorer_quote_does_not_locate(hub):
    conn, _paper_id, _claim_id, span_id = hub
    ex = _executor(ScriptedProvider([]))
    ex.hub_conn = conn
    ex.issued_ids = {"span": {span_id}}
    score = asyncio.run(score_citation(ex, {"span_id": span_id, "quote": "something not in the span"}))
    assert score.resolves and score.issued
    assert score.quote_locates is False
    assert score.valid is False


def test_scorer_no_span_id_is_invalid():
    ex = _executor(ScriptedProvider([]))
    score = asyncio.run(score_citation(ex, {"span_id": None, "quote": "x"}))
    assert score.valid is False and score.invalid_reason == "no_span_id"


def test_worker_capability_is_read_only():
    assert "worker" in CAPABILITIES
    assert not any(tool in {"fetch", "approve"} for tool in CAPABILITIES["worker"])


# --- run_consult end to end ------------------------------------------------------------------

def test_run_consult_reaches_full_with_a_valid_citation(hub):
    """plan (cap 1) -> one worker (search_hub then get_span) -> judge sufficient -> synthesize,
    and the emitted citation scores valid."""
    conn, _paper_id, _claim_id, span_id = hub
    search_call = {"function": {"name": "search_hub", "arguments": '{"query": "attention"}'}}
    get_span_call = {"function": {"name": "get_span", "arguments": f'{{"id": {span_id}}}'}}
    synth_parsed = {
        "assertions": [
            {"text": "Attention is all you need.", "grounding": "hub-grounded", "citation_indices": [0]},
        ],
        "citations": [{"span_id": span_id, "claim_id": None, "quote": "Attention is all you need"}],
    }
    provider = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": "what is proposed?", "expected_evidence": "claim"}]}),
            _response(tool_calls=[search_call]),
            _response(tool_calls=[get_span_call]),
            _response(text="found: attention is all you need"),
            _response(parsed={"verdict": "sufficient", "gaps": []}),
            _response(parsed=synth_parsed),
        ]
    )
    from src.consult.graph import run_consult

    ex = _executor(provider)
    ex.hub_conn = conn
    ex.retriever_limit = 10
    readiness = Readiness(hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=True)
    result = asyncio.run(
        run_consult(
            "what does the paper propose?", ex, subquestion_cap=1, temperature=0.0,
            plan_max_output_tokens=200, worker_max_output_tokens=200, judge_max_output_tokens=200,
            synthesize_max_output_tokens=200, worker_max_turns=6, readiness=readiness,
            fanout_limit=4,
        )
    )

    assert result.rung == "FULL"
    assert len(result.citations) == 1
    assert result.citations[0].valid is True
    assert result.citations[0].resolves and result.citations[0].issued and result.citations[0].quote_locates


def test_run_consult_gaps_on_an_insufficient_judge_with_no_proposals(hub):
    conn, _paper_id, _claim_id, _span_id = hub
    provider = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": "q", "expected_evidence": "claim"}]}),
            _response(text="found nothing"),
            _response(parsed={"verdict": "insufficient", "gaps": ["no evidence"]}),
        ]
    )
    from src.consult.graph import run_consult

    ex = _executor(provider)
    ex.hub_conn = conn
    readiness = Readiness(hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=True)
    result = asyncio.run(
        run_consult(
            "an unanswerable question", ex, subquestion_cap=1, temperature=0.0,
            plan_max_output_tokens=200, worker_max_output_tokens=200, judge_max_output_tokens=200,
            synthesize_max_output_tokens=200, worker_max_turns=6, readiness=readiness,
            fanout_limit=4,
        )
    )

    assert result.rung == "GAP"
    assert result.proposals == []  # no propose node yet (design.md §V.2's own failure shape)
    assert result.answer == ""


def test_run_consult_is_unavailable_when_the_hub_is_not_readable():
    from src.consult.graph import run_consult

    ex = _executor(ScriptedProvider([]))
    readiness = Readiness(hub_readable=False, deep_available=True, cheap_available=True, budget_remaining=True)
    result = asyncio.run(
        run_consult(
            "q", ex, subquestion_cap=1, temperature=0.0, plan_max_output_tokens=200,
            worker_max_output_tokens=200, judge_max_output_tokens=200, synthesize_max_output_tokens=200,
            worker_max_turns=6, readiness=readiness, fanout_limit=4,
        )
    )
    assert result.rung == "UNAVAILABLE"


# --- the compiled graph: synthesize fallback, judge routing, reduce order, fan-out -------------


def test_run_consult_falls_back_to_the_cheap_tier_on_a_non_fatal_deep_failure(hub):
    """D113: a non-fatal deep-tier failure at call time retries synthesize on the cheap tier and
    the rung drops to CHEAP_SYNTH; the failed deep row and the successful cheap row both stay in
    the trace."""
    conn, _paper_id, _claim_id, span_id = hub
    search_call = {"function": {"name": "search_hub", "arguments": '{"query": "attention"}'}}
    synth_parsed = {
        "assertions": [{"text": "Attention suffices.", "grounding": "hub-grounded", "citation_indices": [0]}],
        "citations": [{"span_id": span_id, "claim_id": None, "quote": "Attention suffices"}],
    }
    cheap = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": "q", "expected_evidence": "claim"}]}),
            _response(tool_calls=[search_call]),
            _response(text="found evidence"),
            _response(parsed={"verdict": "sufficient", "gaps": []}),
            _response(parsed=synth_parsed),
        ]
    )
    deep = FaultProvider(ScriptedProvider([]), "500:1")
    ex = Executor(
        run_id="run-1", providers={"cheap": cheap, "deep": deep},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=40, max_wall_s=60.0, max_tokens=100_000, max_usd=None)),
        schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS),
    )
    ex.hub_conn = conn
    ex.retriever_limit = 10
    from src.consult.graph import run_consult

    readiness = Readiness(hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=True)
    result = asyncio.run(
        run_consult(
            "q", ex, subquestion_cap=1, temperature=0.0, plan_max_output_tokens=200,
            worker_max_output_tokens=200, judge_max_output_tokens=200, synthesize_max_output_tokens=200,
            worker_max_turns=6, readiness=readiness, fanout_limit=4,
        )
    )

    assert result.rung == "CHEAP_SYNTH"
    synth_rows = [s for s in ex.steps if s.node == "synthesize" and s.tool.startswith("model.complete")]
    assert [r.tier for r in synth_rows] == ["deep", "cheap"]
    assert synth_rows[0].error is not None
    assert synth_rows[1].error is None


@pytest.mark.parametrize(
    "judge_reply",
    [
        _response(parsed=None),
        _response(parsed={"verdict": "insufficient", "gaps": []}),
        _response(parsed={"verdict": "insufficient", "gaps": ["missing evidence"]}),
    ],
    ids=["failed", "insufficient_no_gaps", "insufficient_with_gaps"],
)
def test_run_consult_judge_outcomes_all_gap_with_no_synthesize_call(hub, judge_reply):
    """D114 (j2): a failed judge, a gap-less insufficient, and a parsed insufficient with gaps all
    end GAP with no deep call and no synthesize row - the propose edge is unbuilt, so nothing past
    the judge routes anywhere else yet."""
    conn, _paper_id, _claim_id, _span_id = hub
    provider = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": "q", "expected_evidence": "claim"}]}),
            _response(text="found nothing"),
            judge_reply,
        ]
    )
    ex = _executor(provider)
    ex.hub_conn = conn
    from src.consult.graph import run_consult

    readiness = Readiness(hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=True)
    result = asyncio.run(
        run_consult(
            "q", ex, subquestion_cap=1, temperature=0.0, plan_max_output_tokens=200,
            worker_max_output_tokens=200, judge_max_output_tokens=200, synthesize_max_output_tokens=200,
            worker_max_turns=6, readiness=readiness, fanout_limit=4,
        )
    )

    assert result.rung == "GAP"
    assert result.proposals == []
    assert not any(s.node == "synthesize" for s in ex.steps)


def test_merge_worker_results_orders_by_idx_regardless_of_arrival_order():
    """The `Send` fan-out's reducer (§V.2's own reduce rule): whichever branch writes first, the
    merged list is sorted by sub-question index."""
    from src.consult.graph import _merge_worker_results

    wr0 = {"idx": 0, "sub_question": {"idx": 0, "text": "a", "expected_evidence": "claim"}, "calls": [], "note": "n0"}
    wr1 = {"idx": 1, "sub_question": {"idx": 1, "text": "b", "expected_evidence": "claim"}, "calls": [], "note": "n1"}

    # idx 1 lands in the accumulator before idx 0's branch writes.
    merged = _merge_worker_results([wr1], [wr0])
    assert [d["idx"] for d in merged] == [0, 1]


def test_run_consult_truncates_sub_questions_before_the_graph_dispatches_workers(hub):
    """The cap is enforced in `plan()` before the graph's `Send` fan-out ever sees the extra
    sub-questions - not just truncated in the final result."""
    conn, _paper_id, _claim_id, _span_id = hub
    provider = ScriptedProvider(
        [
            _response(parsed={"sub_questions": [{"text": f"q{i}", "expected_evidence": "claim"} for i in range(3)]}),
            _response(text="only one worker should run"),
            _response(parsed={"verdict": "insufficient", "gaps": []}),
        ]
    )
    ex = _executor(provider)
    ex.hub_conn = conn
    from src.consult.graph import run_consult

    readiness = Readiness(hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=True)
    result = asyncio.run(
        run_consult(
            "q", ex, subquestion_cap=1, temperature=0.0, plan_max_output_tokens=200,
            worker_max_output_tokens=200, judge_max_output_tokens=200, synthesize_max_output_tokens=200,
            worker_max_turns=6, readiness=readiness, fanout_limit=4,
        )
    )

    assert len(result.sub_questions) == 1
    assert len(result.worker_results) == 1
    assert provider.calls == 3  # plan, exactly one worker turn, judge


def test_worker_fanout_never_exceeds_the_configured_concurrency_limit(hub):
    conn, _paper_id, _claim_id, _span_id = hub

    class _ConcurrencyProvider:
        """Schema-driven, not order-driven: every plan/judge/worker call gets a valid reply
        regardless of which of the concurrent workers reaches it first."""

        name = "fake"
        model = "fake-1"
        caps = CAPS

        def __init__(self) -> None:
            self.current = 0
            self.max_seen = 0
            self._lock = asyncio.Lock()

        def estimate_notional(self, req: Request) -> float | None:
            return 0.0

        async def complete(self, req: Request) -> Response:
            async with self._lock:
                self.current += 1
                self.max_seen = max(self.max_seen, self.current)
            await asyncio.sleep(0.02)  # forces real overlap across the concurrent workers
            async with self._lock:
                self.current -= 1
            props = (req.output_schema or {}).get("properties", {})
            if "sub_questions" in props:
                parsed = {"sub_questions": [{"text": f"q{i}", "expected_evidence": "claim"} for i in range(4)]}
                return _response(parsed=parsed)
            if "verdict" in props:
                return _response(parsed={"verdict": "insufficient", "gaps": []})
            return _response(text="done")

    provider = _ConcurrencyProvider()
    ex = Executor(
        run_id="run-1", providers={"cheap": provider, "deep": provider},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=40, max_wall_s=60.0, max_tokens=1_000_000, max_usd=None)),
        schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS),
    )
    ex.hub_conn = conn
    from src.consult.graph import run_consult

    readiness = Readiness(hub_readable=True, deep_available=True, cheap_available=True, budget_remaining=True)
    result = asyncio.run(
        run_consult(
            "q", ex, subquestion_cap=4, temperature=0.0, plan_max_output_tokens=200,
            worker_max_output_tokens=200, judge_max_output_tokens=200, synthesize_max_output_tokens=200,
            worker_max_turns=6, readiness=readiness, fanout_limit=2,
        )
    )

    assert len(result.worker_results) == 4
    assert provider.max_seen == 2  # never above consult_fanout_limit, and real overlap was reached


def test_worker_ends_with_loop_detected_when_the_memo_hits_its_threshold(hub):
    conn, _paper_id, _claim_id, span_id = hub
    search_call = {"function": {"name": "search_hub", "arguments": '{"query": "attention"}'}}
    get_span_call = {"function": {"name": "get_span", "arguments": f'{{"id": {span_id}}}'}}
    provider = ScriptedProvider(
        [
            _response(tool_calls=[search_call]),  # issues span_id, so get_span clears step 3
            _response(tool_calls=[get_span_call]),  # 1st: real dispatch
            _response(tool_calls=[get_span_call]),  # 2nd: identical key, allow:memo
            _response(tool_calls=[get_span_call]),  # 3rd: memo_hits reaches loop_n, deny:loop
        ]
    )
    ex = _executor(provider)
    ex.hub_conn = conn
    ex.retriever_limit = 10
    ex.loop_n = 2
    sq = SubQuestion(idx=0, text="q", expected_evidence="claim")
    result = asyncio.run(worker(sq, ex, nonce="n1", temperature=0.0, max_output_tokens=200, max_turns=6))

    assert result.note == "loop_detected"
    # search_hub, then get_span twice (the loop-denied 3rd get_span never becomes a call record).
    assert len(result.calls) == 3
    assert [s.decision for s in ex.steps if s.tool == "get_span"] == ["allow", "allow:memo", "deny:loop"]


def test_worker_idx_is_recorded_on_the_worker_s_own_tool_rows(hub):
    """F9: a worker's search_hub/get_span/... rows must carry worker_idx, not only its model
    calls."""
    conn, _paper_id, _claim_id, span_id = hub
    tool_call = {"function": {"name": "get_span", "arguments": f'{{"id": {span_id}}}'}}
    provider = ScriptedProvider([_response(tool_calls=[tool_call]), _response(text="done")])
    ex = _executor(provider)
    ex.hub_conn = conn
    sq = SubQuestion(idx=2, text="q", expected_evidence="claim")
    asyncio.run(worker(sq, ex, nonce="n1", temperature=0.0, max_output_tokens=200, max_turns=6))

    tool_rows = [s for s in ex.steps if s.tool == "get_span"]
    assert tool_rows and all(s.worker_idx == 2 for s in tool_rows)
