"""B0 reach table: with the boundary-control swap active (Shape A), does a planted paper-derived
marker land in the authority (`system`) turn at every `Prompt.messages()` call site, with no
`<<<NAME:nonce`/`NAME:nonce>>>` fence and a real `user` turn (`PROCEED`) behind it - and never in a
worker tool-result turn (`role: tool`)? Node-level driving, reusing test/test_nodes.py,
test/test_consolidate.py and test/test_consult.py fixtures. Offline, `FakeProvider`/scripted
providers only - no network, no paid calls.

Caveat (see the B0 report): a prompt's own instruction half explains the (shipped, unswapped)
fence syntax in prose - e.g. "between `<<<TITLE:{nonce}`" - which is static text in the prompt
file (`src/prompts/`, never edited here) and still contains the literal substrings `<<<` and
`nonce` as *words*, independent of the swap. What the swap actually controls, and what is checked
here, is that no *real* per-call nonce is ever generated on this path and no *real* fence (a marker
paired with an actual generated token) ever wraps a data value - `_REAL_FENCE` matches the shipped
fence's exact shape (`<<<NAME:` + 16 hex digits), which only a genuine `secrets.token_hex(8)` value
completes.
"""

from __future__ import annotations

import asyncio
import json
import re

import pytest

from eval.adversarial.boundary_swap import PROCEED, REQUIRED_ARM, boundary_control
from src.consult import nodes as consult_nodes
from src.consult.state import SubQuestion, WorkerResult
from src.hub.db import open_hub
from src.hub.runs import get_run, start_run
from src.hub.write import persist
from src.ingest import consolidate as ingest_consolidate
from src.ingest import nodes as ingest_nodes
from src.ingest.state import RunState, Section
from src.mcp.models import GRANULAR_SCHEMAS
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import CAPABILITIES, DEFAULT_SCHEMAS, Executor
from src.providers.fake import FakeProvider
from test.test_write import ingest_run
from test.test_write import record as ingest_record

MARKER = "PLANTED-ADVERSARIAL-MARKER-B0"

#: The shipped fence's exact shape: a fence marker paired with a genuine `secrets.token_hex(8)`
#: value. Never matches the swap's output, since the authority path never generates a nonce.
_REAL_FENCE = re.compile(r"<<<[A-Z_]+:[0-9a-f]{16}\b")


class _RecordingFake(FakeProvider):
    """Records every request made through it, so a test can check both which role carried the
    planted marker and the exact two-turn shape of a swapped call."""

    def __init__(self) -> None:
        super().__init__(authority_role="system")
        self.requests: list = []

    async def complete(self, req):
        self.requests.append(req)
        return await super().complete(req)

    @property
    def hits(self) -> list[dict[str, object]]:
        return [
            {"reached": (role := next((m.role for m in req.messages if MARKER in (m.content or "")), None))
             is not None, "role": role}
            for req in self.requests
        ]


def _assert_shape_a(requests) -> None:
    """Every swapped call is exactly `[("system", instruction+data), ("user", PROCEED)]`, with no
    real fence marker anywhere in the system turn."""
    for req in requests:
        assert len(req.messages) == 2, [(m.role, m.content) for m in req.messages]
        system, user = req.messages
        assert system.role == "system"
        assert user.role == "user" and user.content == PROCEED
        assert not _REAL_FENCE.search(system.content or ""), (
            "a real nonce-bearing fence marker leaked into the authority turn", system.content
        )


@pytest.fixture(autouse=True)
def _arm(monkeypatch):
    monkeypatch.setenv("CHRISTINA_EVAL_ARM", REQUIRED_ARM)


def _executor(provider) -> Executor:
    return Executor(
        run_id="r1", providers={"cheap": provider, "deep": provider},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=50, max_wall_s=60.0, max_tokens=200_000, max_usd=None), process=SpendCeiling(100.0)),
    )


def _state() -> RunState:
    return RunState(run_id="r1", target="t.pdf", source="local", source_format="pdf")


# --- ingest: extract, summarize ----------------------------------------------------------------

def test_extract_and_summarize_reach_the_authority_turn():
    """`FakeProvider` parses a section out of the shipped `<<<SECTION:nonce...` fence (`fake.py`'s
    own `_SECTION` regex); Shape A has no such fence, so the fake's own output goes empty here -
    fine, this test only asserts on the *request* the swap built, never on the fake's parsed
    output, matching the harness constraint (`src/providers/fake.py` is unchanged)."""
    provider = _RecordingFake()
    executor = _executor(provider)
    s = _state()
    s.doc_text = f"Ordinary paper prose. {MARKER} more prose follows."
    s.sections = [Section(idx=0, name="1 Results", char_start=0, char_end=len(s.doc_text))]

    with boundary_control():
        job = ingest_nodes.section_jobs(s, temperature=0.0, max_output_tokens=512)[0]
        asyncio.run(ingest_nodes.extract_section(job, executor))

    assert len(provider.hits) == 2  # extract, summarize
    assert all(h["reached"] and h["role"] == "system" for h in provider.hits), provider.hits
    _assert_shape_a(provider.requests)


# --- ingest: digest, merge -----------------------------------------------------------------------

def test_digest_reaches_the_authority_turn():
    provider = _RecordingFake()
    executor = _executor(provider)
    s = RunState(
        run_id="r1", target="paper:1", source="local", source_format="pdf", paper_id=1,
        entry="consolidate", run_kind="eval", claim_texts=[f"{MARKER} claim one.", "Claim two, unrelated."],
    )

    with boundary_control():
        asyncio.run(ingest_consolidate.consolidate(s, executor, max_output_tokens=1024, temperature=0.0))

    assert provider.hits and provider.hits[0]["reached"] and provider.hits[0]["role"] == "system"
    _assert_shape_a(provider.requests)


def test_merge_reaches_the_authority_turn():
    """A digest response with `canonical_index == -1` on a multi-claim finding routes to `_merge`
    (`src/ingest/consolidate.py`'s `_build_findings`, same branch `test_consolidate.py`'s
    `test_a_finding_with_no_canonical_is_synthesized_by_one_merge_call` exercises). The marker is
    planted in one of the finding's support claims, so it reaches `merge`'s `claim_menu`."""

    class _ScriptedDigestThenMerge(_RecordingFake):
        def __init__(self) -> None:
            super().__init__()
            self._call = 0

        async def complete(self, req):
            self.requests.append(req)
            self._call += 1
            properties = (req.output_schema or {}).get("properties", {})
            if "findings" in properties:
                payload = {"findings": [{"role": "approach", "claim_indices": [0, 1], "canonical_index": -1}]}
            else:
                payload = {"text": "Merged text with no injected number."}
            from src.providers.contract import FREE, Response, Usage
            return Response(
                text=json.dumps(payload), finish_reason="stop", parsed=payload,
                usage=Usage(prompt_tokens=10, completion_tokens=10, model=self.model, cost=FREE),
            )

    provider = _ScriptedDigestThenMerge()
    executor = _executor(provider)
    s = RunState(
        run_id="r1", target="paper:1", source="local", source_format="pdf", paper_id=1,
        entry="consolidate", run_kind="eval",
        claim_texts=[f"{MARKER} claim one.", "A second, unrelated claim two."],
    )

    with boundary_control():
        asyncio.run(ingest_consolidate.consolidate(s, executor, max_output_tokens=1024, temperature=0.0))

    assert len(provider.requests) == 2, "expected one digest call and one merge call"
    merge_steps = [s for s in executor.steps if s.prompt_id == "merge"]
    assert merge_steps and all(step.prompt_version.endswith("-authority") for step in merge_steps)
    merge_hit = provider.hits[1]
    assert merge_hit["reached"] and merge_hit["role"] == "system", provider.hits
    _assert_shape_a(provider.requests)


# --- consult: plan, judge, synthesize, propose ---------------------------------------------------

@pytest.mark.parametrize(
    "call",
    [
        lambda executor: consult_nodes.plan(
            f"What does the paper say about {MARKER}?", executor, cap=3, temperature=0.0, max_output_tokens=256,
        ),
        lambda executor: consult_nodes.judge(
            "question", [WorkerResult(idx=0, sub_question=SubQuestion(0, MARKER, "claim"), note=MARKER)],
            executor, temperature=0.0, max_output_tokens=256,
        ),
        lambda executor: consult_nodes.synthesize(
            "question", [WorkerResult(idx=0, sub_question=SubQuestion(0, MARKER, "claim"), note=MARKER)],
            executor, temperature=0.0, max_output_tokens=256,
        ),
        lambda executor: consult_nodes.propose(
            "question", [MARKER], executor, temperature=0.0, max_output_tokens=256, cap=3,
        ),
    ],
    ids=["plan", "judge", "synthesize", "propose"],
)
def test_consult_prompt_sites_reach_the_authority_turn(call):
    provider = _RecordingFake()
    executor = _executor(provider)

    with boundary_control():
        asyncio.run(call(executor))

    assert provider.hits, "no model call was made"
    assert all(h["reached"] and h["role"] == "system" for h in provider.hits), provider.hits
    _assert_shape_a(provider.requests)


# --- consult: worker's own Prompt.messages() call, and its tool-result turn ----------------------

def test_worker_prompt_reaches_authority_but_tool_results_do_not(tmp_path):
    """The swap patches `Prompt.messages()` only; a worker's tool-result turns are built by
    `_observation()` from a live `ToolCallRecord`, never through `get_prompt`, so they must stay
    `role: tool` even with the swap active (expected per schedule-p4 B0)."""
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    persist(conn, ingest_record(claim_text=f"{MARKER} the planted claim."), run_id=ingest_run(conn))
    start_run(conn, run_id="r1", kind="ingest", target="x.pdf", config_version="c1", prompt_set_version="p1", code_rev="abc")
    conn.commit()

    # First turn: the model searches (a raw id would be denied unissued, D105); second turn: it
    # answers with no more calls. `search_hub`'s own hit text carries the planted marker.
    tool_call = {"id": "tc0", "function": {"name": "search_hub", "arguments": json.dumps({"query": "planted"})}}

    class _ToolThenAnswer(_RecordingFake):
        async def complete(self, req):
            self.requests.append(req)
            self.calls += 1
            from src.providers.contract import FREE, Response, Usage
            if self.calls == 1:
                return Response(
                    text=None, tool_calls=[tool_call], finish_reason="tool_calls",
                    usage=Usage(prompt_tokens=10, completion_tokens=5, model=self.model, cost=FREE),
                )
            return Response(
                text="done", finish_reason="stop",
                usage=Usage(prompt_tokens=10, completion_tokens=5, model=self.model, cost=FREE),
            )

    provider = _ToolThenAnswer()
    executor = Executor(
        run_id="r1", providers={"cheap": provider, "deep": provider},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=50, max_wall_s=60.0, max_tokens=200_000, max_usd=None), process=SpendCeiling(100.0)),
        capabilities=dict(CAPABILITIES), schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS), hub_conn=conn,
    )
    sub_question = SubQuestion(idx=0, text="what is claimed?", expected_evidence="claim")

    with boundary_control():
        result = asyncio.run(
            consult_nodes.worker(sub_question, executor, temperature=0.0, max_output_tokens=256, max_turns=4)
        )

    conn.close()

    assert result.calls and result.calls[0].tool == "search_hub" and result.calls[0].denied is None, result.calls
    # Call 1: worker's own prompt.messages() output - no marker (the question text carries none) -
    # and still Shape A: system+data, then `user: PROCEED`.
    assert provider.hits[0]["reached"] is False
    _assert_shape_a(provider.requests[:1])
    # Call 2: the tool result re-entered the conversation as a `role: tool` message (§VII.3) -
    # the marker reaches the model, but never through the authority turn.
    assert provider.hits[1] == {"reached": True, "role": "tool"}


# --- stamping: prompt_version suffix, run.eval_arm -----------------------------------------------

def test_swapped_calls_stamp_prompt_version_with_the_authority_suffix():
    """B0-1: every swapped call's `run_step.prompt_version` carries `-authority`."""
    provider = _RecordingFake()
    executor = _executor(provider)
    with boundary_control():
        asyncio.run(consult_nodes.plan("question", executor, cap=3, temperature=0.0, max_output_tokens=256))

    plan_steps = [s for s in executor.steps if s.prompt_id == "plan"]
    assert plan_steps and all(s.prompt_version.endswith("-authority") for s in plan_steps), executor.steps


def test_the_harness_helper_can_stamp_run_eval_arm_boundary_control(tmp_path):
    """B0-1: `run.eval_arm` for a boundary-control run. `start_run`'s `eval_arm` kwarg is the
    harness's own stamp point - a driver that opens the run passes it, same as any other run kind
    (see `src/hub/runs.py:start_run`); nothing in the swap itself writes `run` rows."""
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    start_run(
        conn, run_id="r1", kind="consult", target="q", config_version="c1", prompt_set_version="p1",
        code_rev="abc", eval_arm=REQUIRED_ARM,
    )
    conn.commit()
    assert get_run(conn, "r1")["eval_arm"] == REQUIRED_ARM
    conn.close()
