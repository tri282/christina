"""A/B scorer entry: `cs1` over both arms' `output_json`, plus the mechanical evidence-table rows.

Arm A and single-pass citations are already scored live, inside their own consult run (`consult.py`'s
`_output_json`); this module only reads them back. Arm B's citations carry only what the model
returned (`span_id`/`claim_id`/`quote`) and are scored here, post hoc, through a fresh `Executor`
built on the persisted `run.issued_ids` (D131's winner (a2)) - `issued` stays `decide()` step 3, never
a second, parallel identity check. See plans/christina/02-decide/d131-p5-harness.md D131.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from src.consult.scorer import CITATION_SCORER_VERSION, CitationScore, score_citations
from src.hub.models import RunStep
from src.hub.runs import append_steps, get_run, get_steps
from src.mcp.models import GRANULAR_SCHEMAS
from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import DEFAULT_SCHEMAS, Executor

#: D100/D131's shape: a scorer session leases nothing, so its honest ceiling is zero on every axis.
_ZERO_BUDGET = TrajectoryBudget(max_steps=0, max_wall_s=0.0, max_tokens=0, max_usd=0.0)

#: A citation is "not computed" rather than a silent two-term `valid` when its issued set is
#: unavailable (D131 residual: a hard-killed `serve` leaves `issued_ids NULL`).
NOT_COMPUTED = "not_computed"


@dataclass(frozen=True)
class MechanicalRow:
    """The non-judge evidence-table rows read straight off `run`/`run_step`, for
    one run. `steps` excludes `node='score'` in both arms: the scorer's own post-hoc calls are
    not part of "steps per task" for either arm."""

    run_id: str
    steps: int
    cheap_tokens: int
    deep_tokens: int
    usd_notional: float | None
    usd_notional_unpriced: bool
    wall_clock_s: float | None
    #: Arm B only: Claude Code's session tokens (all buckets), never pooled with the tier columns (O7).
    external_tokens: int | None = None


def mechanical_row(conn: sqlite3.Connection, run_id: str) -> MechanicalRow:
    row = get_run(conn, run_id)
    if row is None:
        raise KeyError(f"no run {run_id!r}")
    steps = [s for s in get_steps(conn, run_id) if s["node"] != "score"]
    cheap_tokens = sum((s["prompt_tokens"] or 0) + (s["completion_tokens"] or 0) for s in steps if s["tier"] == "cheap")
    deep_tokens = sum((s["prompt_tokens"] or 0) + (s["completion_tokens"] or 0) for s in steps if s["tier"] == "deep")
    priced = [s for s in steps if s["prompt_tokens"] is not None or s["completion_tokens"] is not None]
    unpriced = any(s["usd_notional"] is None for s in priced)
    usd_notional = None if unpriced else float(sum(s["usd_notional"] or 0.0 for s in priced))
    external_tokens = None
    if row["eval_arm"] == "B":
        # Arm B's model calls never pass through the executor: its run_step rows carry 0 tokens and
        # its cost lives in output_json.arm_b (D133 revision). A 0.0 here would read as a real zero.
        arm_b = (json.loads(row["output_json"]) if row["output_json"] else {}).get("arm_b") or {}
        usd_notional = arm_b.get("usd_notional")
        unpriced = usd_notional is None
        usage = arm_b.get("usage") or {}
        external_tokens = sum(
            int(usage.get(k, 0))
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        ) if usage else None
    wall_clock_s = None
    if row["started_at"] and row["ended_at"]:
        started = datetime.fromisoformat(row["started_at"])
        ended = datetime.fromisoformat(row["ended_at"])
        wall_clock_s = (ended - started).total_seconds()
    return MechanicalRow(
        run_id=run_id, steps=len(steps), cheap_tokens=cheap_tokens, deep_tokens=deep_tokens,
        usd_notional=usd_notional, usd_notional_unpriced=unpriced, wall_clock_s=wall_clock_s,
        external_tokens=external_tokens,
    )


def _citations_from_output(output: dict[str, Any]) -> list[dict[str, Any]]:
    return output.get("citations", [])


def score_arm_a_or_single_pass(output: dict[str, Any]) -> list[CitationScore]:
    """Arm A / single-pass citations are already scored inline by `consult.py` (`cs1` at run time);
    this reads the six terms back rather than recomputing them a second way."""
    return [
        CitationScore(
            resolves=c["resolves"], issued=c["issued"], quote_locates=c["quote_locates"],
            quote_floor=c["quote_floor"], valid=c["valid"], invalid_reason=c["invalid_reason"],
        )
        for c in _citations_from_output(output)
    ]


async def score_arm_b(hub_conn: sqlite3.Connection, run_id: str) -> list[CitationScore] | str:
    """Rebuilds the arm B run's issued set from `run.issued_ids` and scores its citations through a
    fresh `Executor` on the (already-open) snapshot connection, exactly D131's winner: `on_step`
    appends the scorer's own rows onto the arm B run (seq continues after `serve`'s), so `score` rows
    are attributable and excludable (`mechanical_row` above). Returns `NOT_COMPUTED` - never a
    silent two-term `valid` - when `issued_ids` is NULL (a hard-killed session, D131 residual)."""
    row = get_run(hub_conn, run_id)
    if row is None:
        raise KeyError(f"no run {run_id!r}")
    if row["issued_ids"] is None:
        return NOT_COMPUTED
    issued = {kind: set(ids) for kind, ids in json.loads(row["issued_ids"]).items()}
    output = json.loads(row["output_json"]) if row["output_json"] else {}
    citations = _citations_from_output(output)

    def persist_step(step: RunStep) -> None:
        append_steps(hub_conn, [step])

    executor = Executor(
        run_id=run_id, providers={}, ledger=BudgetLedger(_ZERO_BUDGET),
        schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS), hub_conn=hub_conn,
        issued_ids=issued,
    )
    executor.on_step = persist_step
    return await score_citations(executor, citations)


def citation_score_dicts(scores: list[CitationScore]) -> list[dict[str, Any]]:
    return [asdict(s) | {"citation_scorer_version": CITATION_SCORER_VERSION} for s in scores]
