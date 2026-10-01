"""P9 hybrid tuning: paper recall@10 on slice R's answerable rows over `rrf_k` x `hybrid_pool`,
retrieval only, on a scratch copy of the base (D183, D210 (iii), `eval/p9_rules.md` revision 2).
See plans/christina/04-plan/phase-9j-modes-hybrid.md (9j-a step 7).
"""

from __future__ import annotations

import argparse
import array
import asyncio
import hashlib
import json
import logging
import sqlite3
import sys
from pathlib import Path
from typing import Any, cast

from eval.ab_run import _backup, _ro_spine
from eval.ab_set import QuestionSet, assert_set_base, load_set, refuse_main
from eval.p8_run import parse_env_file
from src.cli import code_rev
from src.hub.db import open_hub
from src.hub.embed import doc_template_for
from src.hub.models import RunStep
from src.hub.retriever import DenseRetriever, Fts5Retriever, HybridRetriever
from src.hub.runs import append_steps, finish_run, start_run
from src.mediation.budget import BudgetLedger, TrajectoryBudget
from src.mediation.executor import Executor
from src.mediation.trace import totals_from_steps
from src.mediation.wiring import build_embed_provider, spend_ceiling
from src.providers.contract import FREE, Embeddings, ModelProvider, Usage
from src.settings import Settings
from src.telemetry import new_run_id

logger = logging.getLogger(__name__)

K_VALUES = (10, 30, 60)
POOLS = (10, 30)
#: `retriever_limit` on the base env: recall is read at the rows a consult's `search_hub` returns.
LIMIT = 10
TUNE_ARM = "p9-tune"


class HashEmbed:
    """Dry-run embed binding: a deterministic unit-free vector per text, $0, no network."""

    name = "fake"
    model = "fake-embed"

    def __init__(self, dims: int) -> None:
        self._dims = dims

    def estimate_notional_embed(self, texts: list[str]) -> float | None:
        return 0.0

    async def embed(self, texts: list[str], *, routing: dict[str, object] | None = None) -> Embeddings:
        vectors = []
        for t in texts:
            seed = hashlib.sha256(t.encode("utf-8")).digest()
            vectors.append([(seed[i % len(seed)] - 127.5) / 127.5 for i in range(self._dims)])
        tokens = sum(len(t) for t in texts) // 4
        return Embeddings(vectors=vectors, usage=Usage(prompt_tokens=tokens, completion_tokens=0,
                                                       model=self.model, cost=FREE), upstream=None)


def r_rows(qset: QuestionSet) -> list[dict[str, Any]]:
    """Slice R's answerable rows, the only rows tuning may read (D183: never G)."""
    return [q for q in qset.questions if q["slice"] == "R" and q["family"] != "not_in_hub"]


def paper_recall(retrieved: list[str], expected: list[str]) -> float:
    """Fraction of a row's expected paper sha256s among the papers of its top rows."""
    return len(set(expected) & set(retrieved)) / len(expected)


def pick(table: dict[tuple[int, int], float]) -> tuple[int, int]:
    """Maximum recall, ties to the smaller `rrf_k`, then the smaller pool (`p9_rules.md`)."""
    return min(table, key=lambda kp: (-table[kp], kp))


def recall_table(
    conn: sqlite3.Connection, rows: list[dict[str, Any]], vectors: dict[str, array.array], dense: DenseRetriever,
) -> dict[tuple[int, int], float]:
    sha_of = {r["id"]: r["sha256"] for r in conn.execute("SELECT id, sha256 FROM paper")}
    fts5 = Fts5Retriever(conn)
    table: dict[tuple[int, int], float] = {}
    for k in K_VALUES:
        for pool in POOLS:
            hybrid = HybridRetriever(fts5, dense, rrf_k=k, pool=pool)
            per_row = []
            for q in rows:
                hits = hybrid.search_fused(q["question"], vectors[q["id"]], kind=None, limit=LIMIT, paper_id=None)
                per_row.append(paper_recall([sha_of[h.paper_id] for h in hits], q["expected_paper_sha256"]))
            table[(k, pool)] = sum(per_row) / len(per_row)
    return table


async def embed_questions(executor: Executor, rows: list[dict[str, Any]], template: str) -> dict[str, array.array]:
    """One mediated `retrieve.embed` call per question, each a leased, priced `run_step` row."""
    out = {}
    for q in rows:
        vectors = await executor.call("retrieve.embed", "model.embed", {"texts": [template + q["question"]]})
        out[q["id"]] = array.array("f", vectors[0])
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", required=True)
    parser.add_argument("--base", required=True, help="hub.p9-base.db, read-only")
    parser.add_argument("--work", required=True, help="a scratch copy; must not exist")
    parser.add_argument("--env", required=True, help="env.baseten.example.sh (embed fields)")
    parser.add_argument("--rate-card", required=True)
    parser.add_argument("--max-tokens", type=int, required=True)
    parser.add_argument("--max-wall-s", type=float, required=True)
    parser.add_argument("--max-usd", type=float, required=True, help="per-run and process ceiling, usd_notional")
    parser.add_argument("--out", required=True)
    parser.add_argument("--dry-run", action="store_true", help="hash embeddings, no network, $0")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    base, work = Path(args.base), Path(args.work)
    qset = load_set(args.set)
    try:
        if qset.hub_base_sha256 is None:
            raise ValueError(f"{args.set}: tuning needs a v2 set bound to its base")
        if work.exists():
            raise ValueError(f"{work}: the scratch copy must not exist")
        refuse_main(base)
        ro = sqlite3.connect(f"file:{base}?mode=ro", uri=True)
        try:
            assert_set_base(qset, base, ro)
        finally:
            ro.close()
        settings = Settings.from_env(parse_env_file(args.env) | {
            "CHRISTINA_RETRIEVER": "dense", "CHRISTINA_HUB_PATH": str(work), "CHRISTINA_HUB_ROLE": "dev",
            "CHRISTINA_RATE_CARD_PATH": args.rate_card, "CHRISTINA_PROCESS_MAX_USD": str(args.max_usd),
            # Required by `Settings`; tuning compiles no graph, so nothing is ever checkpointed.
            "CHRISTINA_CHECKPOINT_PATH": str(work.with_suffix(".checkpoints.db")),
        })
    except ValueError as exc:
        logger.error("%s", exc)
        return 2
    assert settings.embed_model is not None and settings.embed_base_url is not None
    assert settings.embed_api_key is not None and settings.embed_routing is not None
    assert settings.embed_rpd is not None

    _backup(base, work)
    refuse_main(work)
    if _ro_spine(work) != qset.spine_hash:
        logger.error("scratch copy spine differs from the set's base")
        return 2
    conn = open_hub(work, busy_timeout_ms=settings.busy_timeout_ms, role="dev")
    dense = DenseRetriever(conn, settings.embed_model, doc_template_for(settings.embed_model))
    dims = {r[0] for r in conn.execute("SELECT DISTINCT dims FROM embedding WHERE model = ?", (settings.embed_model,))}
    if len(dims) != 1:
        logger.error("embedding dims for %s: %s, expected exactly one", settings.embed_model, sorted(dims))
        return 2
    # HashEmbed carries only the embed half of `ModelProvider`; `retrieve.embed` calls nothing else.
    provider = cast("ModelProvider", HashEmbed(dims.pop())) if args.dry_run else build_embed_provider(
        embed_model=settings.embed_model, embed_base_url=settings.embed_base_url,
        embed_api_key=settings.embed_api_key.get_secret_value(), rpd=settings.embed_rpd,
        rate_card_path=args.rate_card, user_agent=settings.user_agent,
    )
    rows = r_rows(qset)
    run_id = new_run_id()
    rev = code_rev()
    start_run(conn, run_id=run_id, kind="eval", target="p9-tune", config_version=qset.set_version,
              prompt_set_version="n/a", code_rev=rev, eval_arm=TUNE_ARM, rate_card=args.rate_card,
              retriever=dense.name)
    budget = TrajectoryBudget(max_steps=len(rows), max_wall_s=args.max_wall_s, max_tokens=args.max_tokens,
                              max_usd=args.max_usd)
    executor = Executor(run_id=run_id, providers={"embed": provider},
                        ledger=BudgetLedger(budget, process=spend_ceiling(args.max_usd)))
    executor.embed_routing = json.loads(settings.embed_routing)

    def persist(step: RunStep) -> None:
        append_steps(conn, [step])

    executor.on_step = persist
    try:
        vectors = asyncio.run(embed_questions(executor, rows, dense.query_template))
        table = recall_table(conn, rows, vectors, dense)
    except Exception:
        finish_run(conn, run_id, status="failed", totals=totals_from_steps(executor.steps), partial=True)
        conn.close()
        logger.exception("tuning stopped")
        return 1
    k, pool = pick(table)
    report = {
        "run_id": run_id, "dry_run": args.dry_run, "code_rev": rev, "set_version": qset.set_version,
        "hub_base_sha256": qset.hub_base_sha256, "embed_model": settings.embed_model, "rate_card": args.rate_card,
        "metric": f"paper recall@{LIMIT}, slice R answerable, mean over rows", "n": len(rows),
        "table": [{"rrf_k": kk, "hybrid_pool": pp, "recall": table[(kk, pp)]} for kk, pp in sorted(table)],
        "pick": {"rrf_k": k, "hybrid_pool": pool},
        "embed_tokens": sum(s.prompt_tokens or 0 for s in executor.steps),
        "usd_actual": sum(s.usd_actual or 0.0 for s in executor.steps),
        "usd_notional": None if any(s.usd_notional is None for s in executor.steps if s.prompt_tokens is not None)
        else sum(s.usd_notional or 0.0 for s in executor.steps),
    }
    finish_run(conn, run_id, status="completed", totals=totals_from_steps(executor.steps), partial=False,
               output_json=json.dumps(report))
    conn.close()
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    logger.info("tuning %s: pick rrf_k=%d hybrid_pool=%d; %d embed tokens, usd_actual %.6f, usd_notional %s; %s",
                run_id, k, pool, report["embed_tokens"], report["usd_actual"], report["usd_notional"], args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
