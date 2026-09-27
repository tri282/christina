"""The A/B headline loop with stub arms: column order, D141 retries and halts, and the ceilings."""

from __future__ import annotations

import asyncio
import json

from eval.ab_arm_a import open_batch_run
from eval.ab_run import COLUMNS, Ceilings, question_target, run_batch
from src.hub.models import RunStep
from src.hub.runs import append_steps, finish_run, get_run, set_run_output, start_run
from src.mediation.executor import CallFailed
from src.mediation.trace import totals_from_steps
from test.test_mcp_consult import full_hub  # noqa: F401

VERSIONS = {"config_version": "c1", "prompt_set_version": "n/a", "code_rev": "abc123"}
QUESTIONS = [{"id": "q1", "question": "first?"}, {"id": "q2", "question": "second?"}]
ROOMY = Ceilings(project_usd=1.0, arm_b_sessions=10, arm_b_notional_usd=5.0)


def _parent(conn):
    return open_batch_run(conn, set_version="s", mask_id="m", seed=1, hub_base_hash="h",
                          claude_version="2.1.283", model="claude-sonnet-5", code_rev="abc123")


def _consult(conn, parent, question, *, status="completed", usd=0.001, model_calls=1):
    run_id = f"c{conn.execute('SELECT count(*) FROM run').fetchone()[0]}"
    start_run(conn, run_id=run_id, kind="consult", target=question_target(question),
              parent_run_id=parent, eval_arm="A", **VERSIONS)
    steps = [
        RunStep(run_id=run_id, seq=i + 1, node="worker", tool="model.complete:cheap", args_hash="h",
                decision="allow", decide_version="p0.1", checks_applied="capability")
        for i in range(model_calls)
    ]
    append_steps(conn, steps)
    finish_run(conn, run_id, status=status, totals=totals_from_steps([]), partial=False)
    conn.execute("UPDATE run SET usd_actual = ? WHERE id = ?", (usd, run_id))
    conn.commit()
    return run_id


def _arm_b_row(conn, parent, run_id, target, output):
    start_run(conn, run_id=run_id, kind="eval", target=target, parent_run_id=parent, eval_arm="B", **VERSIONS)
    set_run_output(conn, run_id, json.dumps(output))
    return output


def _run(conn, parent, arm_a, arm_b, ceilings=ROOMY, questions=QUESTIONS):
    log: list[dict] = []
    report = asyncio.run(run_batch(conn, questions=questions, parent_run_id=parent, arm_a=arm_a, arm_b=arm_b,
                                   ceilings=ceilings, log=log.append))
    return report, log


def _answer(usd=0.05):
    return {"answer": "a", "arm_b": {"usd_notional": usd}}


def test_every_question_runs_every_column_in_order(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)
    seen: list[tuple[str, bool]] = []

    async def arm_a(question, single_pass):
        seen.append((question, single_pass))
        return _consult(conn, parent, question)

    def arm_b(question, run_id, target):
        return _arm_b_row(conn, parent, run_id, target, _answer())

    report, log = _run(conn, parent, arm_a, arm_b)
    assert report["halted"] is None
    assert [(e["qid"], e["column"]) for e in log] == [(q["id"], c) for q in QUESTIONS for c in COLUMNS]
    assert seen[:3] == [("first?", False), ("first?", True), ("first?", False)]
    assert report["arm_b_sessions"] == 2


def test_arm_b_transport_gets_one_retry_that_supersedes(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)
    outcomes = iter([{"output_absent_reason": "window_stop", "arm_b": {}}, _answer()])

    async def arm_a(question, single_pass):
        return _consult(conn, parent, question)

    def arm_b(question, run_id, target):
        return _arm_b_row(conn, parent, run_id, target, next(outcomes))

    _report, log = _run(conn, parent, arm_a, arm_b, questions=QUESTIONS[:1])
    b = [e for e in log if e["column"] == "B"]
    assert [e["class"] for e in b] == ["window_stop", "answer"]
    assert b[1]["retry_of"] == b[0]["run_id"]
    assert json.loads(get_run(conn, b[0]["run_id"])["output_json"])["superseded_by"] == b[1]["run_id"]


def test_arm_b_model_class_is_never_retried(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, single_pass):
        return _consult(conn, parent, question)

    def arm_b(question, run_id, target):
        return _arm_b_row(conn, parent, run_id, target, {"output_absent_reason": "timeout", "arm_b": {}})

    report, log = _run(conn, parent, arm_a, arm_b, questions=QUESTIONS[:1])
    assert [e["class"] for e in log if e["column"] == "B"] == ["timeout"]
    assert report["halted"] is None


def test_harness_class_halts_the_batch(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, single_pass):
        return _consult(conn, parent, question)

    def arm_b(question, run_id, target):
        return _arm_b_row(conn, parent, run_id, target, {"output_absent_reason": "arm_b_env_contaminated",
                                                         "arm_b": {}})

    report, log = _run(conn, parent, arm_a, arm_b)
    assert "harness" in report["halted"]
    assert all(e["qid"] == "q1" for e in log)


def test_arm_b_session_ceiling_halts_before_the_next_session(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, single_pass):
        return _consult(conn, parent, question)

    def arm_b(question, run_id, target):
        return _arm_b_row(conn, parent, run_id, target, _answer())

    report, _ = _run(conn, parent, arm_a, arm_b,
                     ceilings=Ceilings(project_usd=1.0, arm_b_sessions=1, arm_b_notional_usd=5.0))
    assert report["arm_b_sessions"] == 1
    assert "session ceiling" in report["halted"]


def test_project_ceiling_halts_arm_a(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, single_pass):
        return _consult(conn, parent, question, usd=0.02)

    def arm_b(question, run_id, target):
        return _arm_b_row(conn, parent, run_id, target, _answer())

    report, log = _run(conn, parent, arm_a, arm_b,
                       ceilings=Ceilings(project_usd=0.03, arm_b_sessions=10, arm_b_notional_usd=5.0))
    assert "project ceiling" in report["halted"]
    assert report["project_usd_actual"] >= 0.03
    assert len([e for e in log if e["column"] != "B"]) == 2


def test_arm_a_transport_failure_retries_once_with_retry_of(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)
    calls = {"n": 0}

    async def arm_a(question, single_pass):
        calls["n"] += 1
        if calls["n"] == 1:
            _consult(conn, parent, question, status="failed", model_calls=0)
            raise CallFailed("provider unreachable")
        return _consult(conn, parent, question)

    def arm_b(question, run_id, target):
        return _arm_b_row(conn, parent, run_id, target, _answer())

    _report, log = _run(conn, parent, arm_a, arm_b, questions=QUESTIONS[:1])
    a1 = [e for e in log if e["column"] == "A1"]
    assert [e["class"] for e in a1] == ["transport", "answer"]
    assert a1[1]["retry_of"] == a1[0]["run_id"]
    assert a1[0]["error"] == "provider unreachable"


def test_a_transport_failure_repeated_on_its_retry_halts(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, single_pass):
        return _consult(conn, parent, question)

    def arm_b(question, run_id, target):
        return _arm_b_row(conn, parent, run_id, target, {"output_absent_reason": "no_stream_json", "arm_b": {}})

    report, log = _run(conn, parent, arm_a, arm_b)
    assert "not transient" in report["halted"]
    assert report["arm_b_sessions"] == 2
    assert all(e["qid"] == "q1" for e in log)


def test_resume_skips_done_pairs_and_supersedes_prior_failures(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)
    failed_b = _arm_b_row(conn, parent, "old-b", question_target("first?"),
                          {"output_absent_reason": "no_stream_json", "arm_b": {}})
    assert failed_b
    prior = [
        {"qid": "q1", "column": "A1", "run_id": "old-a1", "class": "answer"},
        {"qid": "q1", "column": "single_pass", "run_id": "old-sp", "class": "answer"},
        {"qid": "q1", "column": "B", "run_id": "old-b", "class": "no_stream_json"},
    ]
    ran: list[tuple[str, bool]] = []

    async def arm_a(question, single_pass):
        ran.append((question, single_pass))
        return _consult(conn, parent, question)

    def arm_b(question, run_id, target):
        return _arm_b_row(conn, parent, run_id, target, _answer())

    log: list[dict] = []
    report = asyncio.run(run_batch(conn, questions=QUESTIONS, parent_run_id=parent, arm_a=arm_a, arm_b=arm_b,
                                   ceilings=ROOMY, log=log.append, prior_attempts=prior))
    assert report["halted"] is None
    assert [(e["qid"], e["column"]) for e in log] == [("q1", "B"), ("q1", "A2")] + [("q2", c) for c in COLUMNS]
    new_b = log[0]
    assert new_b["retry_of"] == "old-b"
    assert json.loads(get_run(conn, "old-b")["output_json"])["superseded_by"] == new_b["run_id"]
