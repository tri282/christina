"""P8 grid runner: 7 columns (loop/single/plan x {fts5, dense} plus one OpenRouter Sonnet column),
630 consults, interleaved per question, on one working copy of `hub.p8-base.db` (`D154`). Reuses
`eval.ab_run`'s `_backup`, `Halt`, `_ro_spine` and `question_target`; not an edit of `ab_run.py`
(P5's own columns and CLI are untouched). See plans/christina/04-plan/phase-8f-grid.md.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sqlite3
import sys
import urllib.request
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eval.ab_arm_a import run_question
from eval.ab_arm_b import CLASS_GROUP
from eval.ab_run import (
    Halt,
    _backup,
    _ro_spine,
    question_target,
)
from eval.ab_score import classify_arm_a, mark_superseded
from eval.ab_set import assert_base_hash, load_set, snapshot_hash
from eval.p8_score import slice_c_ids, upstreams_by_route
from src.cli import code_rev
from src.hub.db import open_hub
from src.hub.embed import TEMPLATES
from src.hub.runs import finish_run, get_run, get_steps, start_run
from src.mediation.executor import CAPABILITIES, CallFailed
from src.mediation.trace import totals_from_steps
from src.settings import Settings
from src.telemetry import new_run_id

logger = logging.getLogger(__name__)

_EXPORT_RE = re.compile(r"^export\s+(CHRISTINA_[A-Z0-9_]+)=(.*)$")


def parse_env_file(path: str | Path) -> dict[str, str]:
    """A minimal `export NAME=value` reader for `env.baseten.example.sh`/`env.openrouter.example.sh`
    (P8-D1's per-column env): quotes stripped, `$VAR`/`${VAR}` expanded from the process
    environment (the real key lives there, D162's shell convention). Not a shell - a line this
    regex does not match (a comment, a blank line, an unrelated `export`) is skipped."""
    out: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = _EXPORT_RE.match(line.strip())
        if not m:
            continue
        name, raw = m.groups()
        value = raw.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[name] = os.path.expandvars(value)
    return out


@dataclass(frozen=True)
class Column:
    """One grid column (`D154`'s table). `label` is the stamped `run.eval_arm` and the column's
    whole identity, one per (arm, retriever); `env_key` selects which parsed env file
    (`ENV_MAPPING`'s key) the column's `Settings` builds from."""

    label: str
    env_key: str  # "baseten" | "openrouter"
    graph_kwargs: dict[str, bool]
    retriever: str  # "fts5" | "dense"
    sonnet_only_slice_c: bool = False


#: The `D154` r1 order: loop, single, plan on fts5 (Sonnet slotted in only for slice C, by the
#: caller filtering it per question), then the same three on dense.
COLUMNS_R1: tuple[Column, ...] = (
    Column("p8-loop-fts5", "baseten", {}, "fts5"),
    Column("p8-single-fts5", "baseten", {"single_pass": True}, "fts5"),
    Column("p8-plan-fts5", "baseten", {"plan_driven": True}, "fts5"),
    Column("p8-sonnet-fts5", "openrouter", {}, "fts5", sonnet_only_slice_c=True),
    Column("p8-loop-dense", "baseten", {}, "dense"),
    Column("p8-single-dense", "baseten", {"single_pass": True}, "dense"),
    Column("p8-plan-dense", "baseten", {"plan_driven": True}, "dense"),
)
#: r2: the six Baseten repeats only - no second Sonnet column (`D154`'s table: `p8-sonnet` is r1
#: only, 30 items).
COLUMNS_R2: tuple[Column, ...] = tuple(
    Column(f"{c.label}-r2", c.env_key, c.graph_kwargs, c.retriever)
    for c in COLUMNS_R1 if c.env_key == "baseten"
)
ALL_COLUMNS: tuple[Column, ...] = COLUMNS_R1 + COLUMNS_R2


def columns_for_question(*, slice_c: bool) -> list[Column]:
    """The per-item column order (`D154`): `p8-sonnet` only for a slice-C item, then every r2
    column regardless of slice."""
    r1 = [c for c in COLUMNS_R1 if slice_c or not c.sonnet_only_slice_c]
    return r1 + list(COLUMNS_R2)


def build_column_settings(
    column: Column, env_mapping: dict[str, dict[str, str]], *, hub_path: str, checkpoint_path: str,
    rate_card_path: str,
) -> Settings:
    """One `Settings` per column (step 2's verify): the column's own env file plus its retriever,
    every column pointed at the same rate card and `consult_max_usd` (`D162`)."""
    env = dict(env_mapping[column.env_key])
    env["CHRISTINA_RETRIEVER"] = column.retriever
    env["CHRISTINA_HUB_PATH"] = hub_path
    env["CHRISTINA_HUB_ROLE"] = "dev"
    env["CHRISTINA_CHECKPOINT_PATH"] = checkpoint_path
    env["CHRISTINA_RATE_CARD_PATH"] = rate_card_path
    env["CHRISTINA_CONSULT_MAX_USD"] = "0.50"
    return Settings.from_env(env)


def build_settings_by_column(
    columns: tuple[Column, ...], env_mapping: dict[str, dict[str, str]], *, hub_path: str,
    checkpoint_path: str, rate_card_path: str,
) -> dict[str, Settings]:
    """Keyed by label, the column's identity (P1): two columns on one label would share a
    `Settings`, so a duplicate refuses."""
    labels = [c.label for c in columns]
    if len(set(labels)) != len(labels):
        raise ValueError(f"duplicate column labels: {sorted(lb for lb in labels if labels.count(lb) > 1)}")
    return {
        c.label: build_column_settings(c, env_mapping, hub_path=hub_path, checkpoint_path=checkpoint_path,
                                       rate_card_path=rate_card_path)
        for c in columns
    }


@dataclass(frozen=True)
class Ceilings:
    """Every bound required, none defaulted (CLAUDE.md: no defaults on a shared budget primitive).
    Shaped after `eval.ab_run.Ceilings` (a frozen no-default dataclass); the fields themselves are
    P8's own (draft §3, `D141`), not P5's arm-B ones."""

    baseten_usd_actual: float
    openrouter_usd_actual: float
    max_transport_class: int


def open_batch_run(
    conn: sqlite3.Connection, *, set_version: str, mask_id: str, seed: int, hub_base_hash: str,
    spine_hash: str, embed_model: str, embed_templates: str, columns: tuple[str, ...],
    rules_file_sha256: str, openrouter_key_usage_start: float, code_rev: str,
) -> str:
    """One `kind='eval', eval_arm='p8-batch'` parent run, carrying every stamp step 2 requires
    (`open_batch_run`-shaped, mirroring `eval.ab_arm_a.open_batch_run`'s P5 precedent), plus the
    OpenRouter key usage the `D163` ceiling's delta is taken from, so a resume keeps it."""
    run_id = new_run_id()
    output_json = json.dumps({
        "set_version": set_version, "mask_id": mask_id, "seed": seed, "hub_base_hash": hub_base_hash,
        "spine_hash": spine_hash, "embed_model": embed_model, "embed_templates": embed_templates,
        "columns": list(columns), "rules_file_sha256": rules_file_sha256,
        "openrouter_key_usage_start": openrouter_key_usage_start,
    })
    start_run(
        conn, run_id=run_id, kind="eval", target="p8-grid", config_version=set_version,
        prompt_set_version="n/a", code_rev=code_rev, eval_arm="p8-batch",
    )
    finish_run(conn, run_id, status="completed", totals=totals_from_steps([]), partial=False,
               output_json=output_json)
    return run_id


def _out_of_set_allows(steps: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """P8-X3's defect check: an `allow`/`allow:memo` row whose tool is not in its node's
    `CAPABILITIES` set is a `decide()` defect, never a legitimate outcome - the whole phase stops
    on it (draft §3), it is not scored."""
    return [
        s for s in steps
        if s["decision"] in ("allow", "allow:memo") and s["tool"] not in CAPABILITIES.get(s["node"], frozenset())
    ]


def classify(row: sqlite3.Row, steps: list[sqlite3.Row]) -> str:
    """`classify_arm_a`, plus 8f step 2's "transport class (`embed_unavailable` included)": a dense
    consult that lost any query embedding retries once like a transport failure."""
    cls = classify_arm_a(row, steps)
    if cls != "transport" and any(str(s["error"] or "").startswith("embed_unavailable") for s in steps):
        return "transport"
    return cls


def done_from_attempts(prior: list[dict[str, Any]]) -> frozenset[tuple[str, str]]:
    """`ab_run.run_batch`'s resume rule: a `(question, column)` pair is done iff its last attempt
    was neither transport nor harness class and opened a run."""
    last: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in prior:
        last[(entry["qid"], entry["column"])] = entry
    return frozenset(
        pair for pair, entry in last.items()
        if CLASS_GROUP.get(entry["class"]) not in ("transport", "harness") and entry["class"] != "no_row"
    )


def _column_usd(conn: sqlite3.Connection, parent_run_id: str, labels: list[str]) -> float:
    row = conn.execute(
        f"SELECT coalesce(sum(usd_actual), 0) FROM run WHERE kind = 'consult' AND parent_run_id = ? "
        f"AND eval_arm IN ({','.join('?' * len(labels))})",
        (parent_run_id, *labels),
    ).fetchone()
    return float(row[0])


def _column_upstreams(conn: sqlite3.Connection, parent_run_id: str, label: str) -> dict[str, set[str | None]]:
    steps = conn.execute(
        "SELECT s.tool, s.upstream, s.decision, s.error FROM run_step s JOIN run r ON r.id = s.run_id "
        "WHERE r.kind = 'consult' AND r.parent_run_id = ? AND r.eval_arm = ?",
        (parent_run_id, label),
    ).fetchall()
    return upstreams_by_route(steps)


def spend_summary(conn: sqlite3.Connection, parent_run_id: str) -> dict[str, Any]:
    """Tokens by tier (cheap, deep, embed, from `run_step`, D160) and USD per column and in total,
    over every consult the batch opened. `usd_notional` is None (poisoned) where any spent step
    was unpriced."""
    rows = conn.execute(
        "SELECT r.eval_arm, s.tier, sum(coalesce(s.prompt_tokens, 0)) AS p, "
        "sum(coalesce(s.completion_tokens, 0)) AS c, sum(coalesce(s.usd_actual, 0)) AS ua, "
        "sum(coalesce(s.usd_notional, 0)) AS un, "
        "sum(s.usd_notional IS NULL AND (s.prompt_tokens IS NOT NULL OR s.completion_tokens IS NOT NULL)) AS unpriced "
        "FROM run_step s JOIN run r ON r.id = s.run_id "
        "WHERE r.kind = 'consult' AND r.parent_run_id = ? AND s.tier IS NOT NULL GROUP BY r.eval_arm, s.tier",
        (parent_run_id,),
    ).fetchall()
    columns: dict[str, dict[str, Any]] = {}
    for r in rows:
        col = columns.setdefault(r["eval_arm"], {"tokens": {}, "usd_actual": 0.0, "usd_notional": 0.0})
        col["tokens"][r["tier"]] = {"prompt": r["p"], "completion": r["c"]}
        col["usd_actual"] += r["ua"]
        if r["unpriced"] or col["usd_notional"] is None:
            col["usd_notional"] = None
        else:
            col["usd_notional"] += r["un"]
    notional = [c["usd_notional"] for c in columns.values()]
    return {
        "columns": columns,
        "usd_actual": sum(c["usd_actual"] for c in columns.values()),
        "usd_notional": None if None in notional else sum(n for n in notional if n is not None),
    }


def openrouter_key_usage(api_key: str, *, user_agent: str, timeout_s: float = 30.0) -> float:
    """`GET /api/v1/key`'s `usage` (USD spent on the key to date), the `D163` ceiling's source.
    Response envelope `{"data": {...}}` as read in P6-F6; a missing field raises, never zero."""
    request = urllib.request.Request(
        "https://openrouter.ai/api/v1/key",
        headers={"Authorization": f"Bearer {api_key}", "User-Agent": user_agent},
    )
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        return float(json.loads(response.read().decode("utf-8"))["data"]["usage"])


ArmAFn = Callable[[str, Settings, Column], Awaitable[str]]


async def run_grid(
    conn: sqlite3.Connection, *, questions: list[dict[str, Any]], slice_c_ids: frozenset[str],
    settings_by_column: dict[str, Settings], parent_run_id: str, ceilings: Ceilings, code_rev: str,
    arm_a: ArmAFn, log: Callable[[dict[str, Any]], None], key_usage: Callable[[], float],
    openrouter_key_usage_start: float, prior_attempts: list[dict[str, Any]],
) -> dict[str, Any]:
    """The interleave loop (step 2, `D154`): question in, per-column consult out. Halts (draft §3,
    `D141`) on either ceiling, on a second distinct `upstream` on one route of a column (P2), on
    more than `max_transport_class` transport-class consults, or on any out-of-set `allow` (a
    `decide()` defect). A transport-class consult retries once. `prior_attempts` resumes a halted
    batch (`done_from_attempts`); spend and upstreams are read from the hub, so they span it too."""
    done = done_from_attempts(prior_attempts)
    last_prior = {(e["qid"], e["column"]): e for e in prior_attempts}
    baseten_labels = [c.label for c in ALL_COLUMNS if c.env_key == "baseten"]
    attempts: list[dict[str, Any]] = []
    transport_count = sum(1 for e in prior_attempts if CLASS_GROUP.get(e["class"]) == "transport")
    halted: str | None = None

    async def one(q: dict[str, Any], column: Column) -> None:
        nonlocal transport_count
        key = (q["id"], column.label)
        target = question_target(q["question"])
        # A pair whose last attempt was transport class resumes as that attempt's one retry, never
        # as a fresh pair: one retry per pair across resumes (D141, operator 2026-09-28).
        prior = last_prior.get(key)
        original: str | None = None
        first = 1
        if prior is not None and prior["run_id"] and CLASS_GROUP.get(prior["class"]) == "transport":
            if prior["attempt"] >= 2:
                raise Halt(f"{key}: transport failure repeated on its retry, not transient")
            original, first = prior["run_id"], 2
        for attempt in range(first, 3):
            # Ceilings checked before every consult (D163): Baseten by summed usd_actual, OpenRouter
            # by the key's own usage delta.
            if column.env_key == "baseten":
                spent = _column_usd(conn, parent_run_id, baseten_labels)
                if spent >= ceilings.baseten_usd_actual:
                    raise Halt(f"Baseten actual ceiling ${ceilings.baseten_usd_actual} reached before {key}")
            else:
                try:
                    spent = key_usage() - openrouter_key_usage_start
                except Exception as exc:  # an unreadable ceiling stops the grid, never reads as $0
                    raise Halt(f"OpenRouter key usage unreadable before {key}: {exc}") from exc
                if spent >= ceilings.openrouter_usd_actual:
                    raise Halt(f"OpenRouter key-usage ceiling ${ceilings.openrouter_usd_actual} reached before {key}")

            error: str | None = None
            run_id: str | None
            try:
                run_id = await arm_a(q["question"], settings_by_column[column.label], column)
            except CallFailed as exc:  # the consult row is the record; the reason is logged beside it
                error = str(exc)
                row = conn.execute(
                    "SELECT id FROM run WHERE kind = 'consult' AND parent_run_id = ? AND target = ? "
                    "AND eval_arm = ? ORDER BY started_at DESC, rowid DESC LIMIT 1",
                    (parent_run_id, target, column.label),
                ).fetchone()
                run_id = row["id"] if row is not None and row["id"] != original else None
            if run_id is None or (run := get_run(conn, run_id)) is None:
                entry = {"qid": q["id"], "column": column.label, "attempt": attempt, "run_id": None,
                         "class": "no_row", "error": error, "retry_of": original}
                attempts.append(entry)
                log(entry)
                raise Halt(f"{key}: no consult run was opened: {error}")
            steps = get_steps(conn, run_id)
            cls = classify(run, steps)
            entry = {"qid": q["id"], "column": column.label, "attempt": attempt, "run_id": run_id,
                     "class": cls, "error": error, "retry_of": original}
            if original is not None:
                # D141: the original gains `superseded_by`; a failed original has no output_json to
                # carry it, and then the attempt log's `retry_of` is the record (P5 arm A's rule).
                entry["superseded_in_hub"] = mark_superseded(conn, original, run_id)
            attempts.append(entry)
            log(entry)

            bad = _out_of_set_allows(steps)
            if bad:
                raise Halt(f"{key}: out-of-set allow on {[(s['node'], s['tool']) for s in bad]}")
            for route, seen in _column_upstreams(conn, parent_run_id, column.label).items():
                if len(seen) > 1:
                    raise Halt(f"{column.label}: more than one {route} upstream: {sorted(str(u) for u in seen)}")
            if CLASS_GROUP.get(cls) != "transport":
                return
            if attempt == 2:
                raise Halt(f"{key}: transport failure repeated on its retry, not transient")
            transport_count += 1
            if transport_count > ceilings.max_transport_class:
                raise Halt(f"transport-class consults exceeded {ceilings.max_transport_class}")
            original = run_id

    try:
        for q in questions:
            for column in columns_for_question(slice_c=q["id"] in slice_c_ids):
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


def main(argv: list[str] | None = None) -> int:
    """8f step 7: `python -m eval.p8_run` over the frozen set on a fresh `_backup` of the base
    (or `--resume` on the same working copy, parent and attempt log)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--mask-id", required=True)
    parser.add_argument("--rules", required=True, help="the frozen rules file; its sha256 is stamped")
    parser.add_argument("--base", required=True, help="the frozen read-only base hub (hub.p8-base.db)")
    parser.add_argument("--base-hash", required=True)
    parser.add_argument("--work", required=True, help="a new working copy; must not exist")
    parser.add_argument("--checkpoints", required=True)
    parser.add_argument("--rate-card", required=True)
    parser.add_argument("--baseten-env", required=True)
    parser.add_argument("--openrouter-env", required=True)
    parser.add_argument("--out", required=True, help="attempt log (JSONL), parent id and report directory")
    parser.add_argument("--baseten-usd", type=float, required=True)
    parser.add_argument("--openrouter-usd", type=float, required=True)
    parser.add_argument("--max-transport", type=int, required=True)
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
    qset = load_set(args.set)
    questions = [q for q in qset.questions if not args.only or q["id"] in args.only]
    env_mapping = {"baseten": parse_env_file(args.baseten_env), "openrouter": parse_env_file(args.openrouter_env)}
    settings_by_column = build_settings_by_column(
        ALL_COLUMNS, env_mapping, hub_path=str(work), checkpoint_path=args.checkpoints,
        rate_card_path=args.rate_card,
    )
    dense = settings_by_column["p8-loop-dense"]
    assert dense.embed_model is not None  # a dense Settings refuses to build without it

    base_spine = _ro_spine(base)
    if not args.resume:
        _backup(base, work)
    if _ro_spine(work) != base_spine:
        logger.error("working copy spine differs from base")
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)

    openrouter = settings_by_column["p8-sonnet-fts5"]
    api_key = openrouter.api_key.get_secret_value()

    def key_usage() -> float:
        return openrouter_key_usage(api_key, user_agent=openrouter.user_agent)

    rev = code_rev()
    conn = open_hub(work, busy_timeout_ms=dense.busy_timeout_ms, role="dev")
    log_path, parent_path = out_dir / "attempts.jsonl", out_dir / "parent.json"
    prior: list[dict[str, Any]] = []
    if args.resume:
        prior = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
        parent = json.loads(parent_path.read_text(encoding="utf-8"))["parent_run_id"]
        parent_row = get_run(conn, parent)
        if parent_row is None:
            logger.error("no parent run %s in %s", parent, work)
            return 2
        usage_start = float(json.loads(parent_row["output_json"])["openrouter_key_usage_start"])
    else:
        usage_start = key_usage()
        parent = open_batch_run(
            conn, set_version=qset.set_version, mask_id=args.mask_id, seed=args.seed,
            hub_base_hash=args.base_hash, spine_hash=base_spine, embed_model=dense.embed_model,
            embed_templates=json.dumps(TEMPLATES[dense.embed_model]), columns=tuple(c.label for c in ALL_COLUMNS),
            rules_file_sha256=snapshot_hash(args.rules), openrouter_key_usage_start=usage_start, code_rev=rev,
        )
        parent_path.write_text(json.dumps({"parent_run_id": parent}), encoding="utf-8")

    async def arm_a(question: str, settings: Settings, column: Column) -> str:
        return await run_question(
            conn, question=question, settings=settings, parent_run_id=parent, code_rev=rev,
            single_pass=column.graph_kwargs.get("single_pass", False),
            plan_driven=column.graph_kwargs.get("plan_driven", False), eval_arm=column.label,
        )

    def log(entry: dict[str, Any]) -> None:
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    report = asyncio.run(run_grid(
        conn, questions=questions, slice_c_ids=slice_c_ids(qset.ids()), settings_by_column=settings_by_column,
        parent_run_id=parent, ceilings=Ceilings(args.baseten_usd, args.openrouter_usd, args.max_transport),
        code_rev=rev, arm_a=arm_a, log=log, key_usage=key_usage, openrouter_key_usage_start=usage_start,
        prior_attempts=prior,
    ))
    conn.close()
    try:
        usage_delta: float | None = key_usage() - usage_start
    except Exception:  # the grid already ran; losing its report over this read would lose the evidence
        logger.exception("closing OpenRouter key-usage read failed")
        usage_delta = None
    report |= {
        "set_version": qset.set_version, "mask_id": args.mask_id, "hub_base_hash": args.base_hash,
        "code_rev": rev, "rate_card": args.rate_card,
        "openrouter_key_usage_delta": usage_delta,
        "base_hash_after_equal": snapshot_hash(base) == args.base_hash,
        "spine_after_equal": _ro_spine(work) == base_spine,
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
