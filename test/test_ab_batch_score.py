"""D146: `eval.ab_batch_score` is a promotion of `score_b4.py`, no logic change - these two cases
are the behaviours the promotion is gated on (`P7-F7`, reproduction against `scores.json`)."""

from __future__ import annotations

import asyncio
import json

from eval.ab_batch_score import main
from src.hub.runs import start_run
from test.test_ab_score import VERSIONS
from test.test_mcp_consult import full_hub  # noqa: F401

QUESTION = {"id": "sp-01", "family": "single_paper", "expected_papers": [], "expected_findings": []}
QUESTION_2 = {"id": "sp-02", "family": "single_paper", "expected_papers": [], "expected_findings": []}


def _write_set(tmp_path, questions=(QUESTION,)):
    path = tmp_path / "questions.json"
    path.write_text(json.dumps(list(questions)))
    return path


def test_last_attempt_per_qid_column_wins(tmp_path, full_hub):  # noqa: F811
    conn, *_ = full_hub
    for run_id, arm in [("r-old", "B"), ("r-new", "B"), ("r-a1", "A1"), ("r-a2", "A2")]:
        start_run(conn, run_id=run_id, kind="eval", target="question:sp-01", eval_arm=arm, **VERSIONS)
        conn.commit()
        conn.execute(
            "UPDATE run SET status = 'timeout', ended_at = started_at, issued_ids = '{}' WHERE id = ?",
            (run_id,),
        )
        conn.commit()

    attempts = tmp_path / "attempts.jsonl"
    attempts.write_text(
        "\n".join(
            json.dumps(a) for a in [
                {"qid": "sp-01", "column": "B", "run_id": "r-old", "class": "timeout"},
                {"qid": "sp-01", "column": "B", "run_id": "r-new", "class": "timeout"},
                {"qid": "sp-01", "column": "A1", "run_id": "r-a1", "class": "timeout"},
                {"qid": "sp-01", "column": "A2", "run_id": "r-a2", "class": "timeout"},
            ]
        )
    )
    conn.commit()

    out = tmp_path / "scores.json"
    asyncio.run(
        main(work=tmp_path / "hub.db", attempts_path=attempts, set_path=_write_set(tmp_path), out=out,
             process_max_usd=0.25)
    )

    rows = json.loads(out.read_text())["rows"]
    b_rows = [r for r in rows if r["column"] == "B"]
    assert [r["run_id"] for r in b_rows] == ["r-new"]


def test_non_scored_class_carries_scored_false(tmp_path, full_hub):  # noqa: F811
    conn, *_ = full_hub
    for run_id, arm in [
        ("r-declined", "A1"), ("r-a1-2", "A1"), ("r-a2", "A2"), ("r-a2-2", "A2"), ("r-b", "B"), ("r-b-2", "B"),
    ]:
        start_run(conn, run_id=run_id, kind="eval", target="question:sp-01", eval_arm=arm, **VERSIONS)
        conn.commit()
        conn.execute(
            "UPDATE run SET status = 'completed', ended_at = started_at, issued_ids = '{}' WHERE id = ?",
            (run_id,),
        )
        conn.commit()

    attempts = tmp_path / "attempts.jsonl"
    attempts.write_text(
        "\n".join(
            json.dumps(a) for a in [
                {"qid": "sp-01", "column": "A1", "run_id": "r-declined", "class": "declined"},
                {"qid": "sp-02", "column": "A1", "run_id": "r-a1-2", "class": "timeout"},
                {"qid": "sp-01", "column": "A2", "run_id": "r-a2", "class": "timeout"},
                {"qid": "sp-02", "column": "A2", "run_id": "r-a2-2", "class": "timeout"},
                {"qid": "sp-01", "column": "B", "run_id": "r-b", "class": "timeout"},
                {"qid": "sp-02", "column": "B", "run_id": "r-b-2", "class": "timeout"},
            ]
        )
    )
    out = tmp_path / "scores.json"
    asyncio.run(
        main(
            work=tmp_path / "hub.db", attempts_path=attempts,
            set_path=_write_set(tmp_path, (QUESTION, QUESTION_2)), out=out, process_max_usd=0.25,
        )
    )

    rows = json.loads(out.read_text())["rows"]
    a1_row = next(r for r in rows if r["column"] == "A1")
    assert a1_row == {
        "qid": "sp-01", "family": "single_paper", "column": "A1", "class": "declined",
        "run_id": "r-declined", "steps": a1_row["steps"], "cheap_tokens": a1_row["cheap_tokens"],
        "deep_tokens": a1_row["deep_tokens"], "external_tokens": a1_row["external_tokens"],
        "usd_notional": a1_row["usd_notional"], "usd_actual": a1_row["usd_actual"],
        "wall_s": a1_row["wall_s"], "scored": False,
    }
