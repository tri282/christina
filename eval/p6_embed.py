"""P6 B4: embed the hub snapshot's spine rows and findings plus the retrieval set's queries into a
`sqlite-vec` index file that `VecRetriever` reads. Offline batch, outside the executor (P6-F2, G23).

See docs/06-evaluation.md §III and docs/02-provider-seam.md §VI.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import sqlite_vec

from eval.ab_set import assert_base_hash
from src.cli import code_rev
from src.providers.contract import Capabilities
from src.providers.limits import RateLimiter
from src.providers.openai_compat import OpenAICompatProvider
from src.providers.pricing import RateCard

log = logging.getLogger(__name__)

BASE_URL = "https://openrouter.ai/api/v1"
#: (document prefix, query prefix) per model, verbatim from each model card; the endpoint adds none
#: (P6-F6). Answer-affecting: stamped in `meta`. A model without a row cannot be built.
TEMPLATES: dict[str, tuple[str, str]] = {
    "nvidia/nemotron-3-embed-1b:free": ("passage: ", "query: "),
    "baai/bge-base-en-v1.5": ("", "Represent this sentence for searching relevant passages: "),
    "baai/bge-m3": ("", ""),
    "qwen/qwen3-embedding-8b": (
        "", "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:",
    ),
}
#: How a finding is rendered for embedding. Answer-affecting: stamped in `meta`.
FINDING_TEMPLATE = "{title}. {text}"

_CAPS = Capabilities(
    structured_output="none", tool_calling="none", streaming=False,
    max_context_tokens=32_768, max_output_tokens=0, rate_limit_signal="retry_after",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS doc (
    rowid INTEGER PRIMARY KEY, kind TEXT NOT NULL, ref_id TEXT NOT NULL, paper_id INTEGER NOT NULL,
    text TEXT NOT NULL, embedded INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS query (text TEXT PRIMARY KEY, embedding BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS batch_log (
    seq INTEGER PRIMARY KEY, target TEXT NOT NULL, n INTEGER NOT NULL, prompt_tokens INTEGER NOT NULL,
    usd_notional REAL, upstream TEXT, created_at TEXT NOT NULL
);
"""


def hub_docs(hub: sqlite3.Connection) -> list[tuple[str, str, int, str]]:
    """Every `spine_fts` row plus every finding, as (kind, ref_id, paper_id, text), stable order."""
    rows = [tuple(r) for r in hub.execute("SELECT kind, ref_id, paper_id, text FROM spine_fts ORDER BY rowid")]
    rows += [
        ("finding", str(r[0]), r[1], FINDING_TEMPLATE.format(title=r[2], text=r[3]) if r[2] else r[3])
        for r in hub.execute("SELECT id, paper_id, title, text FROM finding ORDER BY id")
    ]
    return rows  # type: ignore[return-value]


async def build(args: argparse.Namespace) -> None:
    raw = Path(args.set).read_bytes()
    doc = json.loads(raw)
    assert_base_hash(args.hub, doc["hub_base_sha256"])
    hub = sqlite3.connect(f"file:{args.hub}?mode=ro&immutable=1", uri=True)
    docs = hub_docs(hub)
    hub.close()
    queries = sorted({it[f] for it in doc["items"] if it["scored"] for f in ("question", "keywords")})

    doc_prefix, query_prefix = TEMPLATES[args.model]
    routing = None
    if args.upstream is not None:
        # Pinned, no fallback: one index never mixes hosts (quantization differs per host, P6-F12).
        routing = {"order": [args.upstream], "allow_fallbacks": False, "zdr": True}
    card = RateCard.load(args.rate_card, warn_after_days=30)
    provider = OpenAICompatProvider(
        name="openrouter", model=args.model, base_url=BASE_URL, api_key=os.environ["OPENROUTER_API_KEY"],
        caps=_CAPS, authority_role="user",
        limiter=RateLimiter(rpm=args.rpm, tpm=args.tpm, rpd=args.rpd, bills_reservation=False),
        rate_card=card, user_agent="christina/0.1 (+https://github.com/tri282)", timeout_s=120.0,
        metered=args.metered, max_attempts=3,
    )

    out = sqlite3.connect(args.out)
    out.enable_load_extension(True)
    sqlite_vec.load(out)
    out.enable_load_extension(False)
    out.executescript(_SCHEMA)
    if out.execute("SELECT count(*) FROM doc").fetchone()[0] == 0:
        out.executemany("INSERT INTO doc (kind, ref_id, paper_id, text) VALUES (?, ?, ?, ?)", docs)
    elif out.execute("SELECT count(*) FROM doc").fetchone()[0] != len(docs):
        raise SystemExit(f"{args.out} holds a different corpus; delete it to rebuild")
    meta = {
        "model": args.model, "provider": "openrouter", "doc_prefix": doc_prefix, "query_prefix": query_prefix,
        "upstream_pin": args.upstream or "",
        "finding_template": FINDING_TEMPLATE, "hub_base_sha256": doc["hub_base_sha256"],
        "set_version": hashlib.sha256(raw).hexdigest()[:16], "rate_card": card.rate_card,
    }
    for k, v in meta.items():
        prior = out.execute("SELECT value FROM meta WHERE key = ?", (k,)).fetchone()
        if prior is not None and prior[0] != v:
            raise SystemExit(f"{args.out} was built with {k}={prior[0]!r}, not {v!r}")
        out.execute("INSERT OR IGNORE INTO meta VALUES (?, ?)", (k, v))
    out.commit()

    async def embed(texts: list[str], target: str) -> list[list[float]]:
        e = await provider.embed(texts, routing=routing)
        if args.upstream is not None and (e.upstream or "").lower() != args.upstream.lower():
            raise SystemExit(f"served by {e.upstream!r}, pinned {args.upstream!r}; nothing written for this batch")
        out.execute(
            "INSERT INTO batch_log (target, n, prompt_tokens, usd_notional, upstream, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (target, len(texts), e.usage.prompt_tokens, e.usage.cost.usd_notional, e.upstream, datetime.now(UTC).isoformat()),
        )
        return e.vectors

    # Resumable per batch: the free tier caps requests per day, so a rerun re-sends only what is missing.
    todo = out.execute("SELECT rowid, text FROM doc WHERE embedded = 0 ORDER BY rowid").fetchall()
    for i in range(0, len(todo), args.batch):
        chunk = todo[i : i + args.batch]
        vectors = await embed([doc_prefix + t for _, t in chunk], "doc")
        if out.execute("SELECT count(*) FROM meta WHERE key = 'dims'").fetchone()[0] == 0:
            out.execute("INSERT INTO meta VALUES ('dims', ?)", (str(len(vectors[0])),))
            out.execute(f"CREATE VIRTUAL TABLE doc_vec USING vec0(embedding float[{len(vectors[0])}] distance_metric=cosine)")
        for (rowid, _), vec in zip(chunk, vectors, strict=True):
            out.execute("INSERT INTO doc_vec (rowid, embedding) VALUES (?, ?)", (rowid, sqlite_vec.serialize_float32(vec)))
            out.execute("UPDATE doc SET embedded = 1 WHERE rowid = ?", (rowid,))
        out.commit()
        log.info("docs %d/%d", min(i + args.batch, len(todo)), len(todo))

    missing = [q for q in queries if out.execute("SELECT 1 FROM query WHERE text = ?", (q,)).fetchone() is None]
    for i in range(0, len(missing), args.batch):
        chunk = missing[i : i + args.batch]
        vectors = await embed([query_prefix + q for q in chunk], "query")
        out.executemany("INSERT INTO query VALUES (?, ?)", [(q, sqlite_vec.serialize_float32(v)) for q, v in zip(chunk, vectors, strict=True)])
        out.commit()

    tokens, usd, n = out.execute("SELECT sum(prompt_tokens), sum(usd_notional), count(*) FROM batch_log").fetchone()
    upstreams = [r[0] for r in out.execute("SELECT DISTINCT upstream FROM batch_log")]
    out.execute("INSERT OR REPLACE INTO meta VALUES ('code_rev', ?)", (code_rev(),))
    out.commit()
    out.close()
    assert_base_hash(args.hub, doc["hub_base_sha256"])
    log.info("done: %d docs, %d queries, %d requests, %s prompt tokens, usd_notional %s, upstream %s",
             len(docs), len(queries), n, tokens, usd, upstreams)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", default="eval/p6_retrieval_set.json")
    parser.add_argument("--hub", required=True)
    parser.add_argument("--model", required=True, choices=sorted(TEMPLATES))
    parser.add_argument("--upstream", help="pin one upstream host, no fallback, ZDR (e.g. deepinfra)")
    parser.add_argument("--out", required=True, help="index file; resumed if it exists")
    parser.add_argument("--rate-card", default="pricing/openrouter-embeddings-2026-09-27.json")
    parser.add_argument("--batch", type=int, required=True)
    # No defaults on a shared limiter (CLAUDE.md): the free tier's published values are the operator's to pass.
    parser.add_argument("--rpm", type=int, required=True)
    parser.add_argument("--tpm", type=int, required=True)
    parser.add_argument("--rpd", type=int, required=True)
    parser.add_argument("--metered", action=argparse.BooleanOptionalAction, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    asyncio.run(build(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
