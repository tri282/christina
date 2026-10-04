"""Read side of the hub, including the span resolver every citation verifies through.

No writes reachable from here. See docs/04-data-model.md.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from src.hub.models import (
    Claim,
    ClaimDetail,
    DigestFinding,
    KeystoneViolation,
    MethodDetail,
    Paper,
    PaperDetail,
    PaperSummary,
    Span,
    SpanDetail,
    SupportClaim,
)
from src.hub.retriever import EXCLUDED_PAPERS, to_fts5_query

#: `src/providers/arxiv.py`'s `_ID` without its version suffix; the hub never imports providers, and a
#: test pins the two patterns together.
BASE_ARXIV_ID = r"\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Za-z][A-Za-z-]*)?/\d{7}"
#: A paper's `source_id` is the operator's target, possibly prefixed (`arxiv:`, an abs URL) or versioned.
_SOURCE_ID = re.compile(rf"({BASE_ARXIV_ID})(?:v\d+)?$")
_SHA256 = re.compile(r"[0-9a-f]{64}")

#: D61's reader order: problem, then approach, result, limitation.
_ROLE_RANK = {"problem": 0, "approach": 1, "result": 2, "limitation": 3}


def resolve_span(conn: sqlite3.Connection, span_id: int) -> str:
    """Return the span's text sliced live out of `doc_text`, asserting it equals the stored text.

    The one primitive everything downstream rests on (D21): a citation is verified here, never
    against a re-parse of the source file.
    """
    row = conn.execute(
        "SELECT s.char_start, s.char_end, s.text, d.text AS doc "
        "FROM span s JOIN doc_text d ON d.paper_id = s.paper_id WHERE s.id = ?",
        (span_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"no span {span_id}")

    sliced = row["doc"][row["char_start"] : row["char_end"]]
    if sliced != row["text"]:
        raise KeystoneViolation(f"span {span_id} no longer slices its doc_text")
    return sliced


def get_paper(conn: sqlite3.Connection, paper_id: int) -> Paper | None:
    row = conn.execute("SELECT * FROM paper WHERE id = ?", (paper_id,)).fetchone()
    return _paper(row) if row else None


def get_paper_by_sha256(conn: sqlite3.Connection, sha256: str) -> Paper | None:
    row = conn.execute("SELECT * FROM paper WHERE sha256 = ?", (sha256,)).fetchone()
    return _paper(row) if row else None


def get_spans(conn: sqlite3.Connection, paper_id: int) -> list[Span]:
    rows = conn.execute(
        "SELECT * FROM span WHERE paper_id = ? ORDER BY char_start", (paper_id,)
    ).fetchall()
    return [
        Span(
            id=r["id"],
            paper_id=r["paper_id"],
            locator_kind=r["locator_kind"],
            locator=r["locator"],
            char_start=r["char_start"],
            char_end=r["char_end"],
            text=r["text"],
        )
        for r in rows
    ]


def get_claims(conn: sqlite3.Connection, paper_id: int) -> list[Claim]:
    rows = conn.execute("SELECT * FROM claim WHERE paper_id = ? ORDER BY id", (paper_id,)).fetchall()
    return [
        Claim(id=r["id"], paper_id=r["paper_id"], text=r["text"], kind=r["kind"], span_id=r["span_id"])
        for r in rows
    ]


def get_doc_text(conn: sqlite3.Connection, paper_id: int) -> str | None:
    row = conn.execute("SELECT text FROM doc_text WHERE paper_id = ?", (paper_id,)).fetchone()
    return row["text"] if row else None


def is_suspect(conn: sqlite3.Connection, span_id: int) -> bool:
    row = conn.execute("SELECT 1 FROM suspect_span WHERE span_id = ? LIMIT 1", (span_id,)).fetchone()
    return row is not None


def get_span_detail(conn: sqlite3.Connection, span_id: int) -> SpanDetail | None:
    row = conn.execute("SELECT * FROM span WHERE id = ?", (span_id,)).fetchone()
    if row is None:
        return None
    return SpanDetail(
        id=row["id"], paper_id=row["paper_id"], locator_kind=row["locator_kind"], locator=row["locator"],
        char_start=row["char_start"], char_end=row["char_end"], text=row["text"],
        suspect=is_suspect(conn, row["id"]),
    )


def get_claim_detail(conn: sqlite3.Connection, claim_id: int) -> ClaimDetail | None:
    row = conn.execute(
        "SELECT c.*, s.locator AS locator FROM claim c JOIN span s ON s.id = c.span_id WHERE c.id = ?",
        (claim_id,),
    ).fetchone()
    if row is None:
        return None
    finding_row = conn.execute(
        "SELECT finding_id FROM finding_claim WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    return ClaimDetail(
        id=row["id"], paper_id=row["paper_id"], text=row["text"], kind=row["kind"], span_id=row["span_id"],
        char_start=row["char_start"], char_end=row["char_end"], locator=row["locator"],
        suspect=is_suspect(conn, row["span_id"]),
        finding_id=finding_row["finding_id"] if finding_row else None,
    )


def get_methods(conn: sqlite3.Connection, paper_id: int) -> list[MethodDetail]:
    rows = conn.execute(
        "SELECT m.*, s.locator AS locator FROM method m JOIN span s ON s.id = m.span_id "
        "WHERE m.paper_id = ? ORDER BY m.id",
        (paper_id,),
    ).fetchall()
    return [
        MethodDetail(id=r["id"], name=r["name"], description=r["description"], span_id=r["span_id"],
                     suspect=is_suspect(conn, r["span_id"]))
        for r in rows
    ]


def get_paper_detail(conn: sqlite3.Connection, paper_id: int) -> PaperDetail | None:
    paper = get_paper(conn, paper_id)
    if paper is None:
        return None
    counts = conn.execute(
        "SELECT "
        "(SELECT count(*) FROM span WHERE paper_id = :p) AS spans, "
        "(SELECT count(*) FROM claim WHERE paper_id = :p) AS claims, "
        "(SELECT count(*) FROM method WHERE paper_id = :p) AS methods, "
        "(SELECT count(*) FROM finding WHERE paper_id = :p) AS findings",
        {"p": paper_id},
    ).fetchone()
    return PaperDetail(
        paper=paper, span_count=counts["spans"], claim_count=counts["claims"],
        method_count=counts["methods"], finding_count=counts["findings"],
        methods=get_methods(conn, paper_id),
    )


def get_digest(conn: sqlite3.Connection, paper_id: int) -> list[DigestFinding]:
    """The paper's findings in D61 reader order: role rank, then the support's own earliest
    `char_start`, computed at read time (never persisted, D98)."""
    rows = conn.execute(
        "SELECT * FROM finding WHERE paper_id = ? ORDER BY id", (paper_id,)
    ).fetchall()

    findings = []
    for r in rows:
        support_rows = conn.execute(
            "SELECT fc.claim_id, c.text, c.kind, c.span_id, c.char_start, c.char_end, s.locator "
            "FROM finding_claim fc JOIN claim c ON c.id = fc.claim_id JOIN span s ON s.id = c.span_id "
            "WHERE fc.finding_id = ? ORDER BY c.char_start",
            (r["id"],),
        ).fetchall()
        support = [
            SupportClaim(
                claim_id=sr["claim_id"], text=sr["text"], kind=sr["kind"], span_id=sr["span_id"], char_start=sr["char_start"],
                char_end=sr["char_end"], locator=sr["locator"], suspect=is_suspect(conn, sr["span_id"]),
            )
            for sr in support_rows
        ]
        min_start = min((sr["char_start"] for sr in support_rows if sr["char_start"] is not None), default=0)
        findings.append((
            _ROLE_RANK.get(r["role"], len(_ROLE_RANK)),
            min_start,
            DigestFinding(
                id=r["id"], title=r["title"], kind=r["kind"], role=r["role"], text=r["text"],
                canonical_claim_id=r["canonical_claim_id"], support=support,
            ),
        ))
    findings.sort(key=lambda t: (t[0], t[1]))
    return [f for _, _, f in findings]


def verify_hub(conn: sqlite3.Connection) -> list[str]:
    """Return every integrity problem found, empty when the hub is sound.

    Called by the tests and by P0's C5 gate. Covers the full keystone equality, which no schema
    CHECK can express, and the FTS row counts, which would catch a delete path the triggers missed.
    """
    problems: list[str] = []

    bad_spans = conn.execute(
        "SELECT s.id FROM span s JOIN doc_text d ON d.paper_id = s.paper_id "
        "WHERE substr(d.text, s.char_start + 1, s.char_end - s.char_start) != s.text"
    ).fetchall()
    problems += [f"span {r['id']}: does not slice its doc_text" for r in bad_spans]

    orphans = conn.execute(
        "SELECT id FROM span WHERE paper_id NOT IN (SELECT paper_id FROM doc_text)"
    ).fetchall()
    problems += [f"span {r['id']}: paper has no doc_text" for r in orphans]

    for kind, table in (("claim", "claim"), ("method", "method"), ("prose", "prose")):
        expected = conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
        actual = conn.execute(
            "SELECT count(*) AS n FROM spine_fts WHERE kind = ?", (kind,)
        ).fetchone()["n"]
        if expected != actual:
            problems.append(f"spine_fts {kind}: {actual} rows for {expected} {table} rows")

    return problems


def _paper(row: sqlite3.Row) -> Paper:
    return Paper(
        id=row["id"],
        source=row["source"],
        source_id=row["source_id"],
        source_format=row["source_format"],
        title=row["title"],
        year=row["year"],
        sha256=row["sha256"],
        ingested_at=row["ingested_at"],
        status=row["status"],
    )


def list_papers(
    conn: sqlite3.Connection, *, limit: int, query: str | None = None, after_id: int | None = None,
) -> tuple[list[PaperSummary], int | None]:
    """One keyset page of papers by id, optionally only those `query` matches in `spine_fts`.
    Returns the page and the cursor for the next one (None on the last page)."""
    matches: dict[int, dict[str, int]] | None = None
    if query is not None:
        match = to_fts5_query(query)
        matches = {}
        if match:
            for r in conn.execute(
                "SELECT paper_id, kind, count(*) AS n FROM spine_fts WHERE spine_fts MATCH ? "
                "GROUP BY paper_id, kind",
                (match,),
            ):
                matches.setdefault(r["paper_id"], {})[r["kind"]] = r["n"]

    rows = conn.execute(
        f"SELECT id FROM paper WHERE id > ? AND id NOT IN ({EXCLUDED_PAPERS}) ORDER BY id",
        (after_id if after_id is not None else -1,),
    ).fetchall()
    ids = [r["id"] for r in rows if matches is None or r["id"] in matches]
    page, rest = ids[:limit], ids[limit:]

    summaries = []
    for paper_id in page:
        detail = get_paper_detail(conn, paper_id)
        assert detail is not None
        problems = [
            r["title"] for r in conn.execute(
                "SELECT title FROM finding WHERE paper_id = ? AND role = 'problem' ORDER BY id", (paper_id,),
            )
        ]
        summaries.append(PaperSummary(
            paper=detail.paper, claim_count=detail.claim_count, method_count=detail.method_count,
            finding_count=detail.finding_count, problems=problems,
            matches=None if matches is None else matches[paper_id],
        ))
    return summaries, (page[-1] if rest else None)


class AliasError(ValueError):
    """A malformed `aliases.json`, named with its line."""


def read_aliases(path: Path) -> dict[str, str]:
    """The operator-authored `{"<sha256>": "<base arXiv id>"}` file (D195 (iv)); an absent file is
    empty, a malformed entry refuses with its line."""
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AliasError(f"{path}:{exc.lineno}: not JSON: {exc.msg}") from None
    if not isinstance(data, dict):
        raise AliasError(f"{path}:1: not a JSON object")
    for key, value in data.items():
        if not (_SHA256.fullmatch(key) and isinstance(value, str) and re.fullmatch(BASE_ARXIV_ID, value)):
            line = next((n for n, raw in enumerate(text.splitlines(), 1) if json.dumps(key) in raw), 1)
            raise AliasError(f"{path}:{line}: malformed alias {key!r}: {value!r}")
    return data


def hub_arxiv_ids(conn: sqlite3.Connection, aliases_path: Path) -> frozenset[str]:
    """Base arXiv ids already in the hub: every `source='arxiv'` paper, held and dropped included,
    merged with the alias file (D195 (iii), (iv))."""
    ids = set(read_aliases(aliases_path).values())
    for row in conn.execute("SELECT source_id FROM paper WHERE source = 'arxiv'"):
        match = _SOURCE_ID.search(row["source_id"])
        if match is not None:
            ids.add(match.group(1))
    return frozenset(ids)
