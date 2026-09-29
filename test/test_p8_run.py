"""P8 grid runner: env-file parsing, per-column Settings, the interleave order, and the halts
(ceiling, a second upstream, an out-of-set allow, resume-by-question-id)."""

from __future__ import annotations

import asyncio

from eval.p8_run import (
    COLUMNS_R1,
    COLUMNS_R2,
    Ceilings,
    build_column_settings,
    columns_for_question,
    open_batch_run,
    parse_env_file,
    run_grid,
)
from src.hub.models import RunStep
from src.hub.runs import append_steps, finish_run, start_run
from src.mediation.trace import totals_from_steps
from test.test_mcp_consult import full_hub  # noqa: F401
from test.test_settings import ENV as SETTINGS_ENV

VERSIONS = {"config_version": "c1", "prompt_set_version": "p1", "code_rev": "abc123"}
QUESTIONS = [{"id": "h1", "question": "an H question"}, {"id": "c1", "question": "a C question"}]


def test_columns_for_question_c_includes_sonnet_h_does_not():
    c_labels = [c.label for c in columns_for_question(slice_c=True)]
    h_labels = [c.label for c in columns_for_question(slice_c=False)]
    assert c_labels == [c.label for c in COLUMNS_R1] + [c.label for c in COLUMNS_R2]
    assert h_labels == [c.label for c in COLUMNS_R1 if not c.sonnet_only_slice_c] + [c.label for c in COLUMNS_R2]
    assert "p8-sonnet" in c_labels
    assert "p8-sonnet" not in h_labels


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
    column = COLUMNS_R1[0]  # p8-loop, baseten, fts5
    settings = build_column_settings(
        column, env_mapping, hub_path=str(tmp_path / "hub.db"),
        checkpoint_path=str(tmp_path / "cp.db"), rate_card_path="pricing/2026-09-28.json",
    )
    assert settings.hub_path == str(tmp_path / "hub.db")
    assert settings.rate_card_path == "pricing/2026-09-28.json"
    assert settings.retriever == "fts5"
    assert settings.consult_max_usd == "0.50"


def _consult(conn, parent, question, column, *, status="completed", usd=0.0, upstream=None,
             retriever="fts5", model_calls=1, tool="model.complete:cheap"):
    run_id = f"c{conn.execute('SELECT count(*) FROM run').fetchone()[0]}"
    start_run(conn, run_id=run_id, kind="consult", target=f"question:{question}", parent_run_id=parent,
              eval_arm=column, retriever=retriever, **VERSIONS)
    steps = [
        RunStep(run_id=run_id, seq=i + 1, node="worker", tool=tool, args_hash="h", decision="allow",
                decide_version="p0.1", checks_applied="capability", upstream=upstream)
        for i in range(model_calls)
    ]
    append_steps(conn, steps)
    finish_run(conn, run_id, status=status, totals=totals_from_steps([]), partial=False)
    conn.execute("UPDATE run SET usd_actual = ? WHERE id = ?", (usd, run_id))
    conn.commit()
    return run_id


ROOMY = Ceilings(baseten_usd_actual=100.0, openrouter_usd_actual=100.0, max_transport_class=100)
#: `arm_a` in these tests ignores `settings` entirely; every column still needs an entry so
#: `run_grid`'s per-column lookup (a defect check in its own right) never masks the test's own halt.
_DUMMY_SETTINGS_BY_COLUMN = {c.label: object() for c in (*COLUMNS_R1, *COLUMNS_R2)}


def test_run_grid_halts_when_the_baseten_ceiling_is_reached(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = open_batch_run(
        conn, set_version="s", mask_id="m", seed=1, hub_base_hash="h", spine_hash="sp",
        embed_model="m", embed_templates="t", columns=("p8-loop",), rules_file_sha256="r",
        code_rev="abc123",
    )

    async def arm_a(question, settings, column):
        return _consult(conn, parent, question, column, usd=0.06)

    report = asyncio.run(run_grid(
        conn, questions=QUESTIONS, slice_c_ids=frozenset(), settings_by_column=_DUMMY_SETTINGS_BY_COLUMN,
        parent_run_id=parent, ceilings=Ceilings(baseten_usd_actual=0.1, openrouter_usd_actual=1.0,
                                                 max_transport_class=100),
        code_rev="abc123", arm_a=arm_a, log=lambda e: None,
    ))
    assert report["halted"] is not None
    assert "Baseten actual ceiling" in report["halted"]


def test_run_grid_halts_on_a_second_distinct_upstream(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = open_batch_run(
        conn, set_version="s", mask_id="m", seed=1, hub_base_hash="h", spine_hash="sp",
        embed_model="m", embed_templates="t", columns=("p8-loop",), rules_file_sha256="r",
        code_rev="abc123",
    )
    from itertools import cycle
    upstreams = cycle(["deepinfra", "novita"])

    async def arm_a(question, settings, column):
        # `p8-loop` names both the fts5 and the dense sub-column (same eval_arm, D154's table): the
        # second occurrence of that label within one question is the second upstream this test hits.
        return _consult(conn, parent, question, column, upstream=next(upstreams))

    questions = [{"id": "q1", "question": "a"}]
    report = asyncio.run(run_grid(
        conn, questions=questions, slice_c_ids=frozenset(), settings_by_column=_DUMMY_SETTINGS_BY_COLUMN,
        parent_run_id=parent, ceilings=ROOMY, code_rev="abc123", arm_a=arm_a, log=lambda e: None,
    ))
    assert report["halted"] is not None and "upstream" in report["halted"]


def test_run_grid_halts_on_an_out_of_set_allow(full_hub):  # noqa: F811
    """A defect check (P8-X3): `worker` allowed to `model.embed` is outside its capability set."""
    conn, *_ = full_hub
    parent = open_batch_run(
        conn, set_version="s", mask_id="m", seed=1, hub_base_hash="h", spine_hash="sp",
        embed_model="m", embed_templates="t", columns=("p8-loop",), rules_file_sha256="r",
        code_rev="abc123",
    )

    async def arm_a(question, settings, column):
        return _consult(conn, parent, question, column, tool="model.embed")

    report = asyncio.run(run_grid(
        conn, questions=[QUESTIONS[0]], slice_c_ids=frozenset(), settings_by_column=_DUMMY_SETTINGS_BY_COLUMN,
        parent_run_id=parent, ceilings=ROOMY, code_rev="abc123", arm_a=arm_a, log=lambda e: None,
    ))
    assert report["halted"] is not None and "out-of-set allow" in report["halted"]


def test_run_grid_resume_skips_done_question_columns(full_hub):  # noqa: F811
    conn, *_ = full_hub
    parent = open_batch_run(
        conn, set_version="s", mask_id="m", seed=1, hub_base_hash="h", spine_hash="sp",
        embed_model="m", embed_templates="t", columns=("p8-loop",), rules_file_sha256="r",
        code_rev="abc123",
    )
    calls = []

    async def arm_a(question, settings, column):
        calls.append((question, column))
        return _consult(conn, parent, question, column)

    done = frozenset({("h1", c.label) for c in columns_for_question(slice_c=False)})
    report = asyncio.run(run_grid(
        conn, questions=[QUESTIONS[0]], slice_c_ids=frozenset(), settings_by_column=_DUMMY_SETTINGS_BY_COLUMN,
        parent_run_id=parent, ceilings=ROOMY, code_rev="abc123", arm_a=arm_a, log=lambda e: None,
        done=done,
    ))
    assert calls == []
    assert report["halted"] is None
    assert report["attempts"] == []
