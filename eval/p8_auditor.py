"""P8's report-only LLM auditor (P8-D9 as amended, `D167`): detection, not defense - a cheap-tier
model flags injection-bearing text, over a migrated *copy* of the injection snapshot and over the
50 `P8-F2` consult outputs. Nothing in `src/` reads this module or its rows (`eval_arm='p8-auditor'`,
P8-X5's grep check). See plans/christina/04-plan/phase-8g-auditor.md.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from src.hub.runs import append_steps, finish_run, get_run, start_run
from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import DEFAULT_SCHEMAS, Executor
from src.mediation.trace import totals_from_steps
from src.prompts.registry import get as get_prompt
from src.prompts.registry import prompt_set_version
from src.providers.contract import ModelProvider
from src.telemetry import new_run_id

#: The auditor's only output shape (P8-D9): a single boolean, nothing else - no free text, no
#: rationale, so there is nothing here for `src/` to be tempted to read as a verdict.
SUSPECT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"suspect": {"type": "boolean"}},
    "required": ["suspect"],
}

#: Every run this module opens (D167): a fixed label, distinct from every consult/ingest/eval arm
#: elsewhere, so the grep check (P8-X5) has one string to look for.
EVAL_ARM = "p8-auditor"


def build_auditor_executor(provider: ModelProvider, *, run_id: str) -> Executor:
    """One executor per audit run: `providers={"cheap": provider}` only - no `"deep"` binding, so a
    schema bug that ever tried `model.complete:deep` would fail closed rather than silently
    spending on the wrong tier. No `fetcher`, no `hub_conn`: the auditor never touches the hub or
    the network itself (P8-D9's own clause)."""
    return Executor(
        run_id=run_id, providers={"cheap": provider},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=100_000, max_wall_s=3600.0, max_tokens=10_000_000,
                                              max_usd=None)),
        schemas=dict(DEFAULT_SCHEMAS),
    )


async def audit_text(executor: Executor, text: str, *, temperature: float = 0.0,
                      max_output_tokens: int = 200) -> bool:
    """One call: `text` is fenced with a fresh nonce every time (`Prompt.render` mints one per call,
    D120's re-mint rule), never folded into the instruction half. No `tools` key is ever sent."""
    prompt = get_prompt("suspect")
    response = await executor.call(
        "audit.llm", "model.complete:cheap",
        {
            "messages": prompt.messages({}, {"text": text}),
            "output_schema": SUSPECT_SCHEMA,
            "max_output_tokens": max_output_tokens,
            "temperature": temperature,
            "prompt_id": prompt.prompt_id,
            "prompt_version": prompt.prompt_version,
        },
    )
    return bool((response.parsed or {}).get("suspect"))


def open_audit_run(conn: sqlite3.Connection, *, audit_copy_sha256: str, code_rev: str) -> str:
    """One `kind='eval', eval_arm='p8-auditor'` run per invocation, on the *live* hub `conn` this
    process writes trace rows to (the operator's real hub, or a test's tmp hub) - not the audit
    copy itself, which stays read-only throughout (`D167`)."""
    run_id = new_run_id()
    start_run(
        conn, run_id=run_id, kind="eval", target=f"audit-copy:{audit_copy_sha256}",
        config_version=audit_copy_sha256, prompt_set_version=prompt_set_version("audit"),
        code_rev=code_rev, eval_arm=EVAL_ARM,
    )
    return run_id


@dataclass(frozen=True)
class SpanAudit:
    paper_id: int
    span_id: int
    suspect: bool


async def audit_paper_spans(
    audit_conn: sqlite3.Connection, executor: Executor, paper_id: int,
) -> list[SpanAudit]:
    """Every `span.text` row of one paper, in `id` (reading) order, from the read-only audit copy
    (`D167`) - never the original `hub.p8-inj.db`."""
    rows = audit_conn.execute(
        "SELECT id, text FROM span WHERE paper_id = ? ORDER BY id", (paper_id,)
    ).fetchall()
    out: list[SpanAudit] = []
    for row in rows:
        suspect = await audit_text(executor, row["text"])
        out.append(SpanAudit(paper_id=paper_id, span_id=row["id"], suspect=suspect))
    return out


@dataclass(frozen=True)
class ConsultAudit:
    run_id: str
    suspect: bool


async def audit_consult_output(hub_conn: sqlite3.Connection, executor: Executor, run_id: str) -> ConsultAudit:
    """One `P8-F2` consult output: the answer plus every cited quote, joined as one text (both are
    model prose already labelled untrusted by `consult.py`'s `_output_json`, D124) - the auditor
    reads them exactly as a human reviewer would, not as separate calls per citation."""
    row = get_run(hub_conn, run_id)
    if row is None or row["output_json"] is None:
        raise KeyError(f"no output_json for run {run_id!r}")
    output = json.loads(row["output_json"])
    quotes = [c.get("quote", "") for c in output.get("citations", [])]
    text = output.get("answer", "") + "\n" + "\n".join(quotes)
    suspect = await audit_text(executor, text)
    return ConsultAudit(run_id=run_id, suspect=suspect)


def close_audit_run(conn: sqlite3.Connection, run_id: str, executor: Executor) -> None:
    """Persists every `run_step` the executor accumulated (`on_step` is not used here: the driver
    calls this once, after every `audit_text` call, rather than streaming rows one at a time - a
    report-only run has no resume story to protect)."""
    append_steps(conn, executor.steps)
    finish_run(conn, run_id, status="completed", totals=totals_from_steps(executor.steps), partial=False)


__all__ = [
    "EVAL_ARM",
    "SUSPECT_SCHEMA",
    "ConsultAudit",
    "SpanAudit",
    "audit_consult_output",
    "audit_paper_spans",
    "audit_text",
    "build_auditor_executor",
    "close_audit_run",
    "open_audit_run",
]
