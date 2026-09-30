"""A/B headline runner: the frozen set, one working copy of the frozen base hub, every column
interleaved per question (A r1, single-pass, B, A r2), fail-closed ceilings and hub integrity checks.
See plans/christina/02-decide/d135-p5-set-axis.md (D136, D137, D141).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eval.ab_arm_a import open_batch_run, run_question
from eval.ab_arm_b import CLASS_GROUP, ArmBTuple, run_session
from eval.ab_score import classify_arm_a, mark_superseded
from eval.ab_set import assert_base_hash, load_set, snapshot_hash, spine_hash
from src.cli import code_rev
from src.hub.db import open_hub
from src.hub.runs import get_steps
from src.mediation.executor import CallFailed
from src.settings import Settings
from src.telemetry import new_run_id

logger = logging.getLogger(__name__)

#: Per-question column order: arm A's two repeats bracket the other columns so a drift in the
#: provider over the run shows up as repeat spread, not as an arm difference.
COLUMNS = ("A1", "single_pass", "B", "A2")


@dataclass(frozen=True)
class Ceilings:
    """Every bound required, none defaulted (CLAUDE.md: no defaults on a shared budget primitive)."""

    project_usd: float
    arm_b_sessions: int
    arm_b_notional_usd: float


class Halt(Exception):
    """A ceiling trip or a harness-class outcome: the batch stops for an operator read (D141)."""


def question_target(question: str) -> str:
    """The same target formula `ask_hub` stamps, so arm A and arm B rows join on it (D132)."""
    return "question:" + hashlib.sha256(question.encode("utf-8")).hexdigest()[:16]


def _ro_spine(path: Path) -> str:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return spine_hash(conn)
    finally:
        conn.close()


def _backup(src: Path, dst: Path) -> None:
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    dest = sqlite3.connect(dst)
    with dest:
        source.backup(dest)
    source.close()
    dest.close()


def project_spend(conn: sqlite3.Connection, parent_run_id: str) -> float:
    """Actual USD of every consult this batch opened; arm B is notional and never counted here."""
    row = conn.execute(
        "SELECT coalesce(sum(usd_actual), 0) FROM run WHERE kind = 'consult' AND parent_run_id = ?",
        (parent_run_id,),
    ).fetchone()
    return float(row[0])


def latest_consult(conn: sqlite3.Connection, parent_run_id: str, target: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM run WHERE kind = 'consult' AND parent_run_id = ? AND target = ? "
        "ORDER BY started_at DESC, rowid DESC LIMIT 1",
        (parent_run_id, target),
    ).fetchone()


ArmAFn = Callable[[str, bool], Awaitable[str]]
ArmBFn = Callable[[str, str, str], dict[str, Any]]


async def run_batch(
    conn: sqlite3.Connection,
    *,
    questions: list[dict[str, Any]],
    parent_run_id: str,
    arm_a: ArmAFn,
    arm_b: ArmBFn,
    ceilings: Ceilings,
    log: Callable[[dict[str, Any]], None],
    prior_attempts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The loop. `arm_a(question, single_pass)` returns the consult run id or raises; `arm_b(question,
    run_id, target)` returns the arm B `output_json`. Transport-class outcomes get one retry that
    supersedes the original; harness-class outcomes halt (D141).

    `prior_attempts` resumes a halted batch on the same working copy: a (question, column) pair
    whose last attempt was not transport or harness class is done and skipped; any other pair runs
    again and its new row supersedes the last prior one."""
    last: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in prior_attempts or []:
        last[(entry["qid"], entry["column"])] = entry
    done = {
        pair for pair, entry in last.items()
        if CLASS_GROUP.get(entry["class"]) not in ("transport", "harness") and entry["class"] != "no_row"
    }
    arm_b_sessions = 0
    arm_b_notional = 0.0
    attempts: list[dict[str, Any]] = []

    def record(entry: dict[str, Any]) -> None:
        attempts.append(entry)
        log(entry)

    async def one_arm_a(q: dict[str, Any], column: str) -> None:
        single = column == "single_pass"
        target = question_target(q["question"])
        prior = last.get((q["id"], column))
        original: str | None = prior["run_id"] if prior else None
        for attempt in (1, 2):
            if project_spend(conn, parent_run_id) >= ceilings.project_usd:
                raise Halt(f"project ceiling ${ceilings.project_usd} reached before {q['id']} {column}")
            error = None
            run_id: str | None
            try:
                run_id = await arm_a(q["question"], single)
            except CallFailed as exc:  # the consult row is the record; the reason is logged beside it
                error = str(exc)
                row = latest_consult(conn, parent_run_id, target)
                run_id = row["id"] if row is not None else None
            cls = "no_row"
            if run_id is not None:
                row = conn.execute("SELECT * FROM run WHERE id = ?", (run_id,)).fetchone()
                cls = classify_arm_a(row, get_steps(conn, run_id))
            record({"qid": q["id"], "column": column, "attempt": attempt, "run_id": run_id,
                    "class": cls, "error": error, "retry_of": original})
            if cls == "no_row":
                raise Halt(f"{q['id']} {column}: ask_hub failed before opening a consult run: {error}")
            if CLASS_GROUP.get(cls) == "transport" and attempt == 2:
                raise Halt(f"{q['id']} {column}: transport failure repeated on its retry, not transient")
            if CLASS_GROUP.get(cls) != "transport":
                return
            # A failed consult has no output_json to carry `superseded_by`; the attempt log's
            # `retry_of` is the supersession record for arm A.
            original = run_id

    def one_arm_b(q: dict[str, Any]) -> None:
        nonlocal arm_b_sessions, arm_b_notional
        target = question_target(q["question"])
        prior = last.get((q["id"], "B"))
        original: str | None = prior["run_id"] if prior else None
        for attempt in (1, 2):
            if arm_b_sessions >= ceilings.arm_b_sessions:
                raise Halt(f"arm B session ceiling {ceilings.arm_b_sessions} reached before {q['id']}")
            if arm_b_notional >= ceilings.arm_b_notional_usd:
                raise Halt(f"arm B notional ceiling ${ceilings.arm_b_notional_usd} reached before {q['id']}")
            run_id = new_run_id()
            out = arm_b(q["question"], run_id, target)
            arm_b_sessions += 1
            arm_b_notional += (out.get("arm_b") or {}).get("usd_notional") or 0.0
            cls = out.get("output_absent_reason") or "answer"
            if original is not None:
                mark_superseded(conn, original, run_id)
            record({"qid": q["id"], "column": "B", "attempt": attempt, "run_id": run_id, "class": cls,
                    "retry_of": original})
            group = CLASS_GROUP.get(cls)
            if group == "harness":
                raise Halt(f"{q['id']} B: harness-class outcome {cls}")
            if group == "transport" and attempt == 2:
                raise Halt(f"{q['id']} B: transport-class {cls} repeated on its retry, not transient")
            if group != "transport":
                return
            original = run_id

    halted = None
    try:
        for q in questions:
            for column in COLUMNS:
                if (q["id"], column) in done:
                    continue
                if column == "B":
                    one_arm_b(q)  # blocking by design: one writer on the working copy at a time
                else:
                    await one_arm_a(q, column)
    except Halt as exc:
        halted = str(exc)
        logger.error("batch halted: %s", halted)
    return {
        "attempts": attempts, "halted": halted, "arm_b_sessions": arm_b_sessions,
        "arm_b_notional_usd": arm_b_notional, "project_usd_actual": project_spend(conn, parent_run_id),
    }


def _claude_version(binary: str) -> str:
    out = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True, timeout=30)
    return out.stdout.split()[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--mask-id", required=True)
    parser.add_argument("--base", required=True, help="the frozen read-only base hub")
    parser.add_argument("--base-hash", required=True)
    parser.add_argument("--work", required=True, help="a new working copy; must not exist")
    parser.add_argument("--checkpoints", required=True)
    parser.add_argument("--out", required=True, help="attempt log (JSONL) and final report directory")
    parser.add_argument("--project-usd", type=float, required=True)
    parser.add_argument("--arm-b-sessions", type=int, required=True)
    parser.add_argument("--arm-b-notional-usd", type=float, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", required=True)
    parser.add_argument("--claude-version", required=True)
    parser.add_argument("--max-turns", type=int, required=True)
    parser.add_argument("--wall-s", type=float, required=True)
    parser.add_argument("--first-turn-ceiling", type=int, required=True)
    parser.add_argument("--only", nargs="*", help="question ids to run (a rehearsal), default all")
    parser.add_argument("--resume", action="store_true",
                        help="continue a halted batch: reuse --work, its parent run and --out's attempt log")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    base, work, out_dir = Path(args.base), Path(args.work), Path(args.out)
    assert_base_hash(base, args.base_hash)
    if work.exists() != args.resume:
        logger.error("%s: a new batch needs a fresh working copy, a resumed one its own (D136)", work)
        return 2
    claude = shutil.which("claude")
    if claude is None or _claude_version(claude) != args.claude_version:
        logger.error("claude binary missing or not version %s", args.claude_version)
        return 2
    qset = load_set(args.set)
    questions = [q for q in qset.questions if not args.only or q["id"] in args.only]

    base_spine = _ro_spine(base)
    if not args.resume:
        _backup(base, work)
    if _ro_spine(work) != base_spine:
        logger.error("working copy spine differs from base")
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)

    os.environ["CHRISTINA_HUB_PATH"] = str(work)
    os.environ["CHRISTINA_HUB_ROLE"] = "dev"
    os.environ["CHRISTINA_CHECKPOINT_PATH"] = args.checkpoints
    settings = Settings.from_env()
    rev = code_rev()
    busy_ms = int(os.environ["CHRISTINA_BUSY_TIMEOUT_MS"])
    conn = open_hub(work, busy_timeout_ms=busy_ms, role="dev")
    conn.row_factory = sqlite3.Row
    tup = ArmBTuple(
        claude_binary=claude, model=args.model, effort=args.effort,
        retriever_limit=int(os.environ["CHRISTINA_RETRIEVER_LIMIT"]),
        first_turn_context_ceiling=args.first_turn_ceiling, claude_version=args.claude_version,
        max_turns=args.max_turns, wall_s=args.wall_s,
    )
    log_path = out_dir / "attempts.jsonl"
    prior: list[dict[str, Any]] = []
    if args.resume:
        prior = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
        parent = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))["parent_run_id"]
    else:
        parent = open_batch_run(
            conn, set_version=qset.set_version, mask_id=args.mask_id, seed=args.seed,
            hub_base_hash=args.base_hash, claude_version=args.claude_version, model=args.model, code_rev=rev,
        )
    python = os.path.abspath(".venv/bin/python")  # not resolve(): the venv symlink leads out of the venv
    repo_root = os.getcwd()

    async def arm_a(question: str, single_pass: bool) -> str:
        return await run_question(conn, question=question, settings=settings, parent_run_id=parent,
                                  code_rev=rev, single_pass=single_pass)

    def arm_b(question: str, run_id: str, target: str) -> dict[str, Any]:
        scratch = out_dir / "armb" / run_id
        scratch.mkdir(parents=True, exist_ok=True)
        return run_session(conn, tup=tup, question=question, run_id=run_id, target=target,
                           parent_run_id=parent, hub_path=str(work.resolve()), busy_timeout_ms=busy_ms,
                           scratch_dir=str(scratch), python_executable=python, repo_root=repo_root)

    def log(entry: dict[str, Any]) -> None:
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    report = asyncio.run(run_batch(
        conn, questions=questions, parent_run_id=parent, arm_a=arm_a, arm_b=arm_b,
        ceilings=Ceilings(args.project_usd, args.arm_b_sessions, args.arm_b_notional_usd), log=log,
        prior_attempts=prior,
    ))
    conn.close()
    report |= {
        "parent_run_id": parent, "set_version": qset.set_version, "mask_id": args.mask_id,
        "hub_base_hash": args.base_hash, "arm_b_config_version": tup.config_version(), "code_rev": rev,
        "base_hash_after_equal": snapshot_hash(base) == args.base_hash,
        "spine_after_equal": _ro_spine(work) == base_spine,
    }
    report_path = out_dir / ("report-resume.json" if args.resume else "report.json")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    logger.info("report written to %s", report_path)
    return 0 if report["halted"] is None and report["spine_after_equal"] else 1


if __name__ == "__main__":
    sys.exit(main())
