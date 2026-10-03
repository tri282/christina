"""The trace: a run row per run, a step row per call, and totals that never conflate the columns."""

from __future__ import annotations

import pytest

from src.hub.db import open_hub
from src.hub.models import RunStep
from src.hub.runs import (
    append_steps,
    dump_issued_ids,
    finish_run,
    get_run,
    get_steps,
    set_issued_ids,
    set_run_output,
    set_run_status,
    start_run,
)
from src.mediation.trace import totals_from_steps

BUSY_TIMEOUT_MS = 5_000
VERSIONS = {"config_version": "c1", "prompt_set_version": "p1", "code_rev": "abc123-dirty"}


@pytest.fixture
def conn(tmp_path):
    c = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    yield c
    c.close()


def step(seq: int, **overrides) -> RunStep:
    base = {
        "run_id": "r1", "seq": seq, "node": "extract", "tool": "model.complete:cheap",
        "args_hash": "h", "decision": "allow", "decide_version": "p0.1",
        "checks_applied": "capability,budget", "tier": "cheap", "model": "gpt-oss-20b",
        "prompt_tokens": 100, "completion_tokens": 50, "usd_actual": 0.0, "usd_notional": 0.001,
    }
    return RunStep(**(base | overrides))


def open_a_run(conn, *, retriever: str | None = None, **overrides) -> str:
    start_run(conn, run_id="r1", kind="ingest", target="paper.pdf", rate_card="2026-09-15",
              retriever=retriever, **(VERSIONS | overrides))
    return "r1"


def test_a_run_opens_as_running_with_its_version_ids(conn):
    open_a_run(conn)
    row = get_run(conn, "r1")
    assert row is not None
    assert row["status"] == "running"
    assert row["ended_at"] is None
    assert (row["config_version"], row["prompt_set_version"], row["code_rev"]) == ("c1", "p1", "abc123-dirty")
    assert row["rate_card"] == "2026-09-15"


def test_a_crashed_run_leaves_a_running_row_rather_than_nothing(conn):
    open_a_run(conn)
    assert get_run(conn, "r1")["status"] == "running"


def test_steps_are_appended_in_order(conn):
    open_a_run(conn)
    assert append_steps(conn, [step(1), step(2, node="summarize")]) == 2
    rows = get_steps(conn, "r1")
    assert [r["seq"] for r in rows] == [1, 2]
    assert rows[0]["checks_applied"] == "capability,budget"
    assert rows[0]["created_at"]


def test_appending_nothing_writes_nothing(conn):
    open_a_run(conn)
    assert append_steps(conn, []) == 0


def test_a_step_cannot_reference_a_run_that_does_not_exist(conn):
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        append_steps(conn, [step(1, run_id="nope")])


def test_finishing_writes_the_totals(conn):
    open_a_run(conn)
    steps = [step(1), step(2, tier="deep", model="gpt-oss-120b", prompt_tokens=200, completion_tokens=80, usd_notional=0.01)]
    append_steps(conn, steps)
    finish_run(conn, "r1", status="complete", totals=totals_from_steps(steps), partial=False)

    row = get_run(conn, "r1")
    assert row["status"] == "complete"
    assert row["ended_at"]
    assert (row["cheap_prompt_tokens"], row["cheap_completion_tokens"]) == (100, 50)
    assert (row["deep_prompt_tokens"], row["deep_completion_tokens"]) == (200, 80)
    assert row["usd_notional"] == pytest.approx(0.011)
    assert row["usd_actual"] == 0.0
    assert row["usd_notional_unpriced"] == 0
    assert row["partial"] == 0


# --- the roll-up rules ----------------------------------------------------

def test_tiers_are_never_pooled():
    totals = totals_from_steps([step(1), step(2, tier="deep", prompt_tokens=7, completion_tokens=3)])
    assert (totals.cheap_prompt_tokens, totals.deep_prompt_tokens) == (100, 7)


def test_one_unpriced_step_poisons_the_notional_total_and_sets_the_flag(conn):
    open_a_run(conn)
    steps = [step(1), step(2, usd_notional=None)]
    append_steps(conn, steps)
    totals = totals_from_steps(steps)
    assert totals.usd_notional is None
    assert totals.usd_notional_unpriced is True

    finish_run(conn, "r1", status="complete", totals=totals, partial=False)
    row = get_run(conn, "r1")
    assert row["usd_notional"] is None
    assert row["usd_notional_unpriced"] == 1


def test_an_unmetered_run_still_reports_a_real_zero_actual():
    totals = totals_from_steps([step(1), step(2)])
    assert totals.usd_actual == 0.0
    assert totals.usd_notional is not None


def test_a_denied_step_spent_nothing_and_does_not_poison():
    """A deny never called the provider, so it is not an unpriced cost — it is not a cost."""
    denied = step(2, decision="deny:capability", tier=None, model=None, prompt_tokens=None,
                  completion_tokens=None, usd_actual=None, usd_notional=None)
    totals = totals_from_steps([step(1), denied])
    assert totals.usd_notional == pytest.approx(0.001)
    assert totals.usd_notional_unpriced is False
    assert totals.steps == 2


def test_a_partial_run_records_the_flag_and_the_rung(conn):
    open_a_run(conn)
    steps = [step(1)]
    append_steps(conn, steps)
    finish_run(conn, "r1", status="partial", totals=totals_from_steps(steps, degradation_rung="marked_holes"), partial=True)
    row = get_run(conn, "r1")
    assert (row["status"], row["partial"], row["degradation_rung"]) == ("partial", 1, "marked_holes")


def test_a_run_carries_every_answer_affecting_version_id(conn):
    """§IV.4: prompt set, config, code rev, rate card and retriever, all on the row they produced.

    Kept as separate ids rather than folded into one hash, mitya's shape: `config_version` moving
    must not look like a prompt edit, and a metric that pooled the two could not say which changed.
    """
    open_a_run(conn, retriever="fts5")
    row = get_run(conn, "r1")
    for column in ("config_version", "prompt_set_version", "code_rev", "rate_card", "retriever"):
        assert row[column], f"{column} is not stamped"


def test_a_status_cas_has_exactly_one_winner(conn, tmp_path):
    """D117: two approvals of one suspended consult, on two connections; the second sees rowcount 0."""
    start_run(conn, run_id="r1", kind="consult", target="question:abc", **VERSIONS)
    finish_run(conn, "r1", status="suspended", totals=totals_from_steps([]), partial=False)
    other = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    try:
        assert set_run_status(conn, "r1", "approving", expect="suspended") is True
        assert set_run_status(other, "r1", "approving", expect="suspended") is False
    finally:
        other.close()
    assert get_run(conn, "r1")["status"] == "approving"


def test_a_status_move_leaves_the_totals_as_written(conn):
    start_run(conn, run_id="r1", kind="consult", target="question:abc", **VERSIONS)
    finish_run(conn, "r1", status="suspended", totals=totals_from_steps([step(1)]), partial=False,
               output_json='{"answer": ""}')
    assert set_run_status(conn, "r1", "rejected") is True
    row = get_run(conn, "r1")
    assert (row["status"], row["steps"], row["output_json"]) == ("rejected", 1, '{"answer": ""}')


def test_set_issued_ids_writes_the_column(conn):
    """D131: `serve` is the one writer, called once at session close."""
    start_run(conn, run_id="r1", kind="session", target="mcp.stdio", **VERSIONS)
    assert get_run(conn, "r1")["issued_ids"] is None
    set_issued_ids(conn, "r1", '{"paper": [1, 2], "span": [7]}')
    assert get_run(conn, "r1")["issued_ids"] == '{"paper": [1, 2], "span": [7]}'


def test_set_run_output_cas_writes_once(conn):
    """D132: the arm B driver's post-hoc write, only ever targeting a kind='eval' row, once."""
    start_run(conn, run_id="e1", kind="eval", target="question:abc", eval_arm="B", **VERSIONS)
    assert set_run_output(conn, "e1", '{"answer": "x"}') is True
    assert get_run(conn, "e1")["output_json"] == '{"answer": "x"}'
    # A second write with expect_null=True is refused: exactly one writer.
    assert set_run_output(conn, "e1", '{"answer": "y"}') is False
    assert get_run(conn, "e1")["output_json"] == '{"answer": "x"}'


def test_set_run_output_refuses_a_non_eval_run(conn):
    start_run(conn, run_id="r1", kind="consult", target="question:abc", **VERSIONS)
    assert set_run_output(conn, "r1", '{"answer": "x"}') is False
    assert get_run(conn, "r1")["output_json"] is None


def test_a_mixed_kind_dump_is_byte_stable():
    """D195: `arxiv` ids are strings beside the int kinds; each kind sorts on its own type."""
    one = dump_issued_ids({"span": {7, 3}, "arxiv": {"2005.11401", "1706.03762"}, "paper": {2, 10}})
    two = dump_issued_ids({"paper": {10, 2}, "arxiv": {"1706.03762", "2005.11401"}, "span": {3, 7}})
    assert one == two == '{"arxiv": ["1706.03762", "2005.11401"], "paper": [2, 10], "span": [3, 7]}'
