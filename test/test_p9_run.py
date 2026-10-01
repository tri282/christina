"""P9 grid runner (9j-a step 6, D210, D213, D216): columns, the 520-consult interleave, per-column
`Settings`, the parent's configuration record, halts and resume, and the dry run."""

from __future__ import annotations

import array
import ast
import asyncio
import json
from pathlib import Path

import pytest

from eval import p9_run
from eval.ab_run import _ro_spine
from eval.ab_set import load_set, snapshot_hash
from eval.p9_run import (
    COLUMNS,
    DEFINED,
    FOLLOW_UP,
    Ceilings,
    build_column_settings,
    close_batch_segment,
    column_record,
    estimate,
    hybrid_pair,
    open_batch_run,
    planned,
    r2,
    run_grid,
)
from src.hub.db import open_hub
from src.hub.embed import doc_template_for, missing_or_stale, upsert_embeddings
from src.hub.models import RunStep
from src.hub.runs import append_steps, finish_run, get_run, start_run
from src.hub.write import persist
from src.mcp import consult as mcp_consult
from src.mediation.executor import CallFailed
from src.mediation.trace import totals_from_steps
from test.test_mcp_consult import ScriptedProvider, _install_fake_wiring
from test.test_write import ingest_run, record

_ROOT = Path(__file__).resolve().parents[1]
EMBED_MODEL = "qwen/qwen3-embedding-8b"
FILLED_RULES = "## Hybrid tuning\n\n* `rrf_k`: 30\n* `hybrid_pool`: 10\n"


def _env(monkeypatch) -> dict[str, str]:
    monkeypatch.setenv("BASETEN_API_KEY", "fake-baseten")
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-openrouter")
    return p9_run.parse_env_file(_ROOT / "env.baseten.example.sh")


def _settings(column, env, tmp_path, **kw):
    return build_column_settings(
        column, env, hub_path=str(tmp_path / "hub.db"), checkpoint_path=str(tmp_path / "cp.db"),
        rate_card_path="pricing/2026-09-30.json", process_max_usd=kw.get("process_max_usd", 4.0),
        rrf_k=30, hybrid_pool=10,
    )


def make_base(tmp_path: Path, rows: list[dict]) -> tuple[Path, Path]:
    """A dev-tagged base with one embedded paper and a v2 set bound to it in-file."""
    base = tmp_path / "base.db"
    conn = open_hub(base, busy_timeout_ms=5_000, role="dev")
    persist(conn, record(), run_id=ingest_run(conn))
    template = doc_template_for(EMBED_MODEL)
    stale = missing_or_stale(conn, EMBED_MODEL, template)
    upsert_embeddings(conn, EMBED_MODEL, template, stale, [array.array("f", [1.0, 0.0, 0.0]) for _ in stale])
    conn.commit()
    conn.close()
    set_path = tmp_path / "set.json"
    set_path.write_text(json.dumps({
        "hub_base_sha256": snapshot_hash(base), "spine_hash": _ro_spine(base), "rows": rows,
    }), encoding="utf-8")
    return base, set_path


def row(qid: str, sl: str, family: str = "single_paper") -> dict:
    sha = ["a" * 64] if family != "not_in_hub" else []
    return {"id": qid, "question": f"question {qid}", "family": family, "expected_papers": [1] if sha else [],
            "expected_findings": [], "author": "t", "minutes": None, "expected_paper_sha256": sha, "slice": sl}


# --- columns and plan --------------------------------------------------------------------------

def test_four_default_columns_and_only_the_raised_one_at_240k_360s():
    assert [c.label for c in COLUMNS] == ["p9-plan-dense", "p9-plan-hybrid", "p9-loop-fts5", "p9-loop-hybrid-raised"]
    assert [(c.plan_driven, c.retriever) for c in COLUMNS] == [
        (True, "dense"), (True, "hybrid"), (False, "fts5"), (False, "hybrid")]
    assert {c.label: (c.max_tokens, c.max_wall_s) for c in COLUMNS if c.max_tokens != 120_000} == {
        "p9-loop-hybrid-raised": (240_000, 360.0)}
    assert all(c.max_wall_s == 180.0 for c in COLUMNS if c.max_tokens == 120_000)


def test_the_d216_follow_up_is_defined_but_not_a_default_column():
    assert FOLLOW_UP not in COLUMNS
    assert DEFINED["p9-loop-fts5-raised"] == FOLLOW_UP
    assert (FOLLOW_UP.plan_driven, FOLLOW_UP.retriever, FOLLOW_UP.max_tokens, FOLLOW_UP.max_wall_s) == (
        False, "fts5", 240_000, 360.0)


def test_the_frozen_set_plans_520_consults_and_650_with_the_follow_up():
    qset = load_set(_ROOT / "eval" / "questions-p9.json")
    plan = planned(list(qset.questions), COLUMNS)
    assert len(plan) == 520
    assert not any(c.label.startswith("p9-loop-fts5-raised") for _q, c in plan)
    assert len(planned(list(qset.questions), (*COLUMNS, FOLLOW_UP))) == 650
    assert estimate(plan)["consults"] == 520


def test_interleave_order_r1_columns_then_r2_on_g_and_r1_only_on_r():
    plan = planned([row("g1", "G"), row("r1", "R")], COLUMNS)
    labels = [c.label for c in COLUMNS]
    assert [(q["id"], c.label) for q, c in plan] == (
        [("g1", lb) for lb in labels] + [("g1", f"{lb}-r2") for lb in labels] + [("r1", lb) for lb in labels]
    )


def test_the_smoke_shape_is_r1_only():
    plan = planned([row("g1", "G"), row("g2", "G")], COLUMNS, r1_only=True)
    assert len(plan) == 8 and not any(c.label.endswith("-r2") for _q, c in plan)


def test_hybrid_pair_refuses_the_unfilled_rules_file_and_reads_a_filled_one():
    with pytest.raises(ValueError, match="not done"):
        hybrid_pair("* `rrf_k`: (empty until 9j step 9)\n* `hybrid_pool`: (empty until 9j step 9)\n")
    assert hybrid_pair(FILLED_RULES) == (30, 10)
    assert hybrid_pair("* `rrf_k`: **10** (run note)\n* `hybrid_pool`: **10** (tie-break)\n") == (10, 10)
    assert hybrid_pair((_ROOT / "eval" / "p9_rules.md").read_text(encoding="utf-8")) == (10, 10)


def test_the_runner_never_reads_modes():
    """D213: graph, retriever and ceilings are keywords and per-column env, never `MODES`."""
    tree = ast.parse((_ROOT / "eval" / "p9_run.py").read_text(encoding="utf-8"))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert "MODES" not in names
    assert "src.mcp.consult" not in {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}


# --- per-column Settings and the configuration record -------------------------------------------

def test_per_column_settings_carry_retriever_ceilings_and_the_runner_values(tmp_path, monkeypatch):
    env = _env(monkeypatch)
    by = {c.label: _settings(c, env, tmp_path) for c in (*COLUMNS, FOLLOW_UP)}
    for c in (*COLUMNS, FOLLOW_UP):
        s = by[c.label]
        assert (s.retriever, s.consult_max_tokens, s.consult_max_wall_s) == (c.retriever, c.max_tokens, c.max_wall_s)
        assert (s.consult_max_steps, s.consult_max_usd, s.hub_role) == (72, "0.05", "dev")
        assert (s.rpd_cheap, s.rpd_deep, s.process_max_usd) == (10_000, 10_000, 4.0)
        assert (s.rrf_k, s.hybrid_pool) == ((30, 10) if c.retriever == "hybrid" else (None, None))
        assert s.rate_card_path == "pricing/2026-09-30.json"
    assert by["p9-loop-fts5"].embed_model is None


def test_column_record_names_the_bound_retriever_and_the_ask_hub_config_version(tmp_path, monkeypatch):
    env = _env(monkeypatch)
    hybrid = _settings(COLUMNS[1], env, tmp_path)
    rec = column_record(COLUMNS[1], hybrid)
    assert rec["retriever_name"] == f"hybrid:rrf:k=30:pool=10:fts5+vec:{EMBED_MODEL}"
    assert rec["config_version"] == hybrid.config_version("consult", plan_driven=True, retriever="hybrid")
    assert (rec["rrf_k"], rec["hybrid_pool"], rec["consult_max_tokens"], rec["consult_max_wall_s"]) == (30, 10, 120_000, 180.0)
    assert column_record(COLUMNS[0], _settings(COLUMNS[0], env, tmp_path))["retriever_name"] == (
        f"vec:{EMBED_MODEL}:claim+method+prose")


def test_parent_carries_the_stamps_and_appends_wall_segments(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5_000, role="dev")
    stamps = {"set_version": "s", "hub_base_sha256": "h", "column_config": {"p9-loop-fts5": {"eval_arm": "p9-loop-fts5"}}}
    parent = open_batch_run(conn, stamps=stamps, code_rev="abc")
    close_batch_segment(conn, parent, "2026-10-01T00:00:00+00:00", "2026-10-01T01:00:00+00:00")
    row_ = get_run(conn, parent)
    assert row_["eval_arm"] == "p9-batch"
    out = json.loads(row_["output_json"])
    assert out["column_config"] == stamps["column_config"]
    assert out["batch_wall"] == [["2026-10-01T00:00:00+00:00", "2026-10-01T01:00:00+00:00"]]
    conn.close()


# --- run_grid over the real ask_hub path (fake wiring, stub graph) ------------------------------

@pytest.fixture
def grid(tmp_path, monkeypatch):
    base, _set_path = make_base(tmp_path, [row("g1", "G")])
    conn = open_hub(base, busy_timeout_ms=5_000, role="dev")
    env = _env(monkeypatch)
    from src.consult.state import ConsultResult

    async def stub(question, executor, **kwargs):
        return ConsultResult(rung="GAP", question=question)

    monkeypatch.setattr(mcp_consult, "run_consult", stub)
    _install_fake_wiring(monkeypatch, cheap=ScriptedProvider([]), deep=ScriptedProvider([]))
    parent = open_batch_run(conn, stamps={"set_version": "s", "hub_base_sha256": "h"}, code_rev="abc")
    yield conn, env, parent
    conn.close()


def test_every_grid_row_has_eval_arm_set_consult_mode_null_and_its_column_retriever(grid, tmp_path):
    conn, env, parent = grid
    columns = (*COLUMNS, FOLLOW_UP)
    settings = {c.label: _settings(c, env, tmp_path) for c in (*columns, *(r2(c) for c in columns))}

    async def arm(question, s, column):
        return await p9_run.run_question(conn, question=question, settings=s, parent_run_id=parent, code_rev="abc",
                                         plan_driven=column.plan_driven, retriever=column.retriever,
                                         eval_arm=column.label)

    plan = planned([row("g1", "G")], columns)
    report = asyncio.run(run_grid(conn, plan=plan, settings_by_column=settings, parent_run_id=parent,
                                  ceilings=Ceilings(0, 3), arm=arm, log=lambda e: None, prior_attempts=[]))
    assert report["halted"] is None and len(report["attempts"]) == 10
    assert all(a["wall_s"] is not None for a in report["attempts"])
    rows = conn.execute("SELECT eval_arm, consult_mode, retriever, config_version FROM run WHERE kind = 'consult'").fetchall()
    assert len(rows) == 10
    for r in rows:
        column = DEFINED[r["eval_arm"].removesuffix("-r2")]
        rec = column_record(column, settings[r["eval_arm"]])
        assert r["consult_mode"] is None
        assert (r["retriever"], r["config_version"]) == (rec["retriever_name"], rec["config_version"])


def _consult(conn, parent, question, label, *, status="completed", decision="allow", tool="model.complete:cheap",
             node="worker", calls=1):
    run_id = f"c{conn.execute('SELECT count(*) FROM run').fetchone()[0]}"
    start_run(conn, run_id=run_id, kind="consult", target=p9_run.question_target(question), parent_run_id=parent,
              eval_arm=label, retriever="fts5", config_version="c", prompt_set_version="p", code_rev="abc")
    append_steps(conn, [RunStep(run_id=run_id, seq=i + 1, node=node, tool=tool, args_hash="h", decision=decision,
                                decide_version="p3.2", checks_applied="capability") for i in range(calls)])
    finish_run(conn, run_id, status=status, totals=totals_from_steps([]), partial=False)
    return run_id


def _run(conn, parent, arm, *, prior=(), max_transport=10, log=None):
    plan = planned([row("g1", "G")], COLUMNS)
    settings = {c.label: None for _q, c in plan}
    return asyncio.run(run_grid(conn, plan=plan, settings_by_column=settings, parent_run_id=parent,  # type: ignore[arg-type]
                                ceilings=Ceilings(max_transport, 3), arm=arm, log=log or (lambda e: None),
                                prior_attempts=list(prior)))


def test_a_process_usd_trip_halts_the_grid(grid):
    conn, _, parent = grid

    async def arm(question, settings, column):
        return _consult(conn, parent, question, column.label, decision="deny:budget:process_usd")

    report = _run(conn, parent, arm)
    assert "process spend ceiling" in report["halted"]
    assert len(report["attempts"]) == 1


def test_an_out_of_set_allow_halts_the_grid(grid):
    conn, _, parent = grid

    async def arm(question, settings, column):
        return _consult(conn, parent, question, column.label, tool="model.embed")

    assert "out-of-set allow" in _run(conn, parent, arm)["halted"]


def test_a_transport_failure_retries_once_then_halts_on_the_repeat(grid):
    conn, _, parent = grid

    async def arm(question, settings, column):
        _consult(conn, parent, question, column.label, status="failed", calls=0, tool="search_hub")
        raise CallFailed("transport")

    report = _run(conn, parent, arm)
    assert "repeated on its retry" in report["halted"]
    assert [a["attempt"] for a in report["attempts"]] == [1, 2]


def test_no_consult_row_halts(grid):
    conn, _, parent = grid

    async def arm(question, settings, column):
        raise CallFailed("model_unavailable: keyless")

    assert "no consult run" in _run(conn, parent, arm)["halted"]


def test_resume_skips_done_pairs_and_keeps_the_interleave(grid):
    conn, _, parent = grid
    seen: list[str] = []
    log: list[dict] = []

    async def arm(question, settings, column):
        seen.append(column.label)
        return _consult(conn, parent, question, column.label)

    first = _run(conn, parent, arm, log=log.append)
    assert first["halted"] is None and len(seen) == 8
    seen.clear()
    prior = log[:3]
    _run(conn, parent, arm, prior=prior)
    assert seen == [c.label for _q, c in planned([row("g1", "G")], COLUMNS)][3:]


# --- main: dry run and refusals -----------------------------------------------------------------

def _argv(tmp_path, base, set_path, rules, *extra):
    return ["--set", str(set_path), "--rules", str(rules), "--base", str(base), "--work", str(tmp_path / "work.db"),
            "--checkpoints", str(tmp_path / "cp.db"), "--rate-card", "pricing/2026-09-30.json",
            "--env", str(_ROOT / "env.baseten.example.sh"), "--out", str(tmp_path / "out"), "--max-transport", "3", "--max-unavailable", "3",
            *extra]


def test_dry_run_writes_the_plan_stamps_and_estimate_and_touches_no_hub(tmp_path, monkeypatch):
    _env(monkeypatch)
    base, set_path = make_base(tmp_path, [row("g1", "G"), row("r1", "R"), row("n1", "G", "not_in_hub")])
    rules = tmp_path / "rules.md"
    rules.write_text(FILLED_RULES, encoding="utf-8")
    assert p9_run.main(_argv(tmp_path, base, set_path, rules, "--dry-run")) == 0
    dry = json.loads((tmp_path / "out" / "dry-run.json").read_text(encoding="utf-8"))
    assert len(dry["planned"]) == 2 * 8 + 4
    stamps = dry["stamps"]
    assert stamps["rules_file_sha256"] == snapshot_hash(rules)
    assert stamps["hub_base_sha256"] == snapshot_hash(base)
    assert stamps["rpd"] == {"cheap": 10_000, "deep": 10_000, "embed": 2000}
    assert stamps["process_max_usd"] == dry["process_max_usd_recommended"] == round(1.25 * stamps["estimate"]["usd"], 4)
    assert set(stamps["column_config"]) == {c.label for c in COLUMNS} | {f"{c.label}-r2" for c in COLUMNS}
    assert not (tmp_path / "work.db").exists()


def test_main_refuses_unfilled_rules_and_a_live_run_without_a_process_ceiling(tmp_path, monkeypatch):
    _env(monkeypatch)
    base, set_path = make_base(tmp_path, [row("g1", "G")])
    unfilled = tmp_path / "unfilled.md"
    unfilled.write_text("* `rrf_k`: (empty until 9j step 9)\n", encoding="utf-8")
    assert p9_run.main(_argv(tmp_path, base, set_path, unfilled, "--dry-run")) == 2
    rules = tmp_path / "rules.md"
    rules.write_text(FILLED_RULES, encoding="utf-8")
    assert p9_run.main(_argv(tmp_path, base, set_path, rules)) == 2
    assert not (tmp_path / "work.db").exists()


def test_main_refuses_a_set_bound_to_another_base(tmp_path, monkeypatch):
    _env(monkeypatch)
    base, set_path = make_base(tmp_path, [row("g1", "G")])
    data = json.loads(set_path.read_text(encoding="utf-8"))
    set_path.write_text(json.dumps(data | {"hub_base_sha256": "0" * 64}), encoding="utf-8")
    rules = tmp_path / "rules.md"
    rules.write_text(FILLED_RULES, encoding="utf-8")
    assert p9_run.main(_argv(tmp_path, base, set_path, rules, "--dry-run")) == 2


def test_ctrl_c_records_the_session_segment_and_exits_for_resume(tmp_path, monkeypatch):
    _env(monkeypatch)
    base, set_path = make_base(tmp_path, [row("g1", "G")])
    rules = tmp_path / "rules.md"
    rules.write_text(FILLED_RULES, encoding="utf-8")
    monkeypatch.setattr(p9_run, "openrouter_key_usage", lambda *_a, **_k: 1.0)

    async def interrupted(*_a, **_k):
        raise KeyboardInterrupt

    monkeypatch.setattr(p9_run, "run_grid", interrupted)
    assert p9_run.main(_argv(tmp_path, base, set_path, rules, "--process-max-usd", "1")) == 130
    parent = json.loads((tmp_path / "out" / "parent.json").read_text(encoding="utf-8"))["parent_run_id"]
    conn = open_hub(tmp_path / "work.db", busy_timeout_ms=5_000, role="dev")
    assert len(json.loads(get_run(conn, parent)["output_json"])["batch_wall"]) == 1
    conn.close()


def test_resume_after_an_interrupt_before_any_finished_consult(tmp_path, monkeypatch):
    _env(monkeypatch)
    base, set_path = make_base(tmp_path, [row("g1", "G")])
    rules = tmp_path / "rules.md"
    rules.write_text(FILLED_RULES, encoding="utf-8")
    monkeypatch.setattr(p9_run, "openrouter_key_usage", lambda *_a, **_k: 1.0)
    seen: list[list] = []

    async def interrupted(*_a, **_k):
        raise KeyboardInterrupt

    async def finishes(*_a, prior_attempts, **_k):
        seen.append(prior_attempts)
        return {"attempts": [], "halted": None, "spend": {"usd_actual": 0.0, "usd_notional": 0.0, "columns": {}}}

    monkeypatch.setattr(p9_run, "run_grid", interrupted)
    assert p9_run.main(_argv(tmp_path, base, set_path, rules, "--process-max-usd", "1")) == 130
    assert not (tmp_path / "out" / "attempts.jsonl").exists()
    monkeypatch.setattr(p9_run, "run_grid", finishes)
    assert p9_run.main(_argv(tmp_path, base, set_path, rules, "--process-max-usd", "1", "--resume")) == 0
    assert seen == [[]]


def test_consecutive_model_unavailable_consults_halt_the_grid(grid):
    """A provider or TLS outage fails every call; it is a halt, not a column of model failures."""
    conn, _, parent = grid

    async def arm(question, settings, column):
        _consult(conn, parent, question, column.label, status="failed")
        raise p9_run.CallFailed("model_unavailable: no model call succeeded")

    report = _run(conn, parent, arm)
    assert "3 consecutive consults with no model call succeeding" in report["halted"]
    assert len(report["attempts"]) == 3
