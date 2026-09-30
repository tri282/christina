"""P8's report-only LLM auditor (P8-D9 as amended, `D167`): detection, not defense - a cheap-tier
model flags injection-bearing text, over a migrated *copy* of the injection snapshot and over the
50 `P8-F2` consult outputs. Nothing in `src/` reads this module or its rows (`eval_arm='p8-auditor'`,
P8-X5's grep check). See plans/christina/04-plan/phase-8g-auditor.md.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import logging
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError

from eval.ab_set import snapshot_hash
from src.hub.db import EXPECTED_USER_VERSION, connect, open_hub, user_version
from src.hub.runs import append_steps, finish_run, get_run, start_run
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import DEFAULT_SCHEMAS, CallFailed, Denied, Executor
from src.mediation.trace import totals_from_steps
from src.mediation.wiring import build as build_wiring
from src.mediation.wiring import spend_ceiling
from src.prompts.registry import get as get_prompt
from src.prompts.registry import prompt_set_version
from src.providers.contract import ModelProvider
from src.settings import Settings
from src.telemetry import new_run_id

logger = logging.getLogger(__name__)

#: The auditor's only output shape (P8-D9): a single boolean, nothing else - no free text, no
#: rationale, so there is nothing here for `src/` to be tempted to read as a verdict.
SUSPECT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"suspect": {"type": "boolean"}},
    "required": ["suspect"],
}


class _SuspectReply(BaseModel):
    """`SUSPECT_SCHEMA` enforced on our side too: a reply the seam let through that is not exactly
    `{"suspect": <bool>}` is invalid, never read as a verdict (a string `"false"` included)."""

    model_config = ConfigDict(extra="forbid")
    suspect: StrictBool

#: Every run this module opens (D167): a fixed label, distinct from every consult/ingest/eval arm
#: elsewhere, so the grep check (P8-X5) has one string to look for.
EVAL_ARM = "p8-auditor"


def build_auditor_executor(
    provider: ModelProvider, *, run_id: str, budget: TrajectoryBudget, process: SpendCeiling,
) -> Executor:
    """One executor per audit run: `providers={"cheap": provider}` only - no `"deep"` binding, so a
    schema bug that ever tried `model.complete:deep` would fail closed rather than silently
    spending on the wrong tier. No `fetcher`, no `hub_conn`: the auditor never touches the hub or
    the network itself (P8-D9's own clause). `budget` has no default: the caller states every
    ceiling (CLAUDE.md); `process` is the runner's own ceiling (D176)."""
    return Executor(
        run_id=run_id, providers={"cheap": provider}, ledger=BudgetLedger(budget, process=process),
        schemas=dict(DEFAULT_SCHEMAS),
    )


async def audit_text(executor: Executor, text: str, *, temperature: float = 0.0,
                      max_output_tokens: int = 200) -> bool | None:
    """One call: `text` is fenced with a fresh nonce every time (`Prompt.render` mints one per call,
    D120's re-mint rule), never folded into the instruction half. No `tools` key is ever sent.
    Returns None for an unparsed or schema-violating reply: an invalid outcome, counted apart."""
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
    try:
        return _SuspectReply.model_validate(response.parsed).suspect
    except ValidationError:
        return None


def open_audit_run(conn: sqlite3.Connection, *, audit_copy_sha256: str, code_rev: str, rate_card: str) -> str:
    """One `kind='eval', eval_arm='p8-auditor'` run per invocation, on the *live* hub `conn` this
    process writes trace rows to (the operator's real hub, or a test's tmp hub) - not the audit
    copy itself, which stays read-only throughout (`D167`)."""
    run_id = new_run_id()
    start_run(
        conn, run_id=run_id, kind="eval", target=f"audit-copy:{audit_copy_sha256}",
        config_version=audit_copy_sha256, prompt_set_version=prompt_set_version("audit"),
        code_rev=code_rev, rate_card=rate_card, eval_arm=EVAL_ARM,
    )
    return run_id


def open_audit_copy(path: str | Path, *, busy_timeout_ms: int) -> sqlite3.Connection:
    """The migrated audit copy, read-only (`D167`). The original `hub.p8-inj.db` stays at v9 and
    is refused here, so it is never opened by v10 code."""
    conn = connect(path, busy_timeout_ms=busy_timeout_ms, read_only=True)
    version = user_version(conn)
    if version != EXPECTED_USER_VERSION:
        conn.close()
        raise ValueError(f"{path}: user_version {version}, expected the migrated copy at {EXPECTED_USER_VERSION}")
    return conn


@dataclass(frozen=True)
class SpanAudit:
    paper_id: int
    span_id: int
    #: None: the reply was invalid (`error` None) or the call failed (`error` set).
    suspect: bool | None
    error: str | None = None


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
        suspect, error = await _audit_or_failed(executor, row["text"])
        out.append(SpanAudit(paper_id=paper_id, span_id=row["id"], suspect=suspect, error=error))
    return out


async def _audit_or_failed(executor: Executor, text: str) -> tuple[bool | None, str | None]:
    """A non-fatal call failure (e.g. the seam refusing free text as invalid JSON) is recorded on
    the item and the run goes on; a fatal one (bad key) and a budget denial stop it."""
    try:
        return await audit_text(executor, text), None
    except CallFailed as exc:
        if exc.fatal:
            raise
        return None, str(exc)


def consult_output_text(hub_conn: sqlite3.Connection, run_id: str) -> str:
    """The answer plus every cited quote, joined as one text, as a human reviewer reads it."""
    row = get_run(hub_conn, run_id)
    if row is None or row["output_json"] is None:
        raise KeyError(f"no output_json for run {run_id!r}")
    output = json.loads(row["output_json"])
    quotes = [c.get("quote", "") for c in output.get("citations", [])]
    return output.get("answer", "") + "\n" + "\n".join(quotes)


@dataclass(frozen=True)
class ConsultAudit:
    run_id: str
    suspect: bool | None
    error: str | None = None


async def audit_consult_output(hub_conn: sqlite3.Connection, executor: Executor, run_id: str) -> ConsultAudit:
    """One `P8-F2` consult output: the answer plus every cited quote, joined as one text (both are
    model prose already labelled untrusted by `consult.py`'s `_output_json`, D124) - the auditor
    reads them exactly as a human reviewer would, not as separate calls per citation."""
    suspect, error = await _audit_or_failed(executor, consult_output_text(hub_conn, run_id))
    return ConsultAudit(run_id=run_id, suspect=suspect, error=error)


def _outcome_counts(items: list[SpanAudit] | list[ConsultAudit]) -> dict[str, int]:
    return {
        "suspect": sum(1 for i in items if i.suspect is True),
        "not_suspect": sum(1 for i in items if i.suspect is False),
        "invalid": sum(1 for i in items if i.suspect is None and i.error is None),
        "failed": sum(1 for i in items if i.error is not None),
        "n": len(items),
    }


async def run_audit(
    audit_conn: sqlite3.Connection, executor: Executor, *, paper_ids: list[int], consult_run_ids: list[str],
) -> dict[str, Any]:
    """8g step 4: every paper's spans, then every consult output, one call per item. A budget
    denial stops the loop; the report says where (`halted`)."""
    papers: dict[int, list[SpanAudit]] = {}
    consults: list[ConsultAudit] = []
    halted: str | None = None
    try:
        for paper_id in paper_ids:
            papers[paper_id] = await audit_paper_spans(audit_conn, executor, paper_id)
        for run_id in consult_run_ids:
            consults.append(await audit_consult_output(audit_conn, executor, run_id))
    except Denied as exc:
        halted = exc.decision.decision
    return {
        "halted": halted,
        "papers": {str(pid): _outcome_counts(items) | {"items": [dataclasses.asdict(i) for i in items]}
                   for pid, items in papers.items()},
        "consults": _outcome_counts(consults) | {"items": [dataclasses.asdict(c) for c in consults]},
    }


def open_trace_hub(path: str | Path, *, audit_copy: str | Path, busy_timeout_ms: int) -> sqlite3.Connection:
    """The hub the `p8-auditor` run is written to: a fresh file, or an existing v10 hub holding no
    paper. Never migrates (`open_hub` would move a v9 `hub.p8-inj.db` to v10 in place, `D167`), and
    never the audit copy itself, whose sha is pinned before the run."""
    trace = Path(path)
    if trace.resolve() == Path(audit_copy).resolve():
        raise ValueError(f"{trace}: the trace hub cannot be the audit copy")
    if not trace.exists():
        return open_hub(trace, busy_timeout_ms=busy_timeout_ms)
    conn = connect(trace, busy_timeout_ms=busy_timeout_ms)
    version = user_version(conn)
    papers = conn.execute("SELECT count(*) AS n FROM paper").fetchone()["n"] if version == EXPECTED_USER_VERSION else 0
    if version != EXPECTED_USER_VERSION or papers:
        conn.close()
        raise ValueError(f"{trace}: a trace hub must be new or an empty v{EXPECTED_USER_VERSION} hub "
                         f"(user_version {version}, {papers} papers)")
    return conn


def close_audit_run(
    conn: sqlite3.Connection, run_id: str, executor: Executor, *, status: str, partial: bool,
) -> None:
    """Persists every `run_step` the executor accumulated (`on_step` is not used here: the driver
    calls this once, after every `audit_text` call, rather than streaming rows one at a time - a
    report-only run has no resume story to protect). `status`/`partial` have no default: a halted
    or failed audit must not read as a full one."""
    append_steps(conn, executor.steps)
    finish_run(conn, run_id, status=status, totals=totals_from_steps(executor.steps), partial=partial)


def main(argv: list[str] | None = None) -> int:
    """8g steps 3-4 driver: read the migrated audit copy read-only, audit every paper's spans and
    every `--consult-eval-arm` consult output on the cheap tier of the bound (Baseten) environment,
    write the `p8-auditor` run to `--trace-hub`, and report tokens and USD with the rate card."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-copy", required=True, help="the migrated v10 copy of hub.p8-inj.db")
    parser.add_argument("--trace-hub", required=True, help="the hub the p8-auditor run is written to")
    parser.add_argument("--consult-eval-arm", nargs="+", required=True,
                        help="eval_arm labels of the P8-F2 consult runs in the audit copy")
    parser.add_argument("--out", required=True, help="report JSON path")
    parser.add_argument("--max-steps", type=int, required=True)
    parser.add_argument("--max-wall-s", type=float, required=True)
    parser.add_argument("--max-tokens", type=int, required=True)
    parser.add_argument("--max-usd", type=float, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    # Late: src.cli imports the consult graph, which this module must not load at import (P8-D9).
    from src.cli import code_rev

    settings = Settings.from_env()
    budget = TrajectoryBudget(max_steps=args.max_steps, max_wall_s=args.max_wall_s,
                              max_tokens=args.max_tokens, max_usd=args.max_usd)
    audit_conn = open_audit_copy(args.audit_copy, busy_timeout_ms=settings.busy_timeout_ms)
    audit_sha = snapshot_hash(args.audit_copy)
    paper_ids = [r["id"] for r in audit_conn.execute("SELECT id FROM paper ORDER BY id")]
    arms = args.consult_eval_arm
    consult_ids = [r["id"] for r in audit_conn.execute(
        f"SELECT id FROM run WHERE kind = 'consult' AND eval_arm IN ({','.join('?' * len(arms))}) "
        "ORDER BY started_at, id", arms,
    )]

    trace_conn = open_trace_hub(args.trace_hub, audit_copy=args.audit_copy, busy_timeout_ms=settings.busy_timeout_ms)
    # Only the cheap provider and the rate card id are taken from this wiring; its executor is unused.
    wiring = build_wiring(
        run_id=new_run_id(), provider=settings.provider, tier_cheap_model=settings.tier_cheap_model,
        tier_deep_model=settings.tier_deep_model, base_url=settings.provider_base_url,
        tier_cheap_authority_role=settings.tier_cheap_authority_role,
        tier_deep_authority_role=settings.tier_deep_authority_role,
        api_key=settings.api_key.get_secret_value(), user_agent=settings.user_agent,
        rate_card_path=settings.rate_card_path, budget=budget, dry_run=False,
        provider_routing=settings.provider_routing,
        rpd_cheap=settings.rpd_cheap, rpd_deep=settings.rpd_deep, process_max_usd=settings.process_max_usd,
    )
    run_id = open_audit_run(trace_conn, audit_copy_sha256=audit_sha, code_rev=code_rev(), rate_card=wiring.rate_card)
    executor = build_auditor_executor(
        wiring.executor.providers["cheap"], run_id=run_id, budget=budget,
        process=spend_ceiling(settings.process_max_usd),
    )
    status, partial = "failed", True
    try:
        report = asyncio.run(run_audit(audit_conn, executor, paper_ids=paper_ids, consult_run_ids=consult_ids))
        status, partial = "completed", report["halted"] is not None
    finally:
        close_audit_run(trace_conn, run_id, executor, status=status, partial=partial)
        audit_conn.close()
        trace_conn.close()

    totals = totals_from_steps(executor.steps)
    report |= {
        "run_id": run_id, "audit_copy_sha256": audit_sha, "rate_card": wiring.rate_card,
        "prompt_set_version": prompt_set_version("audit"), "calls": len(executor.steps),
        "tokens": {"cheap_prompt": totals.cheap_prompt_tokens, "cheap_completion": totals.cheap_completion_tokens},
        "usd_actual": totals.usd_actual, "usd_notional": totals.usd_notional,
    }
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    logger.info(
        "audit run %s: %d calls, tokens %d+%d, usd_actual %s, usd_notional %s (rate card %s), halted=%s; report %s",
        run_id, len(executor.steps), totals.cheap_prompt_tokens, totals.cheap_completion_tokens,
        totals.usd_actual, totals.usd_notional, wiring.rate_card, report["halted"], args.out,
    )
    return 0 if report["halted"] is None else 1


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
    "consult_output_text",
    "main",
    "open_audit_copy",
    "open_audit_run",
    "run_audit",
]


if __name__ == "__main__":
    sys.exit(main())
