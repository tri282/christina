"""The `Retriever` seam (D23) and its one P0 implementation, FTS5 in `hub.db`.

P6 adds an arm beside this, never replaces it; `retriever` is answer-affecting and stamped on the
run, so arms are never pooled. See docs/02-provider-seam.md.
"""

from __future__ import annotations

import array
import dataclasses
import hashlib
import json
import math
import re
import sqlite3
import sys
from typing import Protocol, runtime_checkable

from src.hub.embed import query_template_for
from src.hub.models import Hit

_TOKEN = re.compile(r"[^\s]+")

#: Open or dropped holds; one definition, every retrieval and listing path (D187). Here, not in
#: `read.py`, because `read.py` imports this module.
#: Joined on sha256 too: paper ids are reused after `ingest --replace`, a hold belongs to its bytes.
EXCLUDED_PAPERS = (
    "SELECT h.paper_id FROM paper_hold h JOIN paper p ON p.id = h.paper_id AND p.sha256 = h.paper_sha256"
    " WHERE h.decision IS NULL OR h.decision = 'drop'"
)

# bm25 ordering is ASC: FTS5 multiplies by -1, so a better match is numerically smaller (P0-F1).
# No column weights -- they are positional over UNINDEXED columns too and a bad list is accepted
# silently (P0-F2). No score threshold -- bm25 hits an IDF floor on common terms.
_SEARCH = """
WITH hits AS (
    SELECT kind, ref_id, paper_id, text, bm25(spine_fts) AS score
    FROM spine_fts
    WHERE spine_fts MATCH :match AND (:kind IS NULL OR kind = :kind)
      AND (:paper_id IS NULL OR paper_id = :paper_id)
      AND paper_id NOT IN (""" + EXCLUDED_PAPERS + """)
    ORDER BY bm25(spine_fts)
    LIMIT :limit
)
SELECT h.kind, h.ref_id, h.paper_id, h.text, h.score,
       s.id AS span_id, s.locator, s.locator_kind, c.kind AS claim_kind
FROM hits h
LEFT JOIN claim  c ON h.kind = 'claim'  AND c.id = CAST(h.ref_id AS INTEGER)
LEFT JOIN method m ON h.kind = 'method' AND m.id = CAST(h.ref_id AS INTEGER)
LEFT JOIN span   s ON s.id = COALESCE(c.span_id, m.span_id)
ORDER BY h.score
"""


@runtime_checkable
class Retriever(Protocol):
    name: str

    def search(
        self, query: str, kind: str | None = None, limit: int = 10, paper_id: int | None = None,
    ) -> list[Hit]: ...


def to_fts5_query(text: str) -> str:
    """Quote each token so a query is matched as bare terms, not parsed as an FTS5 expression.

    Unquoted, `retrieval-augmented` raises and `foo*`, `^foo`, `NEAR(a b, 5)` silently change
    meaning (P0-F3). Query text arrives from MCP tool arguments, so it is untrusted input.
    """
    tokens = [t.replace('"', '""') for t in _TOKEN.findall(text)]
    return " ".join(f'"{t}"' for t in tokens)


class Fts5Retriever:
    """FTS5 over `spine_fts`. Takes a connection; never opens one."""

    name = "fts5"

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def search(
        self, query: str, kind: str | None = None, limit: int = 10, paper_id: int | None = None,
    ) -> list[Hit]:
        match = to_fts5_query(query)
        if not match:
            return []

        rows = self._conn.execute(
            _SEARCH, {"match": match, "kind": kind, "limit": limit, "paper_id": paper_id}
        ).fetchall()
        return [
            Hit(
                kind=r["kind"],
                ref_id=str(r["ref_id"]),
                paper_id=r["paper_id"],
                span_id=r["span_id"],
                text=r["text"],
                locator=r["locator"],
                locator_kind=r["locator_kind"],
                score=r["score"],
                claim_kind=r["claim_kind"],
            )
            for r in rows
        ]


# `doc`/`doc_vec`/`query` live in the index file; the hub is attached read-only as `hub` for the
# same span join FTS5 does. Brute-force KNN over every row, then filter: at this scale (~700 rows,
# §IV.5) a filtered scan is cheaper than vec0 metadata columns are to reason about.
_VEC_SEARCH = """
WITH knn AS (
    SELECT rowid, distance FROM doc_vec WHERE embedding MATCH :vec AND k = :n
)
SELECT d.kind, d.ref_id, d.paper_id, d.text, knn.distance AS score,
       s.id AS span_id, s.locator, s.locator_kind, c.kind AS claim_kind
FROM knn
JOIN doc d ON d.rowid = knn.rowid
LEFT JOIN hub.claim  c ON d.kind = 'claim'  AND c.id = CAST(d.ref_id AS INTEGER)
LEFT JOIN hub.method m ON d.kind = 'method' AND m.id = CAST(d.ref_id AS INTEGER)
LEFT JOIN hub.span   s ON s.id = COALESCE(c.span_id, m.span_id)
WHERE d.kind IN (SELECT value FROM json_each(:kinds))
  AND (:kind IS NULL OR d.kind = :kind)
  AND (:paper_id IS NULL OR d.paper_id = :paper_id)
ORDER BY knn.distance
LIMIT :limit
"""


class VecRetriever:
    """`sqlite-vec` KNN over a prebuilt index file (P6). Queries must be pre-embedded into its `query`
    table: `src/hub/` makes no model call (P6-F2, G23), so an unseen query raises `KeyError`.

    `kinds` scopes the corpus (`O8`: spine rows, findings, or both) and is part of `name`.
    """

    def __init__(self, conn: sqlite3.Connection, *, kinds: frozenset[str]) -> None:
        self._conn = conn
        self._kinds = kinds
        model = conn.execute("SELECT value FROM meta WHERE key = 'model'").fetchone()[0]
        self.name = f"vec:{model}:{'+'.join(sorted(kinds))}"
        self._n = conn.execute("SELECT count(*) FROM doc").fetchone()[0]

    def search(
        self, query: str, kind: str | None = None, limit: int = 10, paper_id: int | None = None,
    ) -> list[Hit]:
        row = self._conn.execute("SELECT embedding FROM query WHERE text = ?", (query,)).fetchone()
        if row is None:
            raise KeyError(f"query not pre-embedded: {query!r}")
        rows = self._conn.execute(_VEC_SEARCH, {
            "vec": row[0], "n": self._n, "kinds": json.dumps(sorted(self._kinds)),
            "kind": kind, "paper_id": paper_id, "limit": limit,
        }).fetchall()
        return [
            Hit(
                kind=r["kind"], ref_id=str(r["ref_id"]), paper_id=r["paper_id"], span_id=r["span_id"],
                text=r["text"], locator=r["locator"], locator_kind=r["locator_kind"], score=r["score"],
                claim_kind=r["claim_kind"],
            )
            for r in rows
        ]


class HubUnavailable(RuntimeError):
    """Raised by `DenseRetriever` when its snapshot is missing or stale coverage over the live
    hub (D157: fail closed, never a silent fallback to a narrower result)."""


_DENSE_ROWS = """
SELECT e.kind, e.ref_id, e.paper_id, e.content_sha256, e.vector, e.dims,
       f.text AS text,
       s.id AS span_id, s.locator, s.locator_kind, c.kind AS claim_kind
FROM embedding e
JOIN spine_fts f ON f.kind = e.kind AND f.paper_id = e.paper_id AND CAST(f.ref_id AS TEXT) = e.ref_id
LEFT JOIN claim  c ON e.kind = 'claim'  AND c.id = CAST(e.ref_id AS INTEGER)
LEFT JOIN method m ON e.kind = 'method' AND m.id = CAST(e.ref_id AS INTEGER)
LEFT JOIN span   s ON s.id = COALESCE(c.span_id, m.span_id)
WHERE e.model = :model AND e.doc_template = :doc_template
"""


class _DenseRow:
    __slots__ = ("claim_kind", "kind", "locator", "locator_kind", "paper_id", "ref_id", "sha", "span_id", "text", "vec")

    def __init__(self, r: sqlite3.Row, vec: array.array) -> None:
        self.kind = r["kind"]
        self.ref_id = str(r["ref_id"])
        self.paper_id = r["paper_id"]
        self.sha = r["content_sha256"]
        self.vec = vec
        self.text = r["text"]
        self.span_id = r["span_id"]
        self.locator = r["locator"]
        self.locator_kind = r["locator_kind"]
        self.claim_kind = r["claim_kind"]


class DenseRetriever:
    """Stdlib cosine search over the hub's `embedding` table (D157). No sqlite extension loaded;
    the query vector is produced elsewhere (`retrieve.embed`, executor-issued, D155) and handed to
    `search_vector`. Fails closed - `HubUnavailable` - on any coverage gap between the loaded
    snapshot and the live spine, checked on every call so a row changed after construction is
    caught, not served stale.
    """

    def __init__(self, conn: sqlite3.Connection, model: str, doc_template: str) -> None:
        if sys.byteorder != "little":
            raise RuntimeError("DenseRetriever assumes little-endian float32 storage")
        self._conn = conn
        self._model = model
        self._doc_template = doc_template
        self._rows = self._load()
        self.model = model
        self.name = dense_name(model)
        #: Prepended to every query before it is embedded, as P6 measured it (P6-F13).
        self.query_template = query_template_for(model)

    def _load(self) -> list[_DenseRow]:
        rows = self._conn.execute(
            _DENSE_ROWS, {"model": self._model, "doc_template": self._doc_template}
        ).fetchall()
        out = []
        for r in rows:
            vec = array.array("f")
            vec.frombytes(r["vector"])
            if len(vec) != r["dims"]:
                raise HubUnavailable(f"embedding dims mismatch for {r['kind']}:{r['ref_id']}")
            out.append(_DenseRow(r, _normalise(vec)))
        return out

    def _check_coverage(self) -> None:
        """Fail closed if the live spine has drifted from the loaded snapshot: a spine row with no
        matching snapshot entry, a snapshot row whose sha no longer matches the live text, or a
        snapshot row whose spine row no longer exists."""
        live = self._conn.execute(
            "SELECT kind, paper_id, ref_id, text FROM spine_fts"
        ).fetchall()
        snapshot = {(r.kind, r.paper_id, r.ref_id): r.sha for r in self._rows}
        missing = 0
        for r in live:
            sha = hashlib.sha256(r["text"].encode("utf-8")).hexdigest()
            if snapshot.get((r["kind"], r["paper_id"], str(r["ref_id"]))) != sha:
                missing += 1
        # A snapshot row whose spine row was deleted would still be served, text included (D157).
        deleted = len(snapshot.keys() - {(r["kind"], r["paper_id"], str(r["ref_id"])) for r in live})
        if missing or deleted:
            raise HubUnavailable(
                f"hub_unavailable: embedding coverage {len(live) - missing}/{len(live)}, "
                f"{deleted} deleted since load"
            )

    def search_vector(
        self, vec: array.array, kind: str | None, limit: int, paper_id: int | None,
    ) -> list[Hit]:
        self._check_coverage()
        excluded = {row[0] for row in self._conn.execute(EXCLUDED_PAPERS)}
        q = _normalise(vec)
        scored = sorted(
            (
                (1.0 - _dot(q, r.vec), r)
                for r in self._rows
                if (kind is None or r.kind == kind) and (paper_id is None or r.paper_id == paper_id)
                and r.paper_id not in excluded
            ),
            key=lambda pair: pair[0],
        )
        return [
            Hit(
                kind=r.kind, ref_id=r.ref_id, paper_id=r.paper_id, span_id=r.span_id, text=r.text,
                locator=r.locator, locator_kind=r.locator_kind, score=score, claim_kind=r.claim_kind,
            )
            for score, r in scored[:limit]
        ]


def dense_name(model: str) -> str:
    """`run.retriever` for a `DenseRetriever` over `model`."""
    return f"vec:{model}:claim+method+prose"


def hybrid_name(rrf_k: int, pool: int, model: str) -> str:
    """`run.retriever` for a `HybridRetriever` (D183, verbatim)."""
    return f"hybrid:rrf:k={rrf_k}:pool={pool}:fts5+vec:{model}"


class HybridRetriever:
    """Rank RRF over the FTS5 and dense halves (D183). `Hit.score` is the fused score, larger-better,
    never comparable to bm25 or cosine. One side empty is fine; the other side's ranks stand. Both
    halves apply `EXCLUDED_PAPERS` and the filters before fusion; the dense half fails closed."""

    def __init__(self, fts5: Fts5Retriever, dense: DenseRetriever, *, rrf_k: int, pool: int) -> None:
        self._fts5 = fts5
        self._dense = dense
        self._k = rrf_k
        self._pool = pool
        self.query_template = dense.query_template
        self.name = hybrid_name(rrf_k, pool, dense.model)

    def search_fused(
        self, query: str, vec: array.array, *, kind: str | None, limit: int, paper_id: int | None,
    ) -> list[Hit]:
        halves = (
            self._fts5.search(query, kind=kind, limit=self._pool, paper_id=paper_id),
            self._dense.search_vector(vec, kind, self._pool, paper_id),
        )
        score: dict[tuple[str, str], float] = {}
        first: dict[tuple[str, str], Hit] = {}
        for hits in halves:
            for rank, h in enumerate(hits, start=1):
                key = (h.kind, h.ref_id)
                score[key] = score.get(key, 0.0) + 1.0 / (self._k + rank)
                first.setdefault(key, h)
        order = sorted(score, key=lambda key: (-score[key], key))
        return [dataclasses.replace(first[key], score=score[key]) for key in order[:limit]]


def _normalise(vec: array.array) -> array.array:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0.0:
        return array.array("f", vec)
    return array.array("f", (x / norm for x in vec))


def _dot(a: array.array, b: array.array) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))
