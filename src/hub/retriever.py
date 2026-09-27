"""The `Retriever` seam (D23) and its one P0 implementation, FTS5 in `hub.db`.

P6 adds an arm beside this, never replaces it; `retriever` is answer-affecting and stamped on the
run, so arms are never pooled. See docs/02-provider-seam.md.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Protocol, runtime_checkable

from src.hub.models import Hit

_TOKEN = re.compile(r"[^\s]+")

# bm25 ordering is ASC: FTS5 multiplies by -1, so a better match is numerically smaller (P0-F1).
# No column weights -- they are positional over UNINDEXED columns too and a bad list is accepted
# silently (P0-F2). No score threshold -- bm25 hits an IDF floor on common terms.
_SEARCH = """
WITH hits AS (
    SELECT kind, ref_id, paper_id, text, bm25(spine_fts) AS score
    FROM spine_fts
    WHERE spine_fts MATCH :match AND (:kind IS NULL OR kind = :kind)
      AND (:paper_id IS NULL OR paper_id = :paper_id)
    ORDER BY bm25(spine_fts)
    LIMIT :limit
)
SELECT h.kind, h.ref_id, h.paper_id, h.text, h.score,
       s.id AS span_id, s.locator, s.locator_kind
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
       s.id AS span_id, s.locator, s.locator_kind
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
            )
            for r in rows
        ]
