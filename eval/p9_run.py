"""P9 grid runner: four default columns plus the D216 follow-up column, interleaved per question on
one work copy of `hub.p9-base.db` (D210, D213, D215, D216). See
plans/christina/04-plan/phase-9j-modes-hybrid.md (9j-a step 6).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sqlite3
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eval.ab_arm_a import run_question
from eval.ab_arm_b import CLASS_GROUP
from eval.ab_run import Halt, _backup, _ro_spine, question_target
from eval.ab_score import mark_superseded
from eval.ab_set import assert_set_base, load_set, refuse_main, snapshot_hash
from eval.p8_run import (
    _column_upstreams,
    _out_of_set_allows,
    classify,
    done_from_attempts,
    openrouter_key_usage,
    parse_env_file,
    spend_summary,
)
from src.cli import code_rev
from src.hub.db import open_hub
from src.hub.embed import TEMPLATES
from src.hub.retriever import dense_name, hybrid_name
from src.hub.runs import finish_run, get_run, get_steps, set_run_output, start_run
from src.mediation.executor import CallFailed
from src.mediation.trace import totals_from_steps
from src.settings import EMBED_FIELDS, Settings
from src.telemetry import new_run_id

logger = logging.getLogger(__name__)

BATCH_ARM = "p9-batch"
#: C21: steps and `max_usd` are shared by every column; only tokens and wall differ.
MAX_STEPS = 72
MAX_USD = "0.05"
#: Operator input 3: the runner's rpd per Baseten scope.
RUNNER_RPD = 10_000


@dataclass(frozen=True)
class Column:
    """One grid column. `label` is the stamped `run.eval_arm`; graph, retriever and the two
    ceilings that differ per column are passed as keywords and per-column env, never via `MODES`."""

    label: str
    plan_driven: bool
    retriever: str
    max_tokens: int
    max_wall_s: float


#: D210's four columns, in per-question order.
COLUMNS: tuple[Column, ...] = (
    Column("p9-plan-dense", True, "dense", 120_000, 180.0),
    Column("p9-plan-hybrid", True, "hybrid", 120_000, 180.0),
    Column("p9-loop-fts5", False, "fts5", 120_000, 180.0),
    Column("p9-loop-hybrid-raised", False, "hybrid", 240_000, 360.0),
)
#: D216's follow-up column: defined at the grid `code_rev`, run only when selected (index Q2).
FOLLOW_UP = Column("p9-loop-fts5-raised", False, "fts5", 240_000, 360.0)
DEFINED: dict[str, Column] = {c.label: c for c in (*COLUMNS, FOLLOW_UP)}

#: Per-consult priors the dry-run estimate is computed from: D215's table, `[read from source]` /
#: `[estimate]` there; the follow-up row is D215's upper bound (9M tokens, $1.6 over 130).
PRIORS: dict[str, tuple[int, float]] = {
    "p9-plan-dense": (9_200, 0.0018),
    "p9-plan-hybrid": (9_500, 0.0020),
    "p9-loop-fts5": (49_000, 0.0073),
    "p9-loop-hybrid-raised": (70_000, 0.0125),
    "p9-loop-fts5-raised": (69_231, 0.0123),
}


def r2(column: Column) -> Column:
    return replace(column, label=f"{column.label}-r2")


def base_label(label: str) -> str:
    return label.removesuffix("-r2")


def planned(
    questions: list[dict[str, Any]], columns: tuple[Column, ...], *, r1_only: bool = False,
) -> list[tuple[dict[str, Any], Column]]:
    """The interleave order (P8's rule): per question, every r1 column, then every r2 column on a G
    row; R rows run r1 only. `r1_only` is the 9k smoke's shape (2 G questions x 4 columns)."""
    out: list[tuple[dict[str, Any], Column]] = []
    for q in questions:
        out += [(q, c) for c in columns]
        if q["slice"] == "G" and not r1_only:
            out += [(q, r2(c)) for c in columns]
    return out


_RULE_VALUE = re.compile(r"^\* `(rrf_k|hybrid_pool)`: \*{0,2}(\d+)\*{0,2}(?:[ \t].*)?$", re.MULTILINE)


def hybrid_pair(rules_text: str) -> tuple[int, int]:
    """The one frozen `rrf_k`/`hybrid_pool` pair from `p9_rules.md` "Hybrid tuning" (D210 (iii)).
    Refuses an unfilled section: no hybrid column runs before the second rules write."""
    values = dict(_RULE_VALUE.findall(rules_text))
    if set(values) != {"rrf_k", "hybrid_pool"}:
        raise ValueError("rules file has no filled rrf_k / hybrid_pool (9j-a step 7 not done)")
    return int(values["rrf_k"]), int(values["hybrid_pool"])


def build_column_settings(
    column: Column, env: dict[str, str], *, hub_path: str, checkpoint_path: str, rate_card_path: str,
    process_max_usd: float, rrf_k: int, hybrid_pool: int,
) -> Settings:
    """One `Settings` per column: the env file plus the column's retriever and ceilings, role `dev`,
    the runner's rpd and process ceiling; hybrid columns carry the frozen pair."""
    e = dict(env) | {
        "CHRISTINA_RETRIEVER": column.retriever,
        "CHRISTINA_HUB_PATH": hub_path,
        "CHRISTINA_HUB_ROLE": "dev",
        "CHRISTINA_CHECKPOINT_PATH": checkpoint_path,
        "CHRISTINA_RATE_CARD_PATH": rate_card_path,
        "CHRISTINA_CONSULT_MAX_STEPS": str(MAX_STEPS),
        "CHRISTINA_CONSULT_MAX_USD": MAX_USD,
        "CHRISTINA_CONSULT_MAX_TOKENS": str(column.max_tokens),
        "CHRISTINA_CONSULT_MAX_WALL_S": str(column.max_wall_s),
        "CHRISTINA_RPD_CHEAP": str(RUNNER_RPD),
        "CHRISTINA_RPD_DEEP": str(RUNNER_RPD),
        "CHRISTINA_PROCESS_MAX_USD": str(process_max_usd),
    }
    if column.retriever == "hybrid":
        e |= {"CHRISTINA_RRF_K": str(rrf_k), "CHRISTINA_HYBRID_POOL": str(hybrid_pool)}
    elif column.retriever == "fts5":
        # `from_env` reads present optional fields (D211); an fts5 column stays as the grid measured it.
        e = {k: v for k, v in e.items() if k.removeprefix("CHRISTINA_").lower() not in EMBED_FIELDS}
    return Settings.from_env(e)


def column_record(column: Column, settings: Settings) -> dict[str, Any]:
    """The per-column configuration record the batch parent carries (9j-b's equality test reads it)."""
    if column.retriever == "fts5":
        name = "fts5"
    else:
        assert settings.embed_model is not None
        name = dense_name(settings.embed_model)
        if column.retriever == "hybrid":
            assert settings.rrf_k is not None and settings.hybrid_pool is not None
            name = hybrid_name(settings.rrf_k, settings.hybrid_pool, settings.embed_model)
    return {
        "eval_arm": column.label, "plan_driven": column.plan_driven, "retriever": column.retriever,
        "retriever_name": name, "rrf_k": settings.rrf_k, "hybrid_pool": settings.hybrid_pool,
        "consult_max_steps": settings.consult_max_steps, "consult_max_wall_s": settings.consult_max_wall_s,
        "consult_max_tokens": settings.consult_max_tokens, "consult_max_usd": settings.consult_max_usd,
        "config_version": settings.config_version(
            "consult", **({"plan_driven": True} if column.plan_driven else {}), retriever=column.retriever,
        ),
    }


def estimate(plan: list[tuple[dict[str, Any], Column]]) -> dict[str, Any]:
    """Tokens first, USD derived, from `PRIORS` (`[estimate]`, D215)."""
    by_column: dict[str, dict[str, Any]] = {}
    for _q, c in plan:
        tokens, usd = PRIORS[base_label(c.label)]
        cell = by_column.setdefault(base_label(c.label), {"consults": 0, "tokens": 0, "usd": 0.0})
        cell["consults"] += 1
        cell["tokens"] += tokens
        cell["usd"] += usd
    return {
        "consults": len(plan), "tokens": sum(c["tokens"] for c in by_column.values()),
        "usd": round(sum(c["usd"] for c in by_column.values()), 4), "by_column": by_column,
        "basis": "[estimate] D215 per-consult priors x planned consults",
    }


def open_batch_run(conn: sqlite3.Connection, *, stamps: dict[str, Any], code_rev: str) -> str:
    """One `kind='eval', eval_arm='p9-batch'` parent carrying every batch stamp; `batch_wall` gains a
    `[start, finish]` segment per invocation (`close_batch_segment`)."""
    run_id = new_run_id()
    start_run(conn, run_id=run_id, kind="eval", target="p9-grid", config_version=stamps["set_version"],
              prompt_set_version="n/a", code_rev=code_rev, eval_arm=BATCH_ARM)
    finish_run(conn, run_id, status="completed", totals=totals_from_steps([]), partial=False,
               output_json=json.dumps(stamps | {"batch_wall": []}))
    return run_id


def close_batch_segment(conn: sqlite3.Connection, parent_run_id: str, start: str, finish: str) -> None:
    row = get_run(conn, parent_run_id)
    assert row is not None and row["output_json"] is not None
    stamps = json.loads(row["output_json"])
    stamps["batch_wall"].append([start, finish])
    set_run_output(conn, parent_run_id, json.dumps(stamps), expect_null=False)


@dataclass(frozen=True)
class Ceilings:
    """Every bound required, none defaulted. Spend is bounded in-lease by the process ceiling (D176);
    the harness bounds transport-class consults."""

    max_transport_class: int
    #: Consecutive consults in which no model call succeeded: a provider or TLS outage, not a model
    #: result (2026-10-01: a 3 h clock skew failed 60 consults as `is_error`).
    max_consecutive_unavailable: int


ArmFn = Callable[[str, Settings, Column], Awaitable[str]]


async def run_grid(
    conn: sqlite3.Connection, *, plan: list[tuple[dict[str, Any], Column]], settings_by_column: dict[str, Settings],
    parent_run_id: str, ceilings: Ceilings, arm: ArmFn, log: Callable[[dict[str, Any]], None],
    prior_attempts: list[dict[str, Any]],
) -> dict[str, Any]:
    """The interleave loop. Halts (P8's set, `D141`): a consult that opened no run, a transport
    failure repeated on its retry, more than `max_transport_class` transport-class consults, an
    out-of-set `allow`, a second `upstream` on one route of a column, and a `deny:budget:process_usd`
    trip (D176's ceiling is spent; every later consult would be denied). `wall_s` on each attempt is
    the runner's monotonic clock around the consult call (index Q8)."""
    done = done_from_attempts(prior_attempts)
    last_prior = {(e["qid"], e["column"]): e for e in prior_attempts}
    attempts: list[dict[str, Any]] = []
    transport_count = sum(1 for e in prior_attempts if CLASS_GROUP.get(e["class"]) == "transport")
    unavailable_run = 0
    halted: str | None = None

    async def one(q: dict[str, Any], column: Column) -> None:
        nonlocal transport_count, unavailable_run
        key = (q["id"], column.label)
        target = question_target(q["question"])
        prior = last_prior.get(key)
        original: str | None = None
        first = 1
        if prior is not None and prior["run_id"] and CLASS_GROUP.get(prior["class"]) == "transport":
            if prior["attempt"] >= 2:
                raise Halt(f"{key}: transport failure repeated on its retry, not transient")
            original, first = prior["run_id"], 2
        for attempt in range(first, 3):
            error: str | None = None
            run_id: str | None
            started = time.monotonic()
            try:
                run_id = await arm(q["question"], settings_by_column[column.label], column)
            except CallFailed as exc:  # the consult row is the record; the reason is logged beside it
                error = str(exc)
                row = conn.execute(
                    "SELECT id FROM run WHERE kind = 'consult' AND parent_run_id = ? AND target = ? "
                    "AND eval_arm = ? ORDER BY started_at DESC, rowid DESC LIMIT 1",
                    (parent_run_id, target, column.label),
                ).fetchone()
                run_id = row["id"] if row is not None and row["id"] != original else None
            wall_s = round(time.monotonic() - started, 3)
            if run_id is None or (run := get_run(conn, run_id)) is None:
                entry = {"qid": q["id"], "column": column.label, "attempt": attempt, "run_id": None,
                         "class": "no_row", "error": error, "retry_of": original, "wall_s": wall_s}
                attempts.append(entry)
                log(entry)
                raise Halt(f"{key}: no consult run was opened: {error}")
            steps = get_steps(conn, run_id)
            cls = classify(run, steps)
            entry = {"qid": q["id"], "column": column.label, "attempt": attempt, "run_id": run_id,
                     "class": cls, "error": error, "retry_of": original, "wall_s": wall_s}
            if original is not None:
                entry["superseded_in_hub"] = mark_superseded(conn, original, run_id)
            attempts.append(entry)
            log(entry)

            unavailable_run = unavailable_run + 1 if error and error.startswith("model_unavailable") else 0
            if unavailable_run >= ceilings.max_consecutive_unavailable:
                raise Halt(f"{unavailable_run} consecutive consults with no model call succeeding: {error}")
            bad = _out_of_set_allows(steps)
            if bad:
                raise Halt(f"{key}: out-of-set allow on {[(s['node'], s['tool']) for s in bad]}")
            for route, seen in _column_upstreams(conn, parent_run_id, column.label).items():
                if len(seen) > 1:
                    raise Halt(f"{column.label}: more than one {route} upstream: {sorted(str(u) for u in seen)}")
            if any(s["decision"] == "deny:budget:process_usd" for s in steps):
                raise Halt(f"{key}: process spend ceiling reached (deny:budget:process_usd)")
            if CLASS_GROUP.get(cls) != "transport":
                return
            if attempt == 2:
                raise Halt(f"{key}: transport failure repeated on its retry, not transient")
            transport_count += 1
            if transport_count > ceilings.max_transport_class:
                raise Halt(f"transport-class consults exceeded {ceilings.max_transport_class}")
            original = run_id

    try:
        for q, column in plan:
            if (q["id"], column.label) not in done:
                await one(q, column)
    except Halt as exc:
        halted = str(exc)
        logger.error("grid halted: %s", halted)
    except Exception as exc:  # anything else still ends in a report of what was spent
        halted = f"unexpected: {exc!r}"
        logger.exception("grid stopped")
    return {"attempts": attempts, "halted": halted, "parent_run_id": parent_run_id,
            "spend": spend_summary(conn, parent_run_id)}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def main(argv: list[str] | None = None) -> int:
    """`python -m eval.p9_run`: `--dry-run` checks every input and writes the plan, the stamps and
    the estimate with no hub copy and no model call; otherwise runs (or `--resume`s) the grid."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", required=True, help="the frozen v2 set; its in-file base sha and spine hash are checked")
    parser.add_argument("--rules", required=True, help="eval/p9_rules.md after its second write; sha256 stamped")
    parser.add_argument("--base", required=True, help="hub.p9-base.db, read-only")
    parser.add_argument("--work", required=True, help="the grid work copy; must not exist unless --resume")
    parser.add_argument("--checkpoints", required=True)
    parser.add_argument("--rate-card", required=True)
    parser.add_argument("--env", required=True, help="env.baseten.example.sh (embed fields included)")
    parser.add_argument("--out", required=True, help="attempt log, parent id and report directory")
    parser.add_argument("--max-transport", type=int, required=True)
    parser.add_argument("--max-unavailable", type=int, required=True,
                        help="halt after this many consecutive consults with no model call succeeding")
    parser.add_argument("--process-max-usd", type=float, help="1.25x the dry-run estimate (required live)")
    parser.add_argument("--columns", nargs="+", default=[c.label for c in COLUMNS], choices=sorted(DEFINED),
                        help="default: the four D210 columns; p9-loop-fts5-raised only when named (D216)")
    parser.add_argument("--only", nargs="*", help="question ids to run (the smoke), default all")
    parser.add_argument("--r1-only", action="store_true", help="no r2 columns (the 9k smoke)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    base, work, out_dir = Path(args.base), Path(args.work), Path(args.out)
    qset = load_set(args.set)
    try:
        if qset.hub_base_sha256 is None:
            raise ValueError(f"{args.set}: a P9 grid needs a v2 set bound to its base")
        refuse_main(base)
        ro = sqlite3.connect(f"file:{base}?mode=ro", uri=True)
        try:
            assert_set_base(qset, base, ro)
        finally:
            ro.close()
        rrf_k, hybrid_pool = hybrid_pair(Path(args.rules).read_text(encoding="utf-8"))
    except ValueError as exc:
        logger.error("%s", exc)
        return 2
    columns = tuple(DEFINED[label] for label in args.columns)
    questions = [q for q in qset.questions if not args.only or q["id"] in args.only]
    plan = planned(questions, columns, r1_only=args.r1_only)
    est = estimate(plan)
    if not args.dry_run and args.process_max_usd is None:
        logger.error("a live run needs --process-max-usd (1.25x the dry-run estimate, D176)")
        return 2
    process_max_usd = args.process_max_usd if args.process_max_usd is not None else round(1.25 * est["usd"], 4)

    env = parse_env_file(args.env)
    labels = [*columns, *(r2(c) for c in columns)]
    try:
        settings_by_column = {
            c.label: build_column_settings(
                c, env, hub_path=str(work), checkpoint_path=args.checkpoints, rate_card_path=args.rate_card,
                process_max_usd=process_max_usd, rrf_k=rrf_k, hybrid_pool=hybrid_pool,
            )
            for c in labels
        }
    except ValueError as exc:
        logger.error("column settings: %s", exc)
        return 2
    any_settings = settings_by_column[columns[0].label]
    embed_model = env.get("CHRISTINA_EMBED_MODEL")
    rev = code_rev()
    stamps: dict[str, Any] = {
        "set_version": qset.set_version, "hub_base_sha256": qset.hub_base_sha256, "spine_hash": qset.spine_hash,
        "rules_file_sha256": snapshot_hash(args.rules), "rate_card": args.rate_card, "embed_model": embed_model,
        "embed_templates": json.dumps(TEMPLATES[embed_model]) if embed_model in TEMPLATES else None,
        "columns": [c.label for c in labels], "only": args.only, "r1_only": args.r1_only,
        "rpd": {"cheap": RUNNER_RPD, "deep": RUNNER_RPD, "embed": any_settings.embed_rpd},
        "process_max_usd": process_max_usd, "estimate": est, "max_transport_class": args.max_transport,
        "max_consecutive_unavailable": args.max_unavailable,
        "column_config": {c.label: column_record(c, settings_by_column[c.label]) for c in labels},
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.dry_run:
        dry = {"dry_run": True, "code_rev": rev, "planned": [[q["id"], c.label] for q, c in plan],
               "stamps": stamps, "process_max_usd_recommended": round(1.25 * est["usd"], 4)}
        (out_dir / "dry-run.json").write_text(json.dumps(dry, indent=2), encoding="utf-8")
        logger.info("dry run: %d planned consults, ~%d tokens, ~$%.4f [estimate]; process ceiling 1.25x = $%.4f",
                    est["consults"], est["tokens"], est["usd"], dry["process_max_usd_recommended"])
        return 0

    if work.exists() != args.resume:
        logger.error("%s: a new batch needs a fresh work copy, a resumed one its own (D136)", work)
        return 2
    if not args.resume:
        _backup(base, work)
    refuse_main(work)
    if _ro_spine(work) != qset.spine_hash:
        logger.error("work copy spine differs from the set's base")
        return 2

    embed_key = next((s.embed_api_key for s in settings_by_column.values() if s.embed_api_key), None)

    def key_usage() -> float | None:
        if embed_key is None:
            return None
        try:
            return openrouter_key_usage(embed_key.get_secret_value(), user_agent=any_settings.user_agent)
        except Exception:  # reporting only (D176); never a reason to stop or to read as $0
            logger.exception("OpenRouter key-usage read failed")
            return None

    conn = open_hub(work, busy_timeout_ms=any_settings.busy_timeout_ms, role="dev")
    log_path, parent_path = out_dir / "attempts.jsonl", out_dir / "parent.json"
    prior: list[dict[str, Any]] = []
    if args.resume:
        # An interrupt before the first finished consult leaves no log yet: nothing is done.
        lines = log_path.read_text(encoding="utf-8").splitlines() if log_path.exists() else []
        prior = [json.loads(line) for line in lines if line]
        parent = json.loads(parent_path.read_text(encoding="utf-8"))["parent_run_id"]
        parent_row = get_run(conn, parent)
        if parent_row is None:
            logger.error("no parent run %s in %s", parent, work)
            return 2
        usage_start = json.loads(parent_row["output_json"])["openrouter_key_usage_start"]
    else:
        usage_start = key_usage()
        parent = open_batch_run(conn, stamps=stamps | {"openrouter_key_usage_start": usage_start}, code_rev=rev)
        parent_path.write_text(json.dumps({"parent_run_id": parent}), encoding="utf-8")

    async def arm(question: str, settings: Settings, column: Column) -> str:
        return await run_question(
            conn, question=question, settings=settings, parent_run_id=parent, code_rev=rev,
            plan_driven=column.plan_driven, retriever=column.retriever, eval_arm=column.label,
        )

    def log(entry: dict[str, Any]) -> None:
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    wall_start = _now()
    try:
        report = asyncio.run(run_grid(
            conn, plan=plan, settings_by_column=settings_by_column, parent_run_id=parent,
            ceilings=Ceilings(args.max_transport, args.max_unavailable), arm=arm, log=log, prior_attempts=prior,
        ))
    except KeyboardInterrupt:
        # A session ends by Ctrl-C (operator ruling 2026-10-01); its wall segment still counts.
        close_batch_segment(conn, parent, wall_start, _now())
        conn.close()
        logger.warning("interrupted: segment recorded; continue with the same command plus --resume")
        return 130
    close_batch_segment(conn, parent, wall_start, _now())
    conn.close()
    usage_end = key_usage()
    report |= {
        "code_rev": rev, "set_version": qset.set_version, "hub_base_sha256": qset.hub_base_sha256,
        "openrouter_key_usage_delta": None if usage_end is None or usage_start is None else usage_end - usage_start,
        "base_hash_after_equal": snapshot_hash(base) == qset.hub_base_sha256,
        "spine_after_equal": _ro_spine(work) == qset.spine_hash,
    }
    report_path = out_dir / ("report-resume.json" if args.resume else "report.json")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    spend = report["spend"]
    logger.info(
        "grid %s: %d attempts, usd_actual %.6f, usd_notional %s, OpenRouter key delta %s, halted=%s; report %s",
        parent, len(report["attempts"]), spend["usd_actual"], spend["usd_notional"],
        report["openrouter_key_usage_delta"], report["halted"], report_path,
    )
    return 0 if report["halted"] is None and report["spine_after_equal"] else 1


if __name__ == "__main__":
    sys.exit(main())
