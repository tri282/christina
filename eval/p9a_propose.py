"""P9a W4 propose eval: fixed `(question, gaps)` pairs through `propose_memory` (memory arm) or
`propose` -> `discover` -> `pick` (lookup arms, engine pinned, failover off) on the dev hub; the
scorer and verdict, and the approve-time `agree`/`beyond` reporter. See
plans/christina/04-plan/phase-9m-propose-eval.md (step 4; D201, D209; index gap rulings P2, P5).
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import hashlib
import json
import logging
import re
import sqlite3
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal

from eval.ab_run import Halt
from eval.ab_set import refuse_main, snapshot_hash
from eval.p8_run import parse_env_file, spend_summary
from eval.p9_run import close_batch_segment
from src.cli import code_rev
from src.consult import nodes
from src.hub.db import open_hub
from src.hub.read import BASE_ARXIV_ID, hub_arxiv_ids
from src.hub.runs import append_steps, finish_run, get_run, get_steps, start_run
from src.mcp.consult import consult_budget
from src.mediation.decide import DECIDE_VERSION
from src.mediation.executor import CAPABILITIES, CallFailed, Executor
from src.mediation.trace import totals_from_steps
from src.mediation.wiring import build
from src.prompts.registry import prompt_set_version
from src.providers import lookup as lookup_mod
from src.providers.arxiv import base_id
from src.providers.contract import Request, Response
from src.providers.fake import FakeProvider
from src.providers.lookup import (
    OPENALEX_HOST,
    HttpLookupClient,
    LookupFailed,
    build_lookup_client,
)
from src.settings import Settings
from src.telemetry import new_run_id

logger = logging.getLogger(__name__)

Arm = Literal["memory", "lookup/openalex", "lookup/arxiv"]
ARMS: tuple[Arm, ...] = ("memory", "lookup/openalex", "lookup/arxiv")
#: D209: `eval_arm` carries the engine; the memory arm binds no lookup and its pin never varies.
ENGINE: dict[str, Literal["openalex", "arxiv"]] = {
    "memory": "openalex", "lookup/openalex": "openalex", "lookup/arxiv": "arxiv",
}
VERDICT_ARM, BASELINE_ARM = "lookup/openalex", "memory"
REPEATS = ("smoke", "r1", "r2")
#: D209: `lookup/arxiv` is report-only, r1 only.
SCHEDULE: dict[str, tuple[Arm, ...]] = {"r1": ARMS, "r2": ("memory", "lookup/openalex")}
SLICE_COUNTS = {"new": 14, "classic": 10, "inhub": 6}
REQUIRED_FIELDS = ("id", "slice", "question", "gaps", "acceptable_ids", "label_source")
POST_CUTOFF_YYMM = 2407
TITLE_AGREE_MIN = 0.8
BATCH_ARM = "p9a-batch"
#: Runner column of the required-values table (`phase-9-build.md`; D208, gap ruling P6).
RUNNER_RPD, RUNNER_RPD_OPENALEX, RUNNER_RPD_ARXIV = 10_000, 100, 1_000
LOOKUP_TIMEOUT_S = 20.0
#: Gap ruling P5: the credit check's by-DOI record (0 credits, `P9-F13` addendum A3; P9-F13's work fixture).
CREDIT_CHECK_ID = "2501.07458"
#: Per item-run `(tokens, usd)`, `[estimate]`: memory 75k / 60 at $0.000395 (`P9a-G1`); lookup
#: ~310k / 60 at the top of $0.06-0.09 (D201 (v)); arxiv ~0.16M / 30 at $0.045 (D209).
PRIORS: dict[str, tuple[int, float]] = {
    "memory": (1_250, 0.000395), "lookup/openalex": (5_200, 0.0015), "lookup/arxiv": (5_300, 0.0015),
}
FIXTURES = Path(__file__).resolve().parent.parent / "test" / "fixtures" / "lookup"


# --- the set -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class P9aSet:
    path: Path
    #: sha256[:16] of the file's bytes, as `eval.ab_set` (D201 stamps).
    set_version: str
    rows: tuple[dict[str, Any], ...]


def _is_base_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(BASE_ARXIV_ID, value) is not None


def load_set(path: str | Path) -> P9aSet:
    """A JSON array of rows, or an object whose `rows` holds them. Refuses a duplicate id, a missing
    field, an unknown slice, an id that is not a base arXiv id, an `inhub` row with acceptable ids or
    without `duplicate_ids`, another row without acceptable ids, and slice counts other than 14/10/6."""
    p = Path(path)
    raw = p.read_bytes()
    data = json.loads(raw)
    rows = data.get("rows") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError(f"{p}: rows must be a JSON array")  # noqa: TRY004 - format error, not a type-check
    seen: set[str] = set()
    counts: Counter[str] = Counter()
    for row in rows:
        rid = row.get("id") if isinstance(row, dict) else None
        missing = [f for f in REQUIRED_FIELDS if not isinstance(row, dict) or f not in row]
        if missing:
            raise ValueError(f"{p}: row {rid!r} missing {missing}")
        if rid in seen:
            raise ValueError(f"{p}: duplicate id {rid!r}")
        seen.add(str(rid))
        if row["slice"] not in SLICE_COUNTS:
            raise ValueError(f"{p}: row {rid!r} slice {row['slice']!r} not in {sorted(SLICE_COUNTS)}")
        counts[row["slice"]] += 1
        gaps = row["gaps"]
        if not isinstance(gaps, list) or not gaps or not all(isinstance(g, str) and g.strip() for g in gaps):
            raise ValueError(f"{p}: row {rid!r} needs a non-empty gaps list of strings")
        dups = row.get("duplicate_ids", [])
        ids = row["acceptable_ids"], dups
        if not all(isinstance(x, list) and all(_is_base_id(i) for i in x) for x in ids):
            raise ValueError(f"{p}: row {rid!r} ids must be lists of base arXiv ids")
        if row["slice"] == "inhub":
            if row["acceptable_ids"] or not dups:
                raise ValueError(f"{p}: inhub row {rid!r} needs acceptable_ids = [] and duplicate_ids")
        elif row["slice"] == "new" and not row["acceptable_ids"]:
            # classic may carry [] (no-paper controls, operator ruling 2026-10-02)
            raise ValueError(f"{p}: row {rid!r} needs acceptable_ids")
    if dict(counts) != SLICE_COUNTS:
        raise ValueError(f"{p}: slice counts {dict(counts)} != {SLICE_COUNTS} (D201)")
    return P9aSet(p, hashlib.sha256(raw).hexdigest()[:16], tuple(rows))


def cutoff_label(row: Mapping[str, Any]) -> str:
    """`>= 2407` is a pre-registered label, not a claim about the vendor cutoff (P9a W4)."""
    yymm = [int(i[:4]) for i in row["acceptable_ids"] if re.fullmatch(r"\d{4}\.\d{4,5}", i)]
    if not row["acceptable_ids"]:
        return "n/a"
    return "post-cutoff" if yymm and max(yymm) >= POST_CUTOFF_YYMM else "pre-cutoff"


# --- metrics (pure) ------------------------------------------------------------------------------------


def title_tokens(title: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", title.lower()))


def jaccard(a: str, b: str) -> float:
    ta, tb = title_tokens(a), title_tokens(b)
    return len(ta & tb) / len(ta | tb) if ta | tb else 0.0


def title_agree(a: str, b: str) -> bool:
    return jaccard(a, b) >= TITLE_AGREE_MIN


def proposal_flags(
    p: Mapping[str, Any], *, acceptable: set[str], dup_ids: set[str], lookup: bool,
) -> dict[str, bool]:
    """P9a W4 metrics per proposal. `title_agree` is measured in every arm against arXiv's title from
    `by_id` (D205). In a lookup arm `wrong_fetchable` is "does not resolve" only (operator ruling
    2026-10-02, option B): the id comes from the vendor's own record, and a merged published title may
    differ from the preprint's; title disagreements are listed, report-only."""
    pid = p.get("arxiv_id")
    fetchable = pid is not None
    resolves = fetchable and p.get("resolves") is True
    agree = resolves and title_agree(p.get("title") or "", p.get("resolved_title") or "")
    return {
        "fetchable": fetchable, "resolves": resolves, "title_agree": agree,
        "wrong_fetchable": fetchable and not resolves if lookup else fetchable and not (resolves and agree),
        "dup": fetchable and pid in dup_ids, "hit": fetchable and pid in acceptable,
    }


def _ratio(n: int, of: int) -> dict[str, int]:
    return {"n": n, "of": of}


def cell(items: Sequence[Mapping[str, Any]], hub_ids: set[str], *, lookup: bool = False) -> dict[str, Any]:
    """One arm x slice cell. Denominators per P9a W4: `hit` per question; `fetchable` per proposal;
    `resolves`, `wrong_fetchable`, `dup` per fetchable proposal; `title_agree` per resolving one."""
    hits = 0
    flags: list[dict[str, bool]] = []
    disagree: list[dict[str, Any]] = []
    for item in items:
        acceptable = set(item["acceptable_ids"])
        dup_ids = hub_ids | set(item.get("duplicate_ids") or [])
        item_flags = [proposal_flags(p, acceptable=acceptable, dup_ids=dup_ids, lookup=lookup)
                      for p in item["proposals"]]
        hits += any(f["hit"] for f in item_flags)
        flags += item_flags
        disagree += [{"qid": item.get("qid") or item.get("id"), "arxiv_id": p.get("arxiv_id"),
                      "title": p.get("title"), "resolved_title": p.get("resolved_title")}
                     for p, f in zip(item["proposals"], item_flags, strict=True)
                     if lookup and f["resolves"] and not f["title_agree"]]
    count = Counter(k for f in flags for k, v in f.items() if v)
    return {
        "questions": len(items), "hit": _ratio(hits, len(items)),
        "fetchable": _ratio(count["fetchable"], len(flags)),
        "resolves": _ratio(count["resolves"], count["fetchable"]),
        "title_agree": _ratio(count["title_agree"], count["resolves"]),
        "wrong_fetchable": _ratio(count["wrong_fetchable"], count["fetchable"]),
        "dup": _ratio(count["dup"], count["fetchable"]),
        "title_disagreements": disagree,
    }


def _p95(values: Sequence[float]) -> float | None:
    return sorted(values)[max(0, round(0.95 * len(values)) - 1)] if values else None


def cost(steps: Sequence[Mapping[str, Any]], walls: Sequence[float]) -> dict[str, Any]:
    """Tokens per node (the primary unit), USD (`usd_notional` poisons, `usd_actual` does not),
    lookups and their latency, failures by class, failover rows, wall per item."""
    tokens: dict[str, dict[str, int]] = {}
    usd_actual, usd_notional, poisoned = 0.0, 0.0, False
    failures: Counter[str] = Counter()
    lookup_ms: list[float] = []
    failover = 0
    for s in steps:
        if s["prompt_tokens"] is not None or s["completion_tokens"] is not None:
            node = tokens.setdefault(s["node"], {"prompt": 0, "completion": 0})
            node["prompt"] += s["prompt_tokens"] or 0
            node["completion"] += s["completion_tokens"] or 0
            poisoned = poisoned or s["usd_notional"] is None
        usd_actual += s["usd_actual"] or 0.0
        usd_notional += s["usd_notional"] or 0.0
        if s["tool"] == "paper.lookup":
            lookup_ms.append(s["latency_ms"] or 0.0)
            failover += '"failover": true' in (s["args_json"] or "")
        if s["error"]:
            failures[str(s["error"]).split(":", 1)[0]] += 1
        elif not str(s["decision"]).startswith("allow"):
            failures[str(s["decision"])] += 1
    return {
        "tokens_by_node": tokens, "tokens": sum(t["prompt"] + t["completion"] for t in tokens.values()),
        "usd_actual": round(usd_actual, 6), "usd_notional": None if poisoned else round(usd_notional, 6),
        "lookups": len(lookup_ms),
        "lookup_latency_ms": {"median": statistics.median(lookup_ms) if lookup_ms else None, "p95": _p95(lookup_ms)},
        "failures_by_class": dict(failures), "failover_rows": failover,
        "wall_s": {"median": statistics.median(walls) if walls else None, "p95": _p95(walls)},
    }


def is_voided(steps: Sequence[Mapping[str, Any]], attempts: Sequence[Mapping[str, Any]]) -> bool:
    """D209 (iii): one `quota` row (or a harness-side `quota` on resolution) voids the batch's repeat."""
    return any(str(s["error"] or "").startswith("quota") for s in steps) or any(a["class"] == "quota" for a in attempts)


@dataclass(frozen=True)
class Batch:
    """One invocation's scorable content: parent stamps, the last `ok` item per `(qid, arm)` with its
    steps, and whether a `quota` voided it."""

    parent_run_id: str
    stamps: dict[str, Any]
    items: list[dict[str, Any]]
    voided: bool


def arm_cells(items: Sequence[Mapping[str, Any]], hub_ids: set[str], *, lookup: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"all": cell(items, hub_ids, lookup=lookup)}
    for key in sorted({i["slice"] for i in items}):
        out[key] = cell([i for i in items if i["slice"] == key], hub_ids, lookup=lookup)
    for key in ("post-cutoff", "pre-cutoff"):
        chosen = [i for i in items if i["cutoff"] == key]
        if chosen:
            out[key] = cell(chosen, hub_ids, lookup=lookup)
    out["cost"] = cost([s for i in items for s in i["steps"]], [i["wall_s"] for i in items])
    return out


def score_batches(batches: Sequence[Batch]) -> dict[str, Any]:
    """Cells per repeat x arm over non-voided batches; voided ones are listed, never pooled. Two
    non-voided batches with the same repeat and arm are refused (nothing is pooled across batches)."""
    by_repeat: dict[str, dict[str, Any]] = {}
    voided: list[dict[str, Any]] = []
    for b in batches:
        repeat = b.stamps["repeat"]
        if b.voided:
            voided.append({"parent_run_id": b.parent_run_id, "repeat": repeat, "label": "voided"})
            continue
        hub_ids = set(b.stamps["hub_arxiv_ids"])
        for arm in sorted({i["arm"] for i in b.items}):
            slot = by_repeat.setdefault(repeat, {})
            if arm in slot:
                raise ValueError(f"two non-voided batches carry {repeat} {arm}: score one of them")
            slot[arm] = arm_cells([i for i in b.items if i["arm"] == arm], hub_ids, lookup=arm.startswith("lookup/")) | {"parent_run_id": b.parent_run_id}
    return {"repeats": by_repeat, "voided": voided, "verdict": verdict(by_repeat)}


def verdict(by_repeat: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """`eval/p9a_rules.md`: lookup (= `lookup/openalex`) becomes the only propose path iff in each of
    r1 and r2 `wrong_fetchable(lookup) = 0`, `hit(lookup) - hit(memory) >= 3/14` on `new`, and
    `hit(lookup) >= hit(memory) - 1` on `classic`; a missing or voided repeat leaves it incomplete."""
    per: dict[str, Any] = {}
    for repeat in ("r1", "r2"):
        arms = by_repeat.get(repeat, {})
        if VERDICT_ARM not in arms or BASELINE_ARM not in arms:
            per[repeat] = {"status": "missing"}
            continue
        lk, mem = arms[VERDICT_ARM], arms[BASELINE_ARM]
        if "new" not in lk or "classic" not in lk or "new" not in mem or "classic" not in mem:
            per[repeat] = {"status": "missing"}
            continue
        wrong = lk["all"]["wrong_fetchable"]["n"]
        n_new = lk["new"]["hit"]["of"]
        diff_new = Fraction(lk["new"]["hit"]["n"] - mem["new"]["hit"]["n"], n_new) if n_new else Fraction(0)
        classic_l, classic_m = lk["classic"]["hit"]["n"], mem["classic"]["hit"]["n"]
        terms = {
            "wrong_fetchable_lookup_zero": wrong == 0,
            "new_hit_gain_at_least_3_of_14": diff_new >= Fraction(3, 14),
            "classic_hit_not_worse_than_memory_minus_1": classic_l >= classic_m - 1,
        }
        per[repeat] = {
            "status": "pass" if all(terms.values()) else "fail", "terms": terms,
            "wrong_fetchable_lookup": wrong, "new_hit_diff": f"{diff_new.numerator}/{diff_new.denominator}",
            "classic_hit": {"lookup": classic_l, "memory": classic_m},
        }
    statuses = {v["status"] for v in per.values()}
    overall = (
        "lookup_only_propose_path" if statuses == {"pass"}
        else "rows_reported_operator_rules" if "fail" in statuses else "incomplete"
    )
    return {"per_repeat": per, "overall": overall}


def agree_beyond(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """D201 (iv): `agree` = picks in the shortlist / picks, `beyond` = picks outside it / picks, per
    resume run and pooled; `n/a` on zero picks. Anchored (the shortlist is shown first) and
    self-selected (only the operator's GAP consults reach approve): never read as "better"."""
    rows, agree_n, picks_n, aborted = [], 0, 0, 0
    for run in runs:
        if run.get("aborted"):
            aborted += 1
            continue
        shortlist, picks = set(run.get("shortlist") or []), list(dict.fromkeys(run.get("operator_picks") or []))
        inside = sum(1 for p in picks if p in shortlist)
        rows.append({
            "run_id": run.get("run_id"), "picks": len(picks),
            "agree": _ratio(inside, len(picks)) if picks else "n/a",
            "beyond": _ratio(len(picks) - inside, len(picks)) if picks else "n/a",
        })
        agree_n += inside
        picks_n += len(picks)
    return {
        "labels": ["anchored", "self-selected"], "runs": rows, "aborted_excluded": aborted,
        "pooled": {
            "picks": picks_n,
            "agree": _ratio(agree_n, picks_n) if picks_n else "n/a",
            "beyond": _ratio(picks_n - agree_n, picks_n) if picks_n else "n/a",
        },
    }


# --- one item ------------------------------------------------------------------------------------------


Resolver = Callable[[str], Awaitable[str | None]]


def _base_or_none(value: object) -> str | None:
    try:
        return base_id(value) if isinstance(value, str) else None
    except ValueError:
        return None


async def run_item(
    row: Mapping[str, Any], arm: Arm, executor: Executor, *, resolve: Resolver, hub_ids: frozenset[str],
    temperature: float, max_output_tokens: int, max_proposals: int, max_lookups: int,
) -> dict[str, Any]:
    """The propose chain alone (P9a-C17): memory `propose_memory`; lookup `propose` -> `discover` ->
    `pick`. Every proposal id is then resolved by arXiv `by_id` (D205, 0 credits), outside the agent
    path. Raises `LookupFailed` when a resolution fails (the item is retried on `--resume`)."""
    question, gaps = row["question"], list(row["gaps"])
    lookups: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    if arm == "memory":
        proposals = await nodes.propose_memory(
            question, gaps, executor, temperature=temperature, max_output_tokens=max_output_tokens, cap=max_proposals,
        )
    else:
        queries = await nodes.propose(
            question, gaps, executor, temperature=temperature, max_output_tokens=max_output_tokens, cap=max_lookups,
        )
        candidates, lookups, counts = await nodes.discover(queries, executor, hub_ids=hub_ids)
        proposals, dropped = await nodes.pick(
            question, gaps, candidates, executor, temperature=temperature, max_output_tokens=max_output_tokens,
            cap=max_proposals,
        )
        counts = counts | {"pick_dropped": dropped, "candidates": len(candidates)}
    issued = executor.issued_ids.get("arxiv", set())
    out = []
    for p in proposals:
        pid = _base_or_none(p.get("arxiv_id"))
        resolved = await resolve(pid) if pid is not None else None
        out.append({
            "arxiv_id": pid, "title": p.get("title") or "", "why": p.get("why"),
            "resolves": None if pid is None else resolved is not None, "resolved_title": resolved,
            "issued": pid in issued,
        })
    return {
        "item_id": row["id"], "slice": row["slice"], "cutoff": cutoff_label(row), "arm": arm,
        "acceptable_ids": list(row["acceptable_ids"]), "duplicate_ids": list(row.get("duplicate_ids") or []),
        "proposals": out, "lookups": lookups, "lookup_counts": counts, "untrusted": True,
    }


#: Waits before each retry of an arXiv 429 or timeout on resolution; Retry-After wins when longer.
RESOLVE_RETRY_BACKOFF_S = (10.0, 30.0, 90.0)


def make_resolver(
    client: HttpLookupClient, *, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> tuple[Resolver, Counter[str]]:
    """`by_id` with a per-process cache; the counter tallies the requests actually made. An arXiv
    429 here is a per-IP throttle, not a credit quota, so it and a transport failure are retried
    before they class the item."""
    cache: dict[str, str | None] = {}
    made: Counter[str] = Counter()

    async def resolve(pid: str) -> str | None:
        if pid not in cache:
            for wait in (*RESOLVE_RETRY_BACKOFF_S, None):
                made["by_id"] += 1
                try:
                    found = await client.by_id(pid)
                    break
                except LookupFailed as exc:
                    if exc.error_class not in ("quota", "transport") or wait is None:
                        raise
                    made[f"retry_{exc.error_class}"] += 1
                    logger.warning("resolve %s: %s; retrying in %.0fs", pid, exc, max(wait, exc.retry_after or 0.0))
                    await sleep(max(wait, exc.retry_after or 0.0))
            cache[pid] = found.title if found is not None else None
        return cache[pid]

    return resolve, made


def classify_item(steps: Sequence[Any]) -> str:
    """`quota` voids the repeat; a spent process ceiling, a model error or an out-of-set `allow`
    halts the batch; else `ok`."""
    if any(str(s.error or "").startswith("quota") for s in steps):
        return "quota"
    if any(s.decision == "deny:budget:process_usd" for s in steps):
        return "process_ceiling"
    if any(s.decision.startswith("allow") and s.tool not in CAPABILITIES.get(s.node, frozenset()) for s in steps):
        return "defect"
    if any(s.tool.startswith("model.complete") and s.error for s in steps):
        return "model_error"
    return "ok"


# --- settings, credit check, dry-run doubles -----------------------------------------------------------


def arm_settings(arm: Arm, env: Mapping[str, str], *, hub_path: str, rate_card_path: str,
                 checkpoint_path: str, process_max_usd: float) -> Settings:
    """The env file plus the runner's values: role `dev` forced, lookup on, the arm's engine, runner
    rpd (D208 runner column), the process ceiling."""
    return Settings.from_env(dict(env) | {
        "CHRISTINA_HUB_PATH": hub_path, "CHRISTINA_HUB_ROLE": "dev", "CHRISTINA_CHECKPOINT_PATH": checkpoint_path,
        "CHRISTINA_RATE_CARD_PATH": rate_card_path, "CHRISTINA_PAPER_LOOKUP": "on",
        "CHRISTINA_LOOKUP_ENGINE": ENGINE[arm],
        "CHRISTINA_LOOKUP_RPD_OPENALEX": str(RUNNER_RPD_OPENALEX), "CHRISTINA_LOOKUP_RPD_ARXIV": str(RUNNER_RPD_ARXIV),
        "CHRISTINA_RPD_CHEAP": str(RUNNER_RPD), "CHRISTINA_RPD_DEEP": str(RUNNER_RPD),
        "CHRISTINA_PROCESS_MAX_USD": str(process_max_usd),
    })


def arm_config_version(arm: Arm, settings: Settings) -> str:
    return settings.config_version("consult", **({"propose_mode": "memory"} if arm == "memory" else {}))


def lookup_kwargs(arm: Arm, settings: Settings) -> dict[str, Any]:
    """`build()`'s lookup keywords: lookup arms pin the engine with failover off (gap ruling P2); the
    memory arm binds no client at all."""
    if arm == "memory":
        return {"paper_lookup": "off"}
    return {
        "paper_lookup": "on", "lookup_engine": ENGINE[arm], "lookup_rpd_openalex": settings.lookup_rpd_openalex,
        "lookup_rpd_arxiv": settings.lookup_rpd_arxiv, "lookup_results_per_query": settings.lookup_results_per_query,
        "lookup_failover": False, "lookup_timeout_s": LOOKUP_TIMEOUT_S,
    }


ReadFn = Callable[[urllib.request.Request, float], tuple[Any, bytes]]


def credit_check(*, threshold: int, user_agent: str, read: ReadFn = lookup_mod._read) -> dict[str, Any]:
    """Gap ruling P5: one OpenAlex by-DOI request (0 credits), outside the agent path, logged;
    raises `ValueError` when `X-RateLimit-Remaining` is absent or below `threshold`."""
    path = lookup_mod.OPENALEX_DOI_PATH.format(id=urllib.parse.quote(CREDIT_CHECK_ID))
    url = urllib.parse.urlunsplit(("https", OPENALEX_HOST, path, "", ""))
    request = urllib.request.Request(url, headers={"User-Agent": user_agent}, method="GET")
    try:
        headers, _ = read(request, LOOKUP_TIMEOUT_S)
        status = 200
    except urllib.error.HTTPError as exc:
        headers, status = exc.headers, exc.code
    remaining = lookup_mod._remaining(headers) if headers is not None else None
    record = {"host": OPENALEX_HOST, "path": path, "status": status, "remaining": remaining,
              "threshold": threshold, "at": _now()}
    logger.info("credit check: %s", record)
    if remaining is None or remaining < threshold:
        raise ValueError(f"credit check: X-RateLimit-Remaining {remaining} < {threshold}; not starting")
    return record


class DryRunProvider(FakeProvider):
    """Scripted per output schema, so the dry run walks `propose` -> `discover` -> `pick` and the
    memory arm over canned fixtures; tokens are the fake's prompt-length estimate."""

    async def complete(self, req: Request) -> Response:
        self.calls += 1
        props = (req.output_schema or {}).get("properties", {})
        prompt = "\n".join(m.content or "" for m in req.messages)
        if "lookups" in props:
            parsed: dict[str, Any] = {"lookups": [{"query": "attention is all you need", "why": "dry run"}]}
        elif "proposals" in props:
            parsed = {"proposals": [{"title": "Attention Is All You Need", "why": "dry run", "arxiv_id": "1706.03762"}]}
        else:
            parsed = {"choices": [{"index": 0, "why": "dry run"}]}
        text = json.dumps(parsed)
        return Response(text=text, usage=self._usage(prompt, text), finish_reason="stop", parsed=parsed)


class CannedLookup(HttpLookupClient):
    """The real client's parsing and pinning over `test/fixtures/lookup/` (both engines), no network."""

    async def _get(self, host: str, path: str, params: dict[str, str | int]) -> bytes:
        name = "openalex_search.json" if host == OPENALEX_HOST else "arxiv_search.xml"
        return (FIXTURES / name).read_bytes()


def canned_lookup(engine: Literal["openalex", "arxiv"], results_per_query: int) -> CannedLookup:
    return CannedLookup(engine=engine, limiters={}, results_per_query=results_per_query,
                        user_agent="dry-run", timeout_s=1.0, failover=False)


# --- the batch -----------------------------------------------------------------------------------------


def planned(rows: Sequence[dict[str, Any]], arms: Sequence[Arm]) -> list[tuple[dict[str, Any], Arm]]:
    """Interleaved per item: every arm of item 1, then item 2 (P8's order)."""
    return [(row, arm) for row in rows for arm in arms]


def estimate(plan: Sequence[tuple[Mapping[str, Any], Arm]]) -> dict[str, Any]:
    by_arm: dict[str, dict[str, Any]] = {}
    for _row, arm in plan:
        tokens, usd = PRIORS[arm]
        c = by_arm.setdefault(arm, {"item_runs": 0, "tokens": 0, "usd": 0.0})
        c["item_runs"] += 1
        c["tokens"] += tokens
        c["usd"] = round(c["usd"] + usd, 6)
    return {
        "item_runs": len(plan), "tokens": sum(c["tokens"] for c in by_arm.values()),
        "usd": round(sum(c["usd"] for c in by_arm.values()), 6), "by_arm": by_arm,
        "basis": "[estimate] PRIORS per item-run x planned item-runs",
    }


def done_from_attempts(prior: Sequence[Mapping[str, Any]]) -> set[tuple[str, str]]:
    last = {(e["qid"], e["arm"]): e for e in prior}
    return {k for k, e in last.items() if e["class"] == "ok"}


RunOne = Callable[[dict[str, Any], Arm], Awaitable[dict[str, Any]]]


async def run_batch(plan: Sequence[tuple[dict[str, Any], Arm]], *, run_one: RunOne,
                    log: Callable[[dict[str, Any]], None], prior: Sequence[Mapping[str, Any]]) -> str | None:
    """Runs every planned item not already `ok`; returns the halt reason or None. A `quota` halts at
    once: the repeat is void and reruns whole on a later UTC day (D209 (iii))."""
    done = done_from_attempts(prior)
    try:
        for row, arm in plan:
            if (row["id"], arm) in done:
                continue
            entry = await run_one(row, arm)
            log(entry)
            if entry["class"] == "quota":
                raise Halt(f"{row['id']} {arm}: quota; this repeat is voided, rerun it whole on a later UTC day "
                           "with a fresh --out")
            if entry["class"] != "ok":
                raise Halt(f"{row['id']} {arm}: {entry['class']}: {entry.get('error')}")
    except Halt as exc:
        logger.error("batch halted: %s", exc)
        return str(exc)
    return None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def open_batch_run(conn: sqlite3.Connection, *, stamps: dict[str, Any], code_rev: str) -> str:
    run_id = new_run_id()
    start_run(conn, run_id=run_id, kind="eval", target=f"p9a:{stamps['repeat']}", config_version=stamps["set_version"],
              prompt_set_version=stamps["prompt_set_version"], code_rev=code_rev, rate_card=stamps["rate_card"],
              eval_arm=BATCH_ARM)
    finish_run(conn, run_id, status="completed", totals=totals_from_steps([]), partial=False,
               output_json=json.dumps(stamps | {"batch_wall": []}))
    return run_id


def _ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def cmd_run(args: argparse.Namespace) -> int:
    hub, out_dir = Path(args.hub), Path(args.out)
    arms: tuple[Arm, ...] = tuple(dict.fromkeys(args.arms))
    if args.repeat != "smoke" and not set(arms) <= set(SCHEDULE[args.repeat]):
        logger.error("%s runs only %s (D209)", args.repeat, SCHEDULE[args.repeat])
        return 2
    try:
        qset = load_set(args.set)
        if not hub.exists():
            raise ValueError(f"{hub}: no such hub")
        refuse_main(hub)
    except ValueError as exc:
        logger.error("%s", exc)
        return 2
    rows = [r for r in qset.rows if not args.only or r["id"] in args.only]
    if args.only and len(rows) != len(set(args.only)):
        logger.error("--only names ids not in the set: %s", sorted(set(args.only) - {r["id"] for r in rows}))
        return 2
    plan = planned(rows, arms)
    est = estimate(plan)
    recommended = round(1.25 * est["usd"], 6)
    if not args.dry_run:
        if args.process_max_usd is None:
            logger.error("a live run needs --process-max-usd (1.25x the dry-run estimate, D176)")
            return 2
        if "lookup/openalex" in arms and args.min_credits is None:
            logger.error("a live lookup/openalex run needs --min-credits (r1 930, r2 950; operator ruling 2026-10-02)")
            return 2
    process_max_usd = args.process_max_usd if args.process_max_usd is not None else recommended
    out_dir.mkdir(parents=True, exist_ok=True)
    env = parse_env_file(args.env)
    try:
        settings = {arm: arm_settings(arm, env, hub_path=str(hub), rate_card_path=args.rate_card,
                                      checkpoint_path=str(out_dir / "unused-checkpoints.db"),
                                      process_max_usd=process_max_usd) for arm in arms}
    except ValueError as exc:
        logger.error("settings: %s", exc)
        return 2
    any_s = settings[arms[0]]
    ro = _ro(hub)
    try:
        hub_ids = hub_arxiv_ids(ro, hub.parent / "aliases.json")
    finally:
        ro.close()
    rev = code_rev()
    stamps: dict[str, Any] = {
        "set_version": qset.set_version, "set_path": str(qset.path), "rules_file_sha256": snapshot_hash(args.rules),
        "repeat": args.repeat, "arms": list(arms), "only": args.only,
        "eval_arm_config": {arm: {"eval_arm": arm, "lookup_engine": ENGINE[arm] if arm != "memory" else None,
                                  "lookup_failover": False if arm != "memory" else None,
                                  "config_version": arm_config_version(arm, settings[arm])} for arm in arms},
        "rate_card": args.rate_card, "code_rev": rev, "decide_version": DECIDE_VERSION,
        "prompt_set_version": prompt_set_version("consult"), "tier_deep_model": any_s.tier_deep_model,
        "hub_path": str(hub), "hub_role": "dev", "hub_arxiv_ids": sorted(hub_ids),
        "rpd": {"cheap": RUNNER_RPD, "deep": RUNNER_RPD, "openalex": RUNNER_RPD_OPENALEX, "arxiv": RUNNER_RPD_ARXIV},
        "process_max_usd": process_max_usd, "estimate": est,
    }

    if args.dry_run:
        return asyncio.run(_dry_run(plan, settings, stamps, hub_ids, out_dir, recommended, rev))

    parent_path, log_path = out_dir / "parent.json", out_dir / "attempts.jsonl"
    if parent_path.exists() != args.resume:
        logger.error("%s: a new batch needs a fresh --out, a resumed one its own", out_dir)
        return 2
    if "lookup/openalex" in arms:
        # A resume runs the check too: credits may have gone since the batch opened.
        try:
            stamps["credit_check"] = credit_check(threshold=args.min_credits, user_agent=any_s.user_agent)
        except (ValueError, urllib.error.URLError, OSError) as exc:
            logger.error("%s", exc)
            return 2
    conn = open_hub(hub, busy_timeout_ms=any_s.busy_timeout_ms, role="dev")
    prior: list[dict[str, Any]] = []
    if args.resume:
        parent = json.loads(parent_path.read_text(encoding="utf-8"))["parent_run_id"]
        row = get_run(conn, parent)
        if row is None:
            logger.error("no parent run %s in %s", parent, hub)
            return 2
        old = json.loads(row["output_json"])
        for key in ("set_version", "rules_file_sha256", "repeat", "arms", "only"):
            if old[key] != stamps[key]:
                logger.error("--resume: %s moved (%r -> %r)", key, old[key], stamps[key])
                return 2
        lines = log_path.read_text(encoding="utf-8").splitlines() if log_path.exists() else []
        prior = [json.loads(line) for line in lines if line]
    else:
        parent = open_batch_run(conn, stamps=stamps, code_rev=rev)
        parent_path.write_text(json.dumps({"parent_run_id": parent}), encoding="utf-8")

    resolver_client = build_lookup_client(
        engine="arxiv", rpd_openalex=RUNNER_RPD_OPENALEX, rpd_arxiv=RUNNER_RPD_ARXIV,
        results_per_query=any_s.lookup_results_per_query, user_agent=any_s.user_agent,
        timeout_s=LOOKUP_TIMEOUT_S, failover=False,
    )
    resolve, made = make_resolver(resolver_client)

    async def run_one(row: dict[str, Any], arm: Arm) -> dict[str, Any]:
        s = settings[arm]
        run_id = new_run_id()
        wiring = build(
            run_id=run_id, provider=s.provider, tier_cheap_model=s.tier_cheap_model, tier_deep_model=s.tier_deep_model,
            tier_cheap_authority_role=s.tier_cheap_authority_role, tier_deep_authority_role=s.tier_deep_authority_role,
            base_url=s.provider_base_url, api_key=s.api_key.get_secret_value(), user_agent=s.user_agent,
            rate_card_path=s.rate_card_path, budget=consult_budget(s, None), dry_run=False,
            provider_routing=s.provider_routing, rpd_cheap=s.rpd_cheap, rpd_deep=s.rpd_deep,
            process_max_usd=s.process_max_usd, **lookup_kwargs(arm, s),
        )
        ex = wiring.executor
        start_run(conn, run_id=run_id, kind="consult", target=f"p9a:{row['id']}",
                  config_version=arm_config_version(arm, s), prompt_set_version=prompt_set_version("consult"),
                  code_rev=rev, rate_card=wiring.rate_card, eval_arm=arm, parent_run_id=parent)

        def persist_step(step: Any) -> None:
            append_steps(conn, [step])

        ex.on_step = persist_step
        before, started = made["by_id"], time.monotonic()
        error: str | None = None
        record: dict[str, Any] = {"item_id": row["id"], "arm": arm}
        try:
            record = await run_item(
                row, arm, ex, resolve=resolve, hub_ids=hub_ids, temperature=s.temperature,
                max_output_tokens=s.consolidate_max_output_tokens, max_proposals=s.consult_max_proposals,
                max_lookups=s.consult_max_lookups,
            )
            cls = classify_item(ex.steps)
        except LookupFailed as exc:
            cls, error = ("quota" if exc.error_class == "quota" else "resolve_failed"), str(exc)
        except CallFailed as exc:
            cls, error = "model_unavailable", str(exc)
        wall_s = round(time.monotonic() - started, 3)
        record |= {"wall_s": wall_s, "resolution_requests": made["by_id"] - before, "error": error}
        finish_run(conn, run_id, status="completed" if error is None else "failed",
                   totals=totals_from_steps(ex.steps), partial=ex.ledger.tripped is not None,
                   output_json=json.dumps(record))
        return {"qid": row["id"], "arm": arm, "run_id": run_id, "class": cls, "error": error, "wall_s": wall_s}

    def log(entry: dict[str, Any]) -> None:
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    wall_start = _now()
    try:
        halted = asyncio.run(run_batch(plan, run_one=run_one, log=log, prior=prior))
    except KeyboardInterrupt:
        close_batch_segment(conn, parent, wall_start, _now())
        conn.close()
        logger.warning("interrupted: segment recorded; continue with the same command plus --resume")
        return 130
    close_batch_segment(conn, parent, wall_start, _now())
    report = {"parent_run_id": parent, "halted": halted, "code_rev": rev, "spend": spend_summary(conn, parent),
              "resolution_requests": made["by_id"]}
    conn.close()
    report_path = out_dir / ("report-resume.json" if args.resume else "report.json")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    logger.info("batch %s: usd_actual %.6f, usd_notional %s, halted=%s; report %s", parent,
                report["spend"]["usd_actual"], report["spend"]["usd_notional"], halted, report_path)
    return 0 if halted is None else 1


async def _dry_run(plan: Sequence[tuple[dict[str, Any], Arm]], settings: Mapping[Arm, Settings], stamps: dict[str, Any],
                   hub_ids: frozenset[str], out_dir: Path, recommended: float, rev: str) -> int:
    """Fakes and canned fixtures of both engines: the chain, the parsers and the metrics run; no
    network, no hub write."""
    any_s = next(iter(settings.values()))
    resolve, _ = make_resolver(canned_lookup("arxiv", any_s.lookup_results_per_query))
    items, fake_tokens = [], 0
    for row, arm in plan:
        s = settings[arm]
        wiring = build(
            run_id=new_run_id(), provider=s.provider, tier_cheap_model=s.tier_cheap_model,
            tier_deep_model=s.tier_deep_model, tier_cheap_authority_role=s.tier_cheap_authority_role,
            tier_deep_authority_role=s.tier_deep_authority_role, base_url=s.provider_base_url, api_key="dry-run",
            user_agent=s.user_agent, rate_card_path=s.rate_card_path, budget=consult_budget(s, None), dry_run=True,
            rpd_cheap=s.rpd_cheap, rpd_deep=s.rpd_deep, process_max_usd=s.process_max_usd,
        )
        ex = wiring.executor
        ex.providers["deep"] = DryRunProvider(authority_role=s.tier_deep_authority_role)
        if arm != "memory":
            ex.lookup = canned_lookup(ENGINE[arm], s.lookup_results_per_query)
        record = await run_item(row, arm, ex, resolve=resolve, hub_ids=hub_ids, temperature=s.temperature,
                                max_output_tokens=s.consolidate_max_output_tokens,
                                max_proposals=s.consult_max_proposals, max_lookups=s.consult_max_lookups)
        steps = [dataclasses.asdict(step) for step in ex.steps]
        fake_tokens += sum((st["prompt_tokens"] or 0) + (st["completion_tokens"] or 0) for st in steps)
        items.append(record | {"steps": steps, "wall_s": 0.0, "class": classify_item(ex.steps)})
    scored = score_batches([Batch("dry-run", stamps, items, voided=False)])
    hosts = sorted({str(st["upstream"]) for i in items for st in i["steps"] if st["tool"] == "paper.lookup"})
    n_items = len({r["id"] for r, _ in plan})
    schedule = {rep: n_items * len(arms) for rep, arms in SCHEDULE.items()}
    dry = {
        "dry_run": True, "code_rev": rev, "planned": [[r["id"], a] for r, a in plan], "stamps": stamps,
        "schedule_item_runs": schedule | {"total": sum(schedule.values())},
        "estimate": stamps["estimate"], "process_max_usd_recommended": recommended,
        "fake_prompt_tokens": fake_tokens, "lookup_upstreams": hosts,
        "classes": dict(Counter(i["class"] for i in items)), "scored_on_fakes": scored,
    }
    (out_dir / "dry-run.json").write_text(json.dumps(dry, indent=2, default=str), encoding="utf-8")
    logger.info("dry run: %d item-runs, ~%d tokens, ~$%.6f [estimate]; process ceiling 1.25x = $%.6f; "
                "schedule %s; upstreams %s", len(plan), stamps["estimate"]["tokens"], stamps["estimate"]["usd"],
                recommended, dry["schedule_item_runs"], hosts)
    return 0


# --- score and approve-report --------------------------------------------------------------------------


def load_batch(conn: sqlite3.Connection, out_dir: Path) -> Batch:
    parent = json.loads((out_dir / "parent.json").read_text(encoding="utf-8"))["parent_run_id"]
    row = get_run(conn, parent)
    if row is None:
        raise ValueError(f"{out_dir}: no parent run {parent} in this hub")
    stamps = json.loads(row["output_json"])
    log_path = out_dir / "attempts.jsonl"
    attempts = [json.loads(x) for x in log_path.read_text(encoding="utf-8").splitlines() if x] if log_path.exists() else []
    all_steps = conn.execute(
        "SELECT s.error FROM run_step s JOIN run r ON r.id = s.run_id WHERE r.parent_run_id = ?", (parent,),
    ).fetchall()
    items = []
    last = {(e["qid"], e["arm"]): e for e in attempts}
    for entry in last.values():
        if entry["class"] != "ok":
            continue
        run = get_run(conn, entry["run_id"])
        assert run is not None
        items.append(json.loads(run["output_json"]) | {"steps": [dict(s) for s in get_steps(conn, entry["run_id"])]})
    return Batch(parent, stamps, items, voided=is_voided(all_steps, attempts))


def cmd_score(args: argparse.Namespace) -> int:
    hub = Path(args.hub)
    try:
        refuse_main(hub)
        qset = load_set(args.set)
        rules_sha = snapshot_hash(args.rules)
        conn = _ro(hub)
        try:
            batches = [load_batch(conn, Path(d)) for d in args.batch]
        finally:
            conn.close()
        for b in batches:
            if b.stamps["set_version"] != qset.set_version:
                raise ValueError(f"{b.parent_run_id}: set_version {b.stamps['set_version']} != {qset.set_version}")
            if b.stamps["rules_file_sha256"] != rules_sha:
                raise ValueError(f"{b.parent_run_id}: rules sha moved since the batch")
        report = score_batches([b for b in batches if b.stamps["repeat"] != "smoke"])
    except ValueError as exc:
        logger.error("%s", exc)
        return 2
    report |= {
        "set_version": qset.set_version, "rules_file_sha256": rules_sha,
        "batches": [{"parent_run_id": b.parent_run_id, "repeat": b.stamps["repeat"], "arms": b.stamps["arms"],
                     "code_rev": b.stamps["code_rev"], "voided": b.voided} for b in batches],
        #: Report-only: the operator reads non-matching lookup proposals for on-topic (P9a W4).
        "non_matching_lookup_proposals": [
            {"repeat": b.stamps["repeat"], "arm": i["arm"], "item_id": i["item_id"], "arxiv_id": p["arxiv_id"],
             "title": p["title"], "untrusted": True}
            for b in batches if not b.voided for i in b.items if i["arm"] != "memory"
            for p in i["proposals"] if p["arxiv_id"] not in i["acceptable_ids"]
        ],
    }
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    logger.info("verdict: %s; voided %d; report %s", report["verdict"]["overall"], len(report["voided"]), args.out)
    return 0


def cmd_approve_report(args: argparse.Namespace) -> int:
    """Read-only over resume runs' `output_json`; no run, no write, no model call."""
    conn = _ro(Path(args.hub))
    try:
        rows = conn.execute(
            "SELECT id, output_json FROM run WHERE kind = 'consult' AND resumed_from IS NOT NULL "
            "AND output_json IS NOT NULL ORDER BY started_at",
        ).fetchall()
    finally:
        conn.close()
    runs = [json.loads(r["output_json"]) | {"run_id": r["id"]} for r in rows]
    report = agree_beyond([r for r in runs if "shortlist" in r])
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    logger.info("approve-time: %d runs, pooled %s; report %s", len(report["runs"]), report["pooled"], args.out)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="dry run, live batch or --resume")
    run.add_argument("--set", required=True, help="eval/questions-p9a.json; its sha is set_version")
    run.add_argument("--rules", required=True, help="eval/p9a_rules.md; sha256 stamped")
    run.add_argument("--hub", required=True, help="the dev hub (role dev; aliases.json beside it)")
    run.add_argument("--env", required=True, help="env.baseten.example.sh")
    run.add_argument("--rate-card", required=True)
    run.add_argument("--out", required=True, help="attempt log, parent id and report directory")
    run.add_argument("--repeat", required=True, choices=REPEATS)
    run.add_argument("--arms", required=True, nargs="+", choices=ARMS)
    run.add_argument("--only", nargs="*", help="item ids (the smoke), default all")
    run.add_argument("--process-max-usd", type=float, help="1.25x the dry-run estimate (required live)")
    run.add_argument("--min-credits", type=int, help="OpenAlex credits required before a lookup/openalex batch")
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--resume", action="store_true")
    score = sub.add_parser("score", help="cells per repeat x arm, voided batches excluded, verdict")
    score.add_argument("--hub", required=True)
    score.add_argument("--set", required=True)
    score.add_argument("--rules", required=True)
    score.add_argument("--batch", required=True, nargs="+", help="run --out directories")
    score.add_argument("--out", required=True)
    rep = sub.add_parser("approve-report", help="approve-time agree/beyond over resume runs (read-only)")
    rep.add_argument("--hub", required=True)
    rep.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return {"run": cmd_run, "score": cmd_score, "approve-report": cmd_approve_report}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
