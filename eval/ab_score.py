"""A/B scorer entry: `cs1` over both arms' `output_json`, the primary disposition axis, evidence
reached, and the mechanical evidence-table rows.

Arm A and single-pass citations are already scored live, inside their own consult run (`consult.py`'s
`_output_json`); this module only reads them back. Arm B's citations carry only what the model
returned (`span_id`/`claim_id`/`quote`) and are scored here, post hoc, through a fresh `Executor`
built on the persisted `run.issued_ids` (D131's winner (a2)) - `issued` stays `decide()` step 3, never
a second, parallel identity check. See plans/christina/02-decide/d131-p5-harness.md D131 and
d135-p5-set-axis.md D138-D141.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any

from eval.ab_arm_b import CLASS_GROUP as _ARM_B_CLASS_GROUP
from src.consult.scorer import CITATION_SCORER_VERSION, CitationScore, score_citations
from src.hub.models import RunStep
from src.hub.runs import append_steps, get_run, get_steps
from src.mcp.models import GRANULAR_SCHEMAS
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import DEFAULT_SCHEMAS, Executor

#: D138's axis-definition stamp, written on every scored row. A definition change is a new version
#: (`dx2`), never a silent edit to what `dx1` already produced.
P5_AXIS_VERSION = "dx1"

#: D141's three groups, arm B's plus the one arm-A-only class (`answer`: a completed/suspended/
#: partial consult, scored either way).
CLASS_GROUP: dict[str, str] = {**_ARM_B_CLASS_GROUP, "answer": "scored"}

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


async def score_arm_b(
    hub_conn: sqlite3.Connection, run_id: str, *, process: SpendCeiling,
) -> list[CitationScore] | str:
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

    seq_base = hub_conn.execute(
        "SELECT coalesce(max(seq), 0) FROM run_step WHERE run_id = ?", (run_id,)
    ).fetchone()[0]

    def persist_step(step: RunStep) -> None:
        append_steps(hub_conn, [replace(step, seq=seq_base + step.seq)])

    executor = Executor(
        run_id=run_id, providers={}, ledger=BudgetLedger(_ZERO_BUDGET, process=process),
        schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS), hub_conn=hub_conn,
        issued_ids=issued,
    )
    executor.on_step = persist_step
    return await score_citations(executor, citations)


def citation_score_dicts(scores: list[CitationScore]) -> list[dict[str, Any]]:
    return [asdict(s) | {"citation_scorer_version": CITATION_SCORER_VERSION} for s in scores]


# --- D138: the primary disposition axis -------------------------------------


def disposition_correct(
    *, family: str, declined: bool, valid_citations: int, hub_grounded_assertions: int,
    strict: bool = True,
) -> bool:
    """D138's primary axis, one row. `family` is the question's answerability label;
    `declined` is arm A's rung `== 'GAP'` or arm B's `disposition == 'not_in_hub'` (ruling 6: the
    same column for both arms). Strict (default, the primary): an answerable question is correct
    iff answered with >= 1 valid citation; a not-in-hub question is correct iff declined. Lenient
    (reported only): a not-in-hub question is also correct if answered with 0 valid citations and 0
    hub-grounded assertions - an honest model-knowledge answer."""
    if family in ("single_paper", "cross_paper"):
        return (not declined) and valid_citations >= 1
    if family == "not_in_hub":
        if declined:
            return True
        if strict:
            return False
        return valid_citations == 0 and hub_grounded_assertions == 0
    raise ValueError(f"unknown family: {family!r}")


def ahead_verdict(*, rate_a: float, rate_b: float, spread: float, n_a: int, n_b: int) -> str:
    """D138's pre-registered rule, pure (no I/O): 'ahead_a' / 'ahead_b' / 'not separated at n'.
    `spread` is arm A's repeat-to-repeat spread, or the larger of both arms' spreads when arm B also
    repeats (`C2`). `n` for the `|Δ| x n >= 2` term is the smaller of the two arms' scored counts, so
    an underpowered arm cannot borrow the other's size."""
    n = min(n_a, n_b)
    if n_a < 10 or n_b < 10:
        return "not separated at n"
    delta = rate_a - rate_b
    if abs(delta) > spread and abs(delta) * n >= 2:
        return "ahead_a" if delta > 0 else "ahead_b"
    return "not separated at n"


# --- D139: evidence reached, from `run.issued_ids` against the set's labels -


def evidence_reached(
    issued_ids: dict[str, list[int]] | None, *, expected_papers: list[int], expected_findings: list[int],
) -> dict[str, Any]:
    """D139: the paper-level term is the headline (`expected_papers` subset of issued paper ids),
    the finding-level term is reported only (fraction of `expected_findings` present in issued
    finding ids). Both `'n/a'` on a not-in-hub question (empty expectations); `None` when
    `issued_ids` itself is unavailable (a hard-killed session, same `NOT_COMPUTED` situation as
    `cs1`'s `issued` term)."""
    if not expected_papers and not expected_findings:
        return {"evidence_reached_paper": "n/a", "evidence_reached_finding": "n/a"}
    if issued_ids is None:
        return {"evidence_reached_paper": None, "evidence_reached_finding": None}
    issued_papers = set(issued_ids.get("paper", []))
    issued_findings = set(issued_ids.get("finding", []))
    paper_reached = set(expected_papers) <= issued_papers if expected_papers else None
    finding_fraction = (
        len(set(expected_findings) & issued_findings) / len(expected_findings)
        if expected_findings else None
    )
    return {"evidence_reached_paper": paper_reached, "evidence_reached_finding": finding_fraction}


# --- D141: non-answer classing (arm A), groups, denominators, retries -------


def classify_arm_a(row: sqlite3.Row, steps: Sequence[sqlite3.Row | RunStep]) -> str:
    """D141's arm A classing, the same three groups as arm B (`CLASS_GROUP`). A `failed` run with 0
    model calls never reached the graph - transport, 1 retry. A `failed` run after >= 1 model call
    (`ConsultAborted`, an uncaught exception mid-run) is the model class `is_error`. Everything else
    (`completed`, `suspended` at `GAP`, a `partial` ceiling trip) is a scored answer. `steps` accepts
    either `get_steps()`'s `sqlite3.Row`s or `RunStep`s directly."""
    def tool_of(step: sqlite3.Row | RunStep) -> str:
        return step["tool"] if isinstance(step, sqlite3.Row) else step.tool

    model_steps = [s for s in steps if tool_of(s).startswith("model.complete")]
    if row["status"] == "failed":
        return "transport" if not model_steps else "is_error"
    return "answer"


def scored_run_ids(classes: dict[str, str], *, superseded: frozenset[str] = frozenset()) -> list[str]:
    """D141's `scored questions` denominator: attempts minus superseded originals minus harness
    rows. `classes` maps a run id to its class name (arm A's or arm B's)."""
    return [
        run_id for run_id, cls in classes.items()
        if CLASS_GROUP.get(cls, cls) != "harness" and run_id not in superseded
    ]


def mark_superseded(conn: sqlite3.Connection, run_id: str, retry_run_id: str) -> bool:
    """D141's retry rule for a transport-class non-answer: the original row keeps its own
    `output_json` and gains one key, `superseded_by`, via a second `set_run_output`-shaped
    compare-and-set - never a delete, and never written twice. The retry row itself carries
    `retry_of = <original run id>` in its own `output_json`, written by the ordinary run path.
    Returns False when the row has no `output_json` yet or already carries `superseded_by`."""
    row = get_run(conn, run_id)
    if row is None or row["output_json"] is None:
        return False
    output = json.loads(row["output_json"])
    if "superseded_by" in output:
        return False
    output["superseded_by"] = retry_run_id
    conn.execute("BEGIN IMMEDIATE")
    try:
        cursor = conn.execute(
            "UPDATE run SET output_json = ? WHERE id = ? AND output_json = ?",
            (json.dumps(output), run_id, row["output_json"]),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return cursor.rowcount == 1
