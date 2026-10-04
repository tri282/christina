"""Embedding row writes for the `embedding` table: no provider import (invariant 1).

Row content and the per-model doc template, keyed `(model, kind, paper_id, ref_id)`. See P8-D4,
D157, D158, docs/04-data-model.md.
"""

from __future__ import annotations

import array
import hashlib
import sqlite3
from datetime import UTC, datetime
from typing import Any, NamedTuple, Protocol

#: (document prefix, query prefix) per model, copied from eval/p6_embed.py:33-40 (P6-F6). A model
#: with no row refuses rather than silently embedding untemplated text.
TEMPLATES: dict[str, tuple[str, str]] = {
    "nvidia/nemotron-3-embed-1b:free": ("passage: ", "query: "),
    "baai/bge-base-en-v1.5": ("", "Represent this sentence for searching relevant passages: "),
    "baai/bge-m3": ("", ""),
    "qwen/qwen3-embedding-8b": (
        "", "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:",
    ),
}


def doc_template_for(model: str) -> str:
    if model not in TEMPLATES:
        raise ValueError(f"no embedding template for model {model!r}")
    return TEMPLATES[model][0]


def query_template_for(model: str) -> str:
    if model not in TEMPLATES:
        raise ValueError(f"no embedding template for model {model!r}")
    return TEMPLATES[model][1]


class StaleRow(NamedTuple):
    kind: str
    ref_id: str
    paper_id: int
    text: str
    content_sha256: str


def missing_or_stale(
    conn: sqlite3.Connection, model: str, doc_template: str, paper_id: int | None = None,
) -> list[StaleRow]:
    """Spine rows with no embedding row for `(model, doc_template)`, or whose `content_sha256` no
    longer matches the spine text - stale or missing only, so a fill is idempotent (D158). SQLite
    has no builtin sha256, so the comparison runs in Python. `paper_id` narrows to one paper (D217)."""
    rows = conn.execute(
        """
        SELECT f.kind, f.ref_id, f.paper_id, f.text, e.content_sha256 AS existing_sha
        FROM spine_fts f
        LEFT JOIN embedding e
          ON e.model = :model AND e.kind = f.kind AND e.paper_id = f.paper_id
         AND e.ref_id = CAST(f.ref_id AS TEXT) AND e.doc_template = :doc_template
        WHERE :paper_id IS NULL OR f.paper_id = :paper_id
        """,
        {"model": model, "doc_template": doc_template, "paper_id": paper_id},
    ).fetchall()
    stale = []
    for r in rows:
        sha = hashlib.sha256(r["text"].encode("utf-8")).hexdigest()
        if r["existing_sha"] != sha:
            stale.append(StaleRow(r["kind"], str(r["ref_id"]), r["paper_id"], r["text"], sha))
    return stale


def upsert_embeddings(
    conn: sqlite3.Connection, model: str, doc_template: str, rows: list[StaleRow], vectors: list[array.array]
) -> None:
    """Write one row per `(row, vector)`, committed as one batch (D158: idempotent, so a partial
    fill just leaves the rest missing for the next invocation)."""
    if len(rows) != len(vectors):
        raise ValueError(f"{len(rows)} rows but {len(vectors)} vectors")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            """
            INSERT INTO embedding (model, kind, ref_id, paper_id, content_sha256, doc_template, dims, vector, created_at)
            VALUES (:model, :kind, :ref_id, :paper_id, :sha, :doc_template, :dims, :vector, :created_at)
            ON CONFLICT (model, kind, paper_id, ref_id) DO UPDATE SET
                content_sha256 = excluded.content_sha256, doc_template = excluded.doc_template,
                dims = excluded.dims, vector = excluded.vector, created_at = excluded.created_at
            """,
            [
                {
                    "model": model, "kind": r.kind, "ref_id": r.ref_id, "paper_id": r.paper_id,
                    "sha": r.content_sha256, "doc_template": doc_template, "dims": len(v),
                    "vector": v.tobytes(), "created_at": now,
                }
                for r, v in zip(rows, vectors, strict=True)
            ],
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


class EmbedExecutor(Protocol):
    """The one shape `embed_missing` needs from `Executor` (`src/mediation/executor.py`), named
    here instead of imported: `src/hub/` takes no provider or mediation import (invariant 1)."""

    async def call(
        self, node: str, tool: str, args: dict[str, Any], *, worker_idx: int | None = None
    ) -> Any: ...


#: Texts per `model.embed` call (D158): 605 rows at 32 fits well under the fill's `--max-steps`.
_BATCH_SIZE = 32


async def embed_missing(
    conn: sqlite3.Connection, executor: EmbedExecutor, model: str, *, node: str,
    paper_id: int | None = None, batch_size: int = _BATCH_SIZE,
) -> int:
    """Fill every spine row (or one paper's, D217) missing or stale for `model` (D158): one committed
    `upsert_embeddings` batch per `model.embed` call issued as `node`, which names the caller's own
    capability row, so a budget trip or an interrupt leaves the batches already
    committed in place and the rest missing for the next, idempotent invocation."""
    template = doc_template_for(model)
    rows = missing_or_stale(conn, model, template, paper_id)
    filled = 0
    for i in range(0, len(rows), batch_size):
        batch = rows[i : i + batch_size]
        texts = [template + row.text for row in batch]
        vectors = await executor.call(node, "model.embed", {"texts": texts})
        upsert_embeddings(conn, model, template, batch, [array.array("f", v) for v in vectors])
        filled += len(batch)
    return filled
