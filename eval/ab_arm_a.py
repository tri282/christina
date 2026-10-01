"""A/B eval arm A driver: in-process `ask_hub` calls, sequential, under one `kind='eval',
eval_arm='p5-batch'` parent run per invocation (D132 amendment A2). See
plans/christina/02-decide/d131-p5-harness.md.

Arm A itself makes real, budgeted model calls through `ask_hub` exactly as a session would; this
module adds no model access of its own; a `[RUN - needs approval]` batch is the caller's concern
(the paid runs), not this module's.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from src.hub.runs import finish_run, start_run
from src.mcp.consult import ConsultDeps, ask_hub
from src.mediation.trace import totals_from_steps
from src.settings import Settings
from src.telemetry import new_run_id


def open_batch_run(
    conn: sqlite3.Connection,
    *,
    set_version: str,
    mask_id: str,
    seed: int,
    hub_base_hash: str,
    claude_version: str,
    model: str,
    code_rev: str,
) -> str:
    """One `kind='eval', eval_arm='p5-batch'` run per invocation; every arg is required, no default,
    since a missing one would silently under-stamp the batch (CLAUDE.md's no-default-on-a-shared-
    primitive rule, applied to the batch's own identity rather than a budget). Its `output_json`
    carries the shared inputs (set version, mask id, seed, hub base hash) until G5 gives
    them columns (D132 residual)."""
    run_id = new_run_id()
    output_json = json.dumps(
        {
            "set_version": set_version, "mask_id": mask_id, "seed": seed,
            "hub_base_hash": hub_base_hash, "claude_version": claude_version, "model": model,
        }
    )
    start_run(
        conn, run_id=run_id, kind="eval", target=f"p5:{set_version}", config_version=set_version,
        prompt_set_version="n/a", code_rev=code_rev, eval_arm="p5-batch",
    )
    finish_run(conn, run_id, status="completed", totals=totals_from_steps([]), partial=False,
               output_json=output_json)
    return run_id


async def run_question(
    conn: sqlite3.Connection,
    *,
    question: str,
    settings: Settings,
    parent_run_id: str,
    code_rev: str,
    single_pass: bool = False,
    plan_driven: bool = False,
    retriever: str | None = None,
    eval_arm: str | None = None,
) -> str:
    """One `ask_hub` call, `eval_arm='A'` unless `single_pass`/`plan_driven` (each keeps its own
    existing label, D130 ruling 7) or `eval_arm` names one explicitly (P8-F16's `p8-*` columns,
    added for 8f; P5's own call sites pass neither `plan_driven` nor `eval_arm`, so their labels are
    unchanged). `retriever` is P9's per-column keyword (D213), passed through to `ask_hub`. Returns
    the consult run's own id (`result["trace"]["run_id"]`, `consult.py`)."""
    deps = ConsultDeps(settings=settings, missing=[], conn=conn, session_run_id=parent_run_id,
                        code_rev=code_rev)
    label = eval_arm if eval_arm is not None else (
        None if single_pass or plan_driven else "A"
    )
    result: dict[str, Any] = await ask_hub(
        {"question": question}, deps, single_pass=single_pass, plan_driven=plan_driven, retriever=retriever,
        eval_arm=label,
    )
    return result["trace"]["run_id"]


async def run_batch(
    conn: sqlite3.Connection,
    *,
    questions: list[dict[str, Any]],
    settings: Settings,
    code_rev: str,
    set_version: str,
    mask_id: str,
    seed: int,
    hub_base_hash: str,
    claude_version: str,
    model: str,
    single_pass: bool = False,
) -> dict[str, str]:
    """Sequential: question in, run_id out, `{question_id: consult_run_id}`.
    A single-pass column is the same driver with `single_pass=True` (G6)."""
    parent_run_id = open_batch_run(
        conn, set_version=set_version, mask_id=mask_id, seed=seed, hub_base_hash=hub_base_hash,
        claude_version=claude_version, model=model, code_rev=code_rev,
    )
    run_ids: dict[str, str] = {}
    for q in questions:
        run_ids[q["id"]] = await run_question(
            conn, question=q["question"], settings=settings, parent_run_id=parent_run_id,
            code_rev=code_rev, single_pass=single_pass,
        )
    return run_ids
