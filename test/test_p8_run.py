"""P8 grid runner: env-file parsing, per-column Settings, the interleave order, and the halts
(ceiling, a second upstream, an out-of-set allow, resume-by-question-id)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from eval.ab_run import question_target
from eval.p8_run import (
    ALL_COLUMNS,
    COLUMNS_R1,
    COLUMNS_R2,
    Ceilings,
    Column,
    build_column_settings,
    build_settings_by_column,
    columns_for_question,
    done_from_attempts,
    main,
    open_batch_run,
    parse_env_file,
    run_grid,
)
from src.hub.models import RunStep
from src.hub.runs import append_steps, finish_run, start_run
from src.mediation.executor import CallFailed
from src.mediation.trace import totals_from_steps
from test.test_mcp_consult import full_hub  # noqa: F401
from test.test_settings import ENV as SETTINGS_ENV

_ROOT = Path(__file__).resolve().parents[1]

VERSIONS = {"config_version": "c1", "prompt_set_version": "p1", "code_rev": "abc123"}
QUESTIONS = [{"id": "h1", "question": "an H question"}, {"id": "c1", "question": "a C question"}]


def test_columns_for_question_c_includes_sonnet_h_does_not():
    c_labels = [c.label for c in columns_for_question(slice_c=True)]
    h_labels = [c.label for c in columns_for_question(slice_c=False)]
    assert c_labels == [c.label for c in COLUMNS_R1] + [c.label for c in COLUMNS_R2]
    assert h_labels == [c.label for c in COLUMNS_R1 if not c.sonnet_only_slice_c] + [c.label for c in COLUMNS_R2]
    assert "p8-sonnet-fts5" in c_labels
    assert "p8-sonnet-fts5" not in h_labels


def test_every_column_has_its_own_label_per_arm_and_retriever():
    """P1 (operator 2026-09-28): the label is the column's identity, one per (arm, retriever)."""
    assert [c.label for c in COLUMNS_R1] == [
        "p8-loop-fts5", "p8-single-fts5", "p8-plan-fts5", "p8-sonnet-fts5",
        "p8-loop-dense", "p8-single-dense", "p8-plan-dense",
    ]
    assert [c.label for c in COLUMNS_R2] == [
        "p8-loop-fts5-r2", "p8-single-fts5-r2", "p8-plan-fts5-r2",
        "p8-loop-dense-r2", "p8-single-dense-r2", "p8-plan-dense-r2",
    ]
    for c in ALL_COLUMNS:
        assert c.label.removesuffix("-r2").endswith(c.retriever)


def _grid_env_mapping(monkeypatch) -> dict[str, dict[str, str]]:
    monkeypatch.setenv("BASETEN_API_KEY", "fake-baseten")
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-openrouter")
    return {
        "baseten": parse_env_file(_ROOT / "env.baseten.example.sh"),
        "openrouter": parse_env_file(_ROOT / "env.openrouter.example.sh"),
    }


def test_settings_by_column_gives_the_fts5_and_dense_columns_their_own_retriever(tmp_path, monkeypatch):
    """R1 + R6: every grid column builds from the real example env files, and the fts5 and dense
    sub-columns of one arm do not share a `Settings`."""
    by_column = build_settings_by_column(
        ALL_COLUMNS, _grid_env_mapping(monkeypatch), hub_path=str(tmp_path / "hub.db"),
        checkpoint_path=str(tmp_path / "cp.db"), rate_card_path="pricing/2026-09-20.json",
    )
    assert set(by_column) == {c.label for c in ALL_COLUMNS}
    assert by_column["p8-loop-fts5"].retriever == "fts5"
    assert by_column["p8-loop-dense"].retriever == "dense"
    assert by_column["p8-loop-dense"].embed_model == "qwen/qwen3-embedding-8b"
    assert by_column["p8-sonnet-fts5"].provider == "openrouter"


def test_settings_by_column_refuses_a_duplicate_label(tmp_path):
    twins = (Column("p8-loop", "baseten", {}, "fts5"), Column("p8-loop", "baseten", {}, "dense"))
    with pytest.raises(ValueError, match="duplicate"):
        build_settings_by_column(
            twins, {"baseten": dict(SETTINGS_ENV)}, hub_path=str(tmp_path / "hub.db"),
            checkpoint_path=str(tmp_path / "cp.db"), rate_card_path="pricing/2026-09-20.json",
        )


def test_the_openrouter_example_env_keeps_sonnet_on_fts5():
    """R6 / A1: Sonnet x dense is out of P8; sourcing the file for `christina ask` stays FTS5."""
    assert parse_env_file(_ROOT / "env.openrouter.example.sh")["CHRISTINA_RETRIEVER"] == "fts5"
    assert parse_env_file(_ROOT / "env.baseten.example.sh")["CHRISTINA_RETRIEVER"] == "fts5"


def test_columns_r2_is_baseten_only_and_six_long():
    assert len(COLUMNS_R2) == 6
    assert {c.env_key for c in COLUMNS_R2} == {"baseten"}
    assert all(c.label.endswith("-r2") for c in COLUMNS_R2)


def test_parse_env_file_strips_quotes_and_expands_vars(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sekrit")
    f = tmp_path / "env.sh"
    f.write_text(
        "# a comment\n"
        "export CHRISTINA_PROVIDER=openrouter\n"
        'export CHRISTINA_API_KEY="$OPENROUTER_API_KEY"\n'
        "export CHRISTINA_RETRIEVER='fts5'\n"
        "not_an_export=1\n",
        encoding="utf-8",
    )
    env = parse_env_file(f)
    assert env == {
        "CHRISTINA_PROVIDER": "openrouter", "CHRISTINA_API_KEY": "sekrit", "CHRISTINA_RETRIEVER": "fts5",
    }


def test_build_column_settings_pins_hub_checkpoint_rate_card_and_retriever(tmp_path):
    env_mapping = {"baseten": dict(SETTINGS_ENV)}
    column = COLUMNS_R1[0]  # p8-loop-fts5, baseten
    settings = build_column_settings(
        column, env_mapping, hub_path=str(tmp_path / "hub.db"),
        checkpoint_path=str(tmp_path / "cp.db"), rate_card_path="pricing/2026-09-28.json",
    )
    assert settings.hub_path == str(tmp_path / "hub.db")
    assert settings.rate_card_path == "pricing/2026-09-28.json"
    assert settings.retriever == "fts5"
    assert settings.consult_max_usd == "0.50"


def _consult(conn, parent, question, column, *, status="completed", usd=0.0, upstream=None,
             retriever="fts5", model_calls=1, tool="model.complete:cheap", embed_upstream=None, error=None):
    run_id = f"c{conn.execute('SELECT count(*) FROM run').fetchone()[0]}"
    label = column.label if isinstance(column, Column) else column
    start_run(conn, run_id=run_id, kind="consult", target=question_target(question), parent_run_id=parent,
              eval_arm=label, retriever=retriever, **VERSIONS)
    steps = [
        RunStep(run_id=run_id, seq=i + 1, node="worker", tool=tool, args_hash="h", decision="allow",
                decide_version="p0.1", checks_applied="capability", upstream=upstream, error=error)
        for i in range(model_calls)
    ]
    if embed_upstream is not None:
        steps.append(RunStep(
            run_id=run_id, seq=len(steps) + 1, node="retrieve.embed", tool="model.embed", args_hash="h",
            decision="allow", decide_version="p0.1", checks_applied="capability", upstream=embed_upstream,
        ))
    append_steps(conn, steps)
    finish_run(conn, run_id, status=status, totals=totals_from_steps([]), partial=False)
    conn.execute("UPDATE run SET usd_actual = ? WHERE id = ?", (usd, run_id))
    conn.commit()
    return run_id


ROOMY = Ceilings(baseten_usd_actual=100.0, openrouter_usd_actual=100.0, max_transport_class=100)
#: `arm_a` in these tests ignores `settings` entirely; every column still needs an entry so
#: `run_grid`'s per-column lookup (a defect check in its own right) never masks the test's own halt.
_DUMMY_SETTINGS_BY_COLUMN = {c.label: object() for c in ALL_COLUMNS}


def _parent(conn):
    return open_batch_run(
        conn, set_version="s", mask_id="m", seed=1, hub_base_hash="h", spine_hash="sp",
        embed_model="m", embed_templates="t", columns=tuple(c.label for c in ALL_COLUMNS),
        rules_file_sha256="r", openrouter_key_usage_start=1.0, code_rev="abc123",
    )


def _grid(conn, parent, arm_a, *, questions=QUESTIONS, ceilings=ROOMY, slice_c_ids=frozenset(),
          prior_attempts=(), key_usage=lambda: 1.0, log=None):
    return asyncio.run(run_grid(
        conn, questions=list(questions), slice_c_ids=slice_c_ids, settings_by_column=_DUMMY_SETTINGS_BY_COLUMN,
        parent_run_id=parent, ceilings=ceilings, code_rev="abc123", arm_a=arm_a,
        log=log or (lambda e: None), key_usage=key_usage, openrouter_key_usage_start=1.0,
        prior_attempts=list(prior_attempts),
    ))


def test_run_grid_halts_when_the_baseten_ceiling_is_reached(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, settings, column):
        return _consult(conn, parent, question, column, usd=0.06)

    report = _grid(conn, parent, arm_a, ceilings=Ceilings(baseten_usd_actual=0.1, openrouter_usd_actual=1.0,
                                                            max_transport_class=100))
    assert report["halted"] is not None
    assert "Baseten actual ceiling" in report["halted"]


def test_run_grid_halts_on_the_openrouter_key_usage_delta(full_hub):  # noqa: F811
    """D163: the Sonnet column is bounded by the key's own usage delta, not by summed usd_actual
    (every Sonnet row here reports $0.00)."""
    conn, *_ = full_hub
    parent = _parent(conn)
    usage = iter([1.0, 1.3])

    async def arm_a(question, settings, column):
        return _consult(conn, parent, question, column, usd=0.0)

    c_questions = [{"id": "c1", "question": "a C question"}, {"id": "c2", "question": "another"}]
    report = _grid(conn, parent, arm_a, questions=c_questions, slice_c_ids=frozenset({"c1", "c2"}),
                   key_usage=lambda: next(usage),
                   ceilings=Ceilings(baseten_usd_actual=100.0, openrouter_usd_actual=0.25, max_transport_class=100))
    assert report["halted"] is not None and "OpenRouter key-usage ceiling" in report["halted"]
    assert [a["column"] for a in report["attempts"] if a["column"] == "p8-sonnet-fts5"] == ["p8-sonnet-fts5"]


def test_run_grid_halts_on_a_second_distinct_upstream_within_one_column(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)
    by_question = {"a": "deepinfra", "b": "novita"}

    async def arm_a(question, settings, column):
        return _consult(conn, parent, question, column, upstream=by_question[question])

    questions = [{"id": "q1", "question": "a"}, {"id": "q2", "question": "b"}]
    report = _grid(conn, parent, arm_a, questions=questions)
    assert report["halted"] is not None and "upstream" in report["halted"]
    assert report["halted"].startswith("p8-loop-fts5:")


def test_run_grid_takes_one_upstream_per_route_on_a_dense_column(full_hub):  # noqa: F811
    """P2 (operator 2026-09-28): an unrouted Baseten chat route (NULL) beside a routed embed route
    (DeepInfra) is one upstream per route, not two in one column."""
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, settings, column):
        embed = "DeepInfra" if column.retriever == "dense" else None
        return _consult(conn, parent, question, column, upstream=None, embed_upstream=embed)

    report = _grid(conn, parent, arm_a)
    assert report["halted"] is None
    assert len(report["attempts"]) == 2 * len(columns_for_question(slice_c=False))


def test_run_grid_halts_on_an_out_of_set_allow(full_hub):  # noqa: F811
    """A defect check (P8-X3): `worker` allowed to `model.embed` is outside its capability set."""
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, settings, column):
        return _consult(conn, parent, question, column, tool="model.embed")

    report = _grid(conn, parent, arm_a, questions=[QUESTIONS[0]])
    assert report["halted"] is not None and "out-of-set allow" in report["halted"]


def test_run_grid_resume_skips_done_question_columns(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)
    calls = []

    async def arm_a(question, settings, column):
        calls.append((question, column.label))
        return _consult(conn, parent, question, column)

    prior = [{"qid": "h1", "column": c.label, "class": "answer", "run_id": "x"}
             for c in columns_for_question(slice_c=False)]
    report = _grid(conn, parent, arm_a, questions=[QUESTIONS[0]], prior_attempts=prior)
    assert calls == []
    assert report["halted"] is None
    assert report["attempts"] == []


def test_done_from_attempts_keeps_the_last_attempt_and_reruns_transport_and_no_row():
    prior = [
        {"qid": "q1", "column": "p8-loop-fts5", "class": "transport"},
        {"qid": "q1", "column": "p8-loop-fts5", "class": "answer"},
        {"qid": "q1", "column": "p8-loop-dense", "class": "answer"},
        {"qid": "q1", "column": "p8-loop-dense", "class": "transport"},
        {"qid": "q2", "column": "p8-loop-fts5", "class": "no_row"},
        {"qid": "q2", "column": "p8-plan-fts5", "class": "is_error"},
    ]
    assert done_from_attempts(prior) == frozenset({("q1", "p8-loop-fts5"), ("q2", "p8-plan-fts5")})


def test_a_transport_class_consult_retries_once_and_the_retry_names_its_original(full_hub):  # noqa: F811
    """8f step 2: one retry; an `embed_unavailable` consult is transport class too."""
    conn, *_ = full_hub
    parent = _parent(conn)
    failed = {"p8-loop-fts5", "p8-loop-dense"}

    async def arm_a(question, settings, column):
        if column.label in failed:
            failed.discard(column.label)
            if column.retriever == "dense":
                return _consult(conn, parent, question, column, tool="search_hub",
                                error="embed_unavailable: boom")
            run_id = _consult(conn, parent, question, column, status="failed", tool="search_hub")
            raise CallFailed(f"consult_failed: {run_id}")
        return _consult(conn, parent, question, column)

    report = _grid(conn, parent, arm_a, questions=[QUESTIONS[0]])
    assert report["halted"] is None
    loop = [a for a in report["attempts"] if a["column"] in ("p8-loop-fts5", "p8-loop-dense")]
    assert [(a["column"], a["attempt"], a["class"]) for a in loop] == [
        ("p8-loop-fts5", 1, "transport"), ("p8-loop-fts5", 2, "answer"),
        ("p8-loop-dense", 1, "transport"), ("p8-loop-dense", 2, "answer"),
    ]
    assert loop[1]["retry_of"] == loop[0]["run_id"] and loop[3]["retry_of"] == loop[2]["run_id"]


def test_run_grid_halts_past_the_transport_ceiling(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)

    seen: set[str] = set()

    async def arm_a(question, settings, column):
        if column.label not in seen:  # every column's first attempt is transport, its retry answers
            seen.add(column.label)
            return _consult(conn, parent, question, column, status="failed", tool="search_hub")
        return _consult(conn, parent, question, column)

    report = _grid(conn, parent, arm_a, questions=[QUESTIONS[0]],
                   ceilings=Ceilings(baseten_usd_actual=100.0, openrouter_usd_actual=1.0, max_transport_class=3))
    assert report["halted"] == "transport-class consults exceeded 3"
    assert len(report["attempts"]) == 7


def test_a_transport_failure_repeated_on_its_retry_halts(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, settings, column):
        return _consult(conn, parent, question, column, status="failed", tool="search_hub")

    report = _grid(conn, parent, arm_a, questions=[QUESTIONS[0]])
    assert "transport failure repeated on its retry" in report["halted"]
    assert [a["attempt"] for a in report["attempts"]] == [1, 2]


def test_a_retry_marks_its_original_superseded_in_the_hub(full_hub):  # noqa: F811
    """D141 (operator 2026-09-28): the hub alone records the supersession when the original has an
    output_json to carry it."""
    conn, *_ = full_hub
    parent = _parent(conn)
    first = {"p8-loop-fts5"}

    async def arm_a(question, settings, column):
        if column.label in first:
            first.discard(column.label)
            run_id = _consult(conn, parent, question, column, tool="search_hub", error="embed_unavailable: x")
            conn.execute("UPDATE run SET output_json = '{}' WHERE id = ?", (run_id,))
            conn.commit()
            return run_id
        return _consult(conn, parent, question, column)

    report = _grid(conn, parent, arm_a, questions=[QUESTIONS[0]])
    original, retry = [a for a in report["attempts"] if a["column"] == "p8-loop-fts5"]
    assert retry["retry_of"] == original["run_id"] and retry["superseded_in_hub"] is True
    row = conn.execute("SELECT output_json FROM run WHERE id = ?", (original["run_id"],)).fetchone()
    assert json.loads(row["output_json"])["superseded_by"] == retry["run_id"]


def test_a_resumed_transport_pair_is_its_one_retry_never_a_fresh_pair(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)
    qid = QUESTIONS[0]["id"]

    async def arm_a(question, settings, column):
        return _consult(conn, parent, question, column)

    prior = [{"qid": qid, "column": "p8-loop-fts5", "attempt": 1, "run_id": "r-orig", "class": "transport"}]
    report = _grid(conn, parent, arm_a, questions=[QUESTIONS[0]], prior_attempts=prior)
    resumed = [a for a in report["attempts"] if a["column"] == "p8-loop-fts5"]
    assert [(a["attempt"], a["retry_of"]) for a in resumed] == [(2, "r-orig")]

    prior = [dict(prior[0], attempt=2)]
    report = _grid(conn, parent, arm_a, questions=[QUESTIONS[0]], prior_attempts=prior)
    assert "transport failure repeated on its retry" in report["halted"]


def test_an_unreadable_key_usage_halts_the_grid_and_an_unexpected_error_still_reports(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, settings, column):
        return _consult(conn, parent, question, column)

    def broken_usage():
        raise KeyError("data")

    report = _grid(conn, parent, arm_a, questions=[QUESTIONS[0]], slice_c_ids=frozenset({QUESTIONS[0]["id"]}),
                   key_usage=broken_usage)
    assert report["halted"].startswith("OpenRouter key usage unreadable")

    async def exploding(question, settings, column):
        raise RuntimeError("embedding coverage 0/605")

    report = _grid(conn, parent, exploding, questions=[QUESTIONS[0]])
    assert report["halted"].startswith("unexpected: RuntimeError") and "spend" in report


def test_the_report_carries_tokens_by_tier_and_usd(full_hub):  # noqa: F811
    """R9: the runner reports tokens (cheap, deep, embed) and USD from `run_step`."""
    conn, *_ = full_hub
    parent = _parent(conn)

    async def arm_a(question, settings, column):
        run_id = _consult(conn, parent, question, column)
        append_steps(conn, [RunStep(
            run_id=run_id, seq=9, node="retrieve.embed", tool="model.embed", args_hash="h", decision="allow",
            decide_version="p0.1", checks_applied="capability", tier="embed", prompt_tokens=7,
            completion_tokens=0, usd_actual=0.001, usd_notional=0.001,
        )])
        return run_id

    report = _grid(conn, parent, arm_a, questions=[QUESTIONS[0]])
    n = len(columns_for_question(slice_c=False))
    spend = report["spend"]
    assert spend["columns"]["p8-loop-dense"]["tokens"]["embed"] == {"prompt": 7, "completion": 0}
    assert spend["usd_actual"] == pytest.approx(0.001 * n)
    assert spend["usd_notional"] == pytest.approx(0.001 * n)


def test_the_runner_entry_point_requires_every_ceiling_and_path():
    """U1: `python -m eval.p8_run` has no default ceiling, env or hub path."""
    with pytest.raises(SystemExit):
        main([])
