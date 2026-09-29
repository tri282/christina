"""P8 grid runner: 7 columns (loop/single/plan x {fts5, dense} plus one OpenRouter Sonnet column),
630 consults, interleaved per question, on one working copy of `hub.p8-base.db` (`D154`). Reuses
`eval.ab_run`'s `_backup`, `Halt`, `_ro_spine` and `question_target`; not an edit of `ab_run.py`
(P5's own columns and CLI are untouched). See plans/christina/04-plan/phase-8f-grid.md.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eval.ab_run import (  # noqa: F401 - reused, not redefined
    Halt,
    _backup,
    _ro_spine,
    question_target,
)
from eval.ab_score import classify_arm_a
from src.hub.runs import finish_run, get_run, get_steps, start_run
from src.mediation.executor import CAPABILITIES
from src.mediation.trace import totals_from_steps
from src.settings import Settings
from src.telemetry import new_run_id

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
    """One grid column (`D154`'s table). `label` is the stamped `run.eval_arm`; `env_key` selects
    which parsed env file (`ENV_MAPPING`'s key) the column's `Settings` builds from."""

    label: str
    env_key: str  # "baseten" | "openrouter"
    graph_kwargs: dict[str, bool]
    retriever: str  # "fts5" | "dense"
    sonnet_only_slice_c: bool = False


#: The `D154` r1 order: loop, single, plan on fts5 (Sonnet slotted in only for slice C, by the
#: caller filtering it per question), then the same three on dense.
COLUMNS_R1: tuple[Column, ...] = (
    Column("p8-loop", "baseten", {}, "fts5"),
    Column("p8-single", "baseten", {"single_pass": True}, "fts5"),
    Column("p8-plan", "baseten", {"plan_driven": True}, "fts5"),
    Column("p8-sonnet", "openrouter", {}, "fts5", sonnet_only_slice_c=True),
    Column("p8-loop", "baseten", {}, "dense"),
    Column("p8-single", "baseten", {"single_pass": True}, "dense"),
    Column("p8-plan", "baseten", {"plan_driven": True}, "dense"),
)
#: r2: the six Baseten repeats only - no second Sonnet column (`D154`'s table: `p8-sonnet` is r1
#: only, 30 items).
COLUMNS_R2: tuple[Column, ...] = tuple(
    Column(f"{c.label}-r2", c.env_key, c.graph_kwargs, c.retriever)
    for c in COLUMNS_R1 if c.env_key == "baseten"
)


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
    env["CHRISTINA_CHECKPOINT_PATH"] = checkpoint_path
    env["CHRISTINA_RATE_CARD_PATH"] = rate_card_path
    env["CHRISTINA_CONSULT_MAX_USD"] = "0.50"
    return Settings.from_env(env)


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
    rules_file_sha256: str, code_rev: str,
) -> str:
    """One `kind='eval', eval_arm='p8-batch'` parent run, carrying every stamp step 2 requires
    (`open_batch_run`-shaped, mirroring `eval.ab_arm_a.open_batch_run`'s P5 precedent)."""
    run_id = new_run_id()
    output_json = json.dumps({
        "set_version": set_version, "mask_id": mask_id, "seed": seed, "hub_base_hash": hub_base_hash,
        "spine_hash": spine_hash, "embed_model": embed_model, "embed_templates": embed_templates,
        "columns": list(columns), "rules_file_sha256": rules_file_sha256,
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


ArmAFn = Callable[[str, Settings, str], Awaitable[str]]


async def run_grid(
    conn: sqlite3.Connection, *, questions: list[dict[str, Any]], slice_c_ids: frozenset[str],
    settings_by_column: dict[str, Settings], parent_run_id: str, ceilings: Ceilings, code_rev: str,
    arm_a: ArmAFn, log: Callable[[dict[str, Any]], None], done: frozenset[tuple[str, str]] = frozenset(),
) -> dict[str, Any]:
    """The interleave loop (step 2, `D154`): question in, per-column consult out. Halts (draft §3,
    `D141`) on either ceiling, on a second distinct `upstream` for a column, on more than
    `max_transport_class` transport-class consults total, or on any out-of-set `allow` (a `decide()`
    defect). `done` resumes a halted batch by `(question_id, column_label)`, same shape as
    `ab_run.py`'s `prior_attempts`-derived `done` set."""
    attempts: list[dict[str, Any]] = []
    baseten_usd = openrouter_usd = 0.0
    transport_count = 0
    upstreams_by_column: dict[str, set[str | None]] = {}
    halted: str | None = None

    try:
        for q in questions:
            is_c = q["id"] in slice_c_ids
            for column in columns_for_question(slice_c=is_c):
                key = (q["id"], column.label)
                if key in done:
                    continue
                if column.env_key == "baseten" and baseten_usd >= ceilings.baseten_usd_actual:
                    raise Halt(f"Baseten actual ceiling ${ceilings.baseten_usd_actual} reached before {key}")
                if column.env_key == "openrouter" and openrouter_usd >= ceilings.openrouter_usd_actual:
                    raise Halt(f"OpenRouter actual ceiling ${ceilings.openrouter_usd_actual} reached before {key}")

                settings = settings_by_column[column.label]
                run_id = await arm_a(q["question"], settings, column.label)
                row = get_run(conn, run_id)
                if row is None:
                    raise Halt(f"{key}: arm_a returned {run_id!r}, no such run row")
                steps = get_steps(conn, run_id)
                cls = classify_arm_a(row, steps)
                usd = float(row["usd_actual"] or 0.0)
                if column.env_key == "baseten":
                    baseten_usd += usd
                else:
                    openrouter_usd += usd

                bad = _out_of_set_allows(steps)
                seen = upstreams_by_column.setdefault(column.label, set())
                seen |= {s["upstream"] for s in steps}

                attempt = {"qid": q["id"], "column": column.label, "run_id": run_id, "class": cls}
                attempts.append(attempt)
                log(attempt)

                if bad:
                    raise Halt(f"{key}: out-of-set allow on {[(s['node'], s['tool']) for s in bad]}")
                if len(seen) > 1:
                    raise Halt(f"{column.label}: more than one upstream seen: {sorted(str(u) for u in seen)}")
                if cls == "transport":
                    transport_count += 1
                    if transport_count > ceilings.max_transport_class:
                        raise Halt(f"transport-class consults exceeded {ceilings.max_transport_class}")
    except Halt as exc:
        halted = str(exc)
    return {"attempts": attempts, "halted": halted, "baseten_usd_actual": baseten_usd,
            "openrouter_usd_actual": openrouter_usd, "parent_run_id": parent_run_id}
