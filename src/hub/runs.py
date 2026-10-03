"""Writing and reading the trace: one `run` row per run, one `run_step` per node and model call.

Short transactions, not one long-held write lock: a run row is inserted at the start, steps are
appended as they happen, and totals land at the end, so a crashed run leaves a `running` row rather
than nothing (docs/05-failure-and-recovery.md). `persist()` in write.py is the one place that holds a
transaction across many inserts.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime

from src.hub.models import RunStep, RunTotals

logger = logging.getLogger(__name__)


def start_run(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    kind: str,
    target: str,
    config_version: str,
    prompt_set_version: str,
    code_rev: str,
    retriever: str | None = None,
    rate_card: str | None = None,
    eval_arm: str | None = None,
    resumed_from: str | None = None,
    parent_run_id: str | None = None,
    consult_mode: str | None = None,
) -> None:
    """Open a run. The four version ids are required: a row without them is not comparable.

    `parent_run_id` is the run that opened this one (session -> consult, resume run -> spawned
    ingest), migration 008 (D106). `consult_mode` is set on production consults only (D213).
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO run (id, kind, target, started_at, status, config_version, prompt_set_version, "
            "code_rev, retriever, rate_card, eval_arm, resumed_from, parent_run_id, consult_mode) "
            "VALUES (?, ?, ?, ?, 'running', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                kind,
                target,
                datetime.now(UTC).isoformat(timespec="seconds"),
                config_version,
                prompt_set_version,
                code_rev,
                retriever,
                rate_card,
                eval_arm,
                resumed_from,
                parent_run_id,
                consult_mode,
            ),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def append_steps(conn: sqlite3.Connection, steps: Iterable[RunStep]) -> int:
    """Append trace rows. Returns how many were written."""
    rows = [
        (
            s.run_id, s.seq, s.node, s.tool, s.args_hash, s.worker_idx, s.decision, s.decide_version,
            s.checks_applied,
            s.tier, s.model, s.prompt_id, s.prompt_version, s.prompt_tokens, s.completion_tokens,
            int(s.usage_estimated), s.usd_actual, s.usd_notional, s.degraded_capability, s.latency_ms,
            s.error, datetime.now(UTC).isoformat(timespec="seconds"),
            s.args_json, s.result_refs, s.upstream,
        )
        for s in steps
    ]
    if not rows:
        return 0

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            "INSERT INTO run_step (run_id, seq, node, tool, args_hash, worker_idx, decision, decide_version, "
            "checks_applied, tier, model, prompt_id, prompt_version, prompt_tokens, completion_tokens, "
            "usage_estimated, usd_actual, usd_notional, degraded_capability, latency_ms, error, created_at, "
            "args_json, result_refs, upstream) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return len(rows)


def finish_run(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    status: str,
    totals: RunTotals,
    partial: bool,
    output_json: str | None = None,
    proposed: dict[str, int] | None = None,
) -> None:
    """Close a run with its totals. `usd_notional_unpriced` survives the round trip as its own
    column, because a NULL `usd_notional` is otherwise ambiguous with "not yet written".

    `proposed` is the per-kind count of rows the model offered, the reject rate's denominator
    (P0-D5). Absent, the columns stay 0, which reads as "this run counted nothing", not as "nothing
    was proposed" - an ingest always passes it.
    """
    offered = proposed or {}
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE run SET ended_at = ?, status = ?, steps = ?, "
            "cheap_prompt_tokens = ?, cheap_completion_tokens = ?, "
            "deep_prompt_tokens = ?, deep_completion_tokens = ?, "
            "usd_actual = ?, usd_notional = ?, usd_notional_unpriced = ?, "
            "degradation_rung = ?, partial = ?, output_json = ?, "
            "proposed_claims = ?, proposed_methods = ?, proposed_mentions = ? WHERE id = ?",
            (
                datetime.now(UTC).isoformat(timespec="seconds"),
                status,
                totals.steps,
                totals.cheap_prompt_tokens,
                totals.cheap_completion_tokens,
                totals.deep_prompt_tokens,
                totals.deep_completion_tokens,
                totals.usd_actual,
                totals.usd_notional,
                int(totals.usd_notional_unpriced),
                totals.degradation_rung,
                int(partial),
                output_json,
                offered.get("claim", 0),
                offered.get("method", 0),
                offered.get("mention", 0),
                run_id,
            ),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    logger.info("run %s finished: %s, %d steps", run_id, status, totals.steps)


def set_run_status(conn: sqlite3.Connection, run_id: str, status: str, *, expect: str | None = None) -> bool:
    """Move a run's status after `finish_run` (D117: `suspended -> approving -> completed |
    rejected`); totals and `output_json` stay as written. With `expect`, a compare-and-set: False
    when the row was not in that status, i.e. another process got there first."""
    sql, params = "UPDATE run SET status = ? WHERE id = ?", [status, run_id]
    if expect is not None:
        sql, params = sql + " AND status = ?", params + [expect]
    conn.execute("BEGIN IMMEDIATE")
    try:
        cursor = conn.execute(sql, params)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return cursor.rowcount == 1


def dump_issued_ids(issued_ids: Mapping[str, Collection[int | str]]) -> str:
    """`run.issued_ids` JSON (D131): sorted per kind (ints stay ints, `arxiv` ids are strings, D195),
    deterministic for the byte-stable test.
    The one shape both `serve` (every session kind) and `ask_hub` (D139) write
    through `set_issued_ids`."""
    return json.dumps({
        kind: sorted(i for i in ids if isinstance(i, int)) + sorted(i for i in ids if isinstance(i, str))
        for kind, ids in sorted(issued_ids.items())
    })


def set_issued_ids(conn: sqlite3.Connection, run_id: str, issued_ids: str) -> None:
    """Serialise the executor's issued-id set onto its run row (D131). Written only by the process
    that owns the executor, once at close: `serve` for a session (EOF or SIGTERM), `ask_hub` for a
    consult (D139). The model, the driver and the scorer never write this column, so a model-supplied id can only ever be checked against it, not enter it."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE run SET issued_ids = ? WHERE id = ?", (issued_ids, run_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def set_run_output(conn: sqlite3.Connection, run_id: str, output_json: str, *, expect_null: bool = True) -> bool:
    """Compare-and-set write of `output_json` for a run `finish_run` never touches: an arm B eval
    driver's post-hoc write after `serve` (and the session) has already exited (D132). Only ever
    targets a `kind='eval'` row so it can never collide with `finish_run`'s own write. Returns False
    when the row was not eligible (already written, wrong kind), i.e. this is not the one writer."""
    sql = "UPDATE run SET output_json = ? WHERE id = ? AND kind = 'eval'"
    params: list[object] = [output_json, run_id]
    if expect_null:
        sql += " AND output_json IS NULL"
    conn.execute("BEGIN IMMEDIATE")
    try:
        cursor = conn.execute(sql, params)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return cursor.rowcount == 1


def get_run(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM run WHERE id = ?", (run_id,)).fetchone()


def get_steps(conn: sqlite3.Connection, run_id: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM run_step WHERE run_id = ? ORDER BY seq", (run_id,)).fetchall()
