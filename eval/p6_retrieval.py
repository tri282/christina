"""P6 retriever bakeoff scorer: any `Retriever` arm over `eval/p6_retrieval_set.json`, per query form.

See plans/christina/04b-schedule/schedule-p6.md (B2, C2) and phase-6-retriever-bakeoff.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
import statistics
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlite_vec

from eval.ab_set import assert_base_hash
from src.cli import code_rev
from src.hub.models import Hit
from src.hub.retriever import Fts5Retriever, Retriever, VecRetriever

log = logging.getLogger(__name__)

QUERY_FORMS = ("question", "keywords")
METRICS = ("hit", "claim_recall", "paper_coverage", "rr", "finding_hit", "finding_recall", "finding_rr")


def score_query(
    hits: Sequence[Hit], target_claims: set[int], target_papers: set[int], k: int,
    finding_support: dict[int, set[int]],
) -> dict[str, float]:
    """Claim-level hit@k, recall@k capped at min(|targets|, k), reciprocal rank; paper coverage@k; and the
    finding-level trio, where a target finding is found by itself or by any of its support claims, so
    spine, findings and both corpora score on one scale (O8)."""
    top = list(hits)[:k]
    ranks = [i for i, h in enumerate(top, 1) if h.kind == "claim" and int(h.ref_id) in target_claims]
    found = {int(top[i - 1].ref_id) for i in ranks}
    papers = {h.paper_id for h in top} & target_papers

    def findings_hit(h: Hit) -> set[int]:
        if h.kind == "finding":
            return {int(h.ref_id)} & finding_support.keys()
        if h.kind == "claim":
            return {f for f, claims in finding_support.items() if int(h.ref_id) in claims}
        return set()

    per_rank = [findings_hit(h) for h in top]
    f_ranks = [i for i, fs in enumerate(per_rank, 1) if fs]
    f_found = set().union(*per_rank)
    return {
        "hit": 1.0 if ranks else 0.0,
        "claim_recall": len(found) / min(len(target_claims), k),
        "paper_coverage": len(papers) / len(target_papers),
        "rr": 1.0 / ranks[0] if ranks else 0.0,
        "finding_hit": 1.0 if f_ranks else 0.0,
        "finding_recall": len(f_found) / min(len(finding_support), k),
        "finding_rr": 1.0 / f_ranks[0] if f_ranks else 0.0,
    }


def run_arm(
    retriever: Retriever, items: Sequence[dict[str, Any]], form: str, k: int, support: dict[int, set[int]],
) -> list[dict[str, Any]]:
    rows = []
    for it in items:
        if not it["scored"]:
            continue
        t0 = time.perf_counter()
        hits = retriever.search(it[form], limit=k)
        latency_ms = (time.perf_counter() - t0) * 1000
        rows.append({
            "id": it["id"], "family": it["family"], "n_hits": len(hits), "latency_ms": latency_ms,
            **score_query(hits, set(it["target_claims"]), set(it["target_papers"]), k,
                          {f: support[f] for f in it["target_findings"]}),
        })
    return rows


def summarize(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    lat = sorted(r["latency_ms"] for r in rows)
    return {
        "n": len(rows),
        **{m: statistics.fmean(r[m] for r in rows) for m in METRICS},
        "zero_hit_queries": sum(r["n_hits"] == 0 for r in rows),
        "latency_ms_p50": statistics.median(lat),
        "latency_ms_p95": lat[min(len(lat) - 1, round(0.95 * (len(lat) - 1)))],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", default="eval/p6_retrieval_set.json")
    parser.add_argument("--hub", required=True, help="read-only hub snapshot; its sha256 must match the set's")
    parser.add_argument("--arm", choices=["fts5", "vec"], required=True)
    parser.add_argument("--index", help="vec: the index file eval/p6_embed.py built")
    parser.add_argument("--kinds", default="claim,method,prose", help="vec: corpus scope (O8)")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)

    raw = Path(args.set).read_bytes()
    doc = json.loads(raw)
    assert_base_hash(args.hub, doc["hub_base_sha256"])
    # immutable=1: no locks, no -shm/-wal writes; the base stays byte-identical (D136).
    hub_uri = f"file:{args.hub}?mode=ro&immutable=1"
    retriever: Retriever
    if args.arm == "fts5":
        conn = sqlite3.connect(hub_uri, uri=True)
        conn.row_factory = sqlite3.Row
        retriever = Fts5Retriever(conn)
    else:
        conn = sqlite3.connect(f"file:{args.index}?mode=ro", uri=True)
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        conn.execute("ATTACH DATABASE ? AS hub", (hub_uri,))
        conn.row_factory = sqlite3.Row
        index_hash = conn.execute("SELECT value FROM meta WHERE key = 'hub_base_sha256'").fetchone()[0]
        if index_hash != doc["hub_base_sha256"]:
            raise SystemExit(f"index built on hub {index_hash}, set expects {doc['hub_base_sha256']}")
        retriever = VecRetriever(conn, kinds=frozenset(args.kinds.split(",")))
    k = doc["k"]
    with sqlite3.connect(hub_uri, uri=True) as hub:
        support: dict[int, set[int]] = {}
        for finding_id, claim_id in hub.execute("SELECT finding_id, claim_id FROM finding_claim"):
            support.setdefault(finding_id, set()).add(claim_id)

    result: dict[str, Any] = {
        "retriever": retriever.name, "set_version": hashlib.sha256(raw).hexdigest()[:16],
        "hub_base_sha256": doc["hub_base_sha256"], "k": k, "code_rev": code_rev(),
        "created_at": datetime.now(UTC).isoformat(), "forms": {},
    }
    for form in QUERY_FORMS:
        rows = run_arm(retriever, doc["items"], form, k, support)
        by_family = {f: summarize([r for r in rows if r["family"] == f]) for f in sorted({r["family"] for r in rows})}
        result["forms"][form] = {"all": summarize(rows), "by_family": by_family, "rows": rows}
        log.info("%s/%s: %s", retriever.name, form, result["forms"][form]["all"])

    conn.close()
    assert_base_hash(args.hub, doc["hub_base_sha256"])
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
