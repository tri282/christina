"""A/B harness: the frozen question set, its version stamp, a stratified selection mask, a generic
file hash, and the hub-snapshot spine hash. See plans/christina/02-decide/d131-p5-harness.md
(D131-D134) and d135-p5-set-axis.md (D136, D140).

G9 is resolved (D140): the set's schema is `{id, question, family, expected_papers,
expected_findings, author, minutes}`, `family` is the answerability label.

G5 is resolved (D136): `snapshot_hash()` hashes exactly the one file it is given (the base
`hub.p5-base.db`); `spine_hash()` hashes the canonical rows of every table but `run`/`run_step` and
the FTS5 shadow tables, so a per-batch copy can be proven to have left the spine alone.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from src.hub.db import APPLICATION_IDS

#: D140's set schema: every question-set row must carry all seven.
REQUIRED_FIELDS: tuple[str, ...] = (
    "id", "question", "family", "expected_papers", "expected_findings", "author", "minutes",
)
#: `family` is the answerability label; no separate field (D140).
FAMILIES: frozenset[str] = frozenset({"single_paper", "cross_paper", "not_in_hub"})
#: D181 set v2: per-row slice (R regression/tuning, G gate) and expected papers keyed by sha256.
SLICES: frozenset[str] = frozenset({"R", "G"})


@dataclass(frozen=True)
class QuestionSet:
    path: Path
    #: sha256[:16] of the set file's raw bytes - moves iff the file's bytes move.
    set_version: str
    questions: tuple[dict, ...]
    #: v2 only (D181): the base the set is bound to; None for a v1 array.
    hub_base_sha256: str | None = None
    spine_hash: str | None = None

    def ids(self) -> tuple[str, ...]:
        return tuple(q["id"] for q in self.questions)

    def ids_by_family(self) -> dict[str, tuple[str, ...]]:
        by_family: dict[str, list[str]] = {}
        for q in self.questions:
            by_family.setdefault(q["family"], []).append(q["id"])
        return {family: tuple(ids) for family, ids in by_family.items()}


def load_set(path: str | Path) -> QuestionSet:
    """Load a question-set file (JSON array of objects), D140's full schema: `id, question, family,
    expected_papers, expected_findings, author, minutes`. `family` must be one of `FAMILIES`; a
    `not_in_hub` row must carry empty expectations (D140: nothing to be found). Raises `ValueError`
    on a duplicate id, a missing field, an unknown family, or a not-in-hub row with expectations - a
    set with an ambiguous row is not a fixed set."""
    p = Path(path)
    raw = p.read_bytes()
    data = json.loads(raw)
    base: dict[str, str | None] = {"hub_base_sha256": None, "spine_hash": None}
    if isinstance(data, dict):  # v2 (D181): rows bound in-file to one base
        for key in ("hub_base_sha256", "spine_hash", "rows"):
            if not data.get(key):
                raise ValueError(f"{p}: a v2 set needs {key!r}")
        base = {"hub_base_sha256": data["hub_base_sha256"], "spine_hash": data["spine_hash"]}
        rows = data["rows"]
        for row in rows:
            if row.get("slice") not in SLICES:
                raise ValueError(f"{p}: v2 row {row.get('id')!r} needs slice in {sorted(SLICES)}")
            if not isinstance(row.get("expected_paper_sha256"), list):
                raise ValueError(f"{p}: v2 row {row.get('id')!r} needs an expected_paper_sha256 list")  # noqa: TRY004 - format error, not a type-check
    else:
        rows = data
    if not isinstance(rows, list):
        raise ValueError(f"{p}: a question set must be a JSON array")  # noqa: TRY004 - format error, not a type-check
    seen: set[str] = set()
    for row in rows:
        missing = [f for f in REQUIRED_FIELDS if f not in row]
        if missing:
            raise ValueError(f"{p}: row {row.get('id')!r} missing {missing} (D140 schema): {row}")
        if row["id"] in seen:
            raise ValueError(f"{p}: duplicate id {row['id']!r}")
        seen.add(row["id"])
        if row["family"] not in FAMILIES:
            raise ValueError(f"{p}: row {row['id']!r} has unknown family {row['family']!r}")
        if row["family"] == "not_in_hub" and (row["expected_papers"] or row["expected_findings"]):
            raise ValueError(f"{p}: not_in_hub row {row['id']!r} must have empty expectations")
    return QuestionSet(path=p, set_version=hashlib.sha256(raw).hexdigest()[:16], questions=tuple(rows), **base)


def assert_set_base(qset: QuestionSet, base_path: str | Path, conn: sqlite3.Connection) -> None:
    """Refuse a v2 set measured against any base but the one it is bound to (D181); v1 passes."""
    if qset.hub_base_sha256 is None:
        return
    assert_base_hash(base_path, qset.hub_base_sha256)
    assert_spine_hash(conn, qset.spine_hash or "")


@dataclass(frozen=True)
class Mask:
    """A deterministic subset of a question set's ids (the mitya `held_out_split.py` shape: seed
    recorded, id = a content hash over the sorted selected ids plus the parameters that produced
    them, so a number can be quoted with an id that changes iff the mask does)."""

    mask_id: str
    seed: int
    fraction: float
    selected_ids: frozenset[str]


def _mask_id(selected_ids: frozenset[str], *, seed: int, fraction: float) -> str:
    blob = json.dumps(
        {"selected": sorted(selected_ids), "seed": seed, "fraction": fraction}, sort_keys=True,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def build_mask(ids: tuple[str, ...], *, seed: int, fraction: float) -> Mask:
    """Deterministic: `random.Random(seed)` shuffles the sorted id list, so the same seed
    reproduces the same mask byte-for-byte regardless of the source order (mitya precedent).
    `fraction` in (0, 1]; at least one id is always selected from a non-empty set."""
    if not 0 < fraction <= 1:
        raise ValueError("fraction must be in (0, 1]")
    ids_sorted = sorted(set(ids))
    if not ids_sorted:
        return Mask(mask_id=_mask_id(frozenset(), seed=seed, fraction=fraction), seed=seed,
                    fraction=fraction, selected_ids=frozenset())
    shuffled = list(ids_sorted)
    random.Random(seed).shuffle(shuffled)
    n = max(1, round(len(shuffled) * fraction))
    selected = frozenset(shuffled[:n])
    return Mask(mask_id=_mask_id(selected, seed=seed, fraction=fraction), seed=seed, fraction=fraction,
                selected_ids=selected)


def snapshot_hash(path: str | Path) -> str:
    """sha256 hex digest of exactly the one file given. Not a hub-wide hash, not a column, not a
    claim about what should be hashed for G5 - a caller decides what file this is."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


#: D140's floor for a family to be reported as a rate rather than a count.
MIN_PER_FAMILY = 10


@dataclass(frozen=True)
class FamilyCounts:
    """Per-family selection counts and the admissibility verdict they license (D140)."""

    selected: dict[str, int]
    admissible: dict[str, bool]


def build_stratified_mask(
    ids_by_family: dict[str, tuple[str, ...]], *, seed: int, fraction: float,
) -> tuple[Mask, FamilyCounts]:
    """`build_mask` applied independently per family (D140), so one family's
    admissibility never depends on another family's size. The combined mask id is a content hash
    over the union of every family's selection, still regenerable byte-for-byte from `seed`."""
    per_family = {family: build_mask(ids, seed=seed, fraction=fraction) for family, ids in ids_by_family.items()}
    selected = frozenset().union(*(m.selected_ids for m in per_family.values())) if per_family else frozenset()
    mask = Mask(mask_id=_mask_id(selected, seed=seed, fraction=fraction), seed=seed, fraction=fraction,
                selected_ids=selected)
    counts = {family: len(m.selected_ids) for family, m in per_family.items()}
    admissible = {family: n >= MIN_PER_FAMILY for family, n in counts.items()}
    return mask, FamilyCounts(selected=counts, admissible=admissible)


def _normalize_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


def screen_not_in_hub(
    questions: tuple[dict, ...], *, hub_rows: dict[str, tuple[tuple[int, str], ...]],
    overlap_threshold: float = 0.6,
) -> list[dict]:
    """Mechanical screen for a `not_in_hub` question (D140): flags a question
    whose normalised content words overlap a `paper.title`, `finding.text`, `claim.text` or
    `span.text` above `overlap_threshold`. `hub_rows` maps each of those four table names to its
    `(row_id, text)` pairs; a hit is returned with its source table and row id so the operator can
    read the exact row. Never an auto-decision."""
    flagged: list[dict] = []
    for q in questions:
        if q.get("family") != "not_in_hub":
            continue
        q_words = _normalize_words(q["question"])
        if not q_words:
            continue
        for table, rows in hub_rows.items():
            for row_id, text in rows:
                t_words = _normalize_words(text)
                if not t_words:
                    continue
                overlap = len(q_words & t_words) / len(q_words)
                if overlap >= overlap_threshold:
                    flagged.append({
                        "question_id": q["id"], "matched_table": table, "matched_row_id": row_id,
                        "matched_text": text, "overlap": overlap,
                    })
    return flagged


#: Tables the spine hash never covers (D136): the trace itself, and the FTS5 index (derived content
#: that hashes equal for identical rows regardless of rebuild order).
_SPINE_HASH_EXCLUDED_TABLES = frozenset({"run", "run_step"})


def spine_hash(conn: sqlite3.Connection) -> str:
    """sha256 over the canonical rows of every table but `run`/`run_step` and the FTS5 shadow
    tables (D136). Ordered by table name, then by `rowid` within a table, so two
    copies with identical content hash equal regardless of insert order."""
    tables = [
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '%_fts%' ORDER BY name"
        )
        if row[0] not in _SPINE_HASH_EXCLUDED_TABLES
    ]
    digest = hashlib.sha256()
    for table in tables:
        digest.update(f"--{table}--".encode())
        columns = [d[0] for d in conn.execute(f"SELECT * FROM {table} LIMIT 0").description]
        for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid"):
            digest.update(json.dumps(dict(zip(columns, row, strict=True)), sort_keys=True, default=str).encode("utf-8"))
    return digest.hexdigest()


def assert_base_hash(path: str | Path, expected: str) -> None:
    """Raise `ValueError` iff the frozen base file's whole-file hash has moved (D136). The base is
    never opened by a run, so a mismatch means the wrong file was copied, not that a run touched it."""
    actual = snapshot_hash(path)
    if actual != expected:
        raise ValueError(f"hub base hash moved: expected {expected}, got {actual}")


def refuse_main(path: str | Path) -> None:
    """Raise `ValueError` iff the hub file is tagged `main` (D177): an eval driver never reads or
    writes the operator's hub. Opened read-only."""
    conn = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True)
    try:
        app_id = int(conn.execute("PRAGMA application_id").fetchone()[0])
    finally:
        conn.close()
    if app_id == APPLICATION_IDS["main"]:
        raise ValueError(f"{path} is tagged main; eval drivers run on dev hubs only")


def assert_spine_hash(conn: sqlite3.Connection, expected: str) -> None:
    """Raise `ValueError` iff a batch copy's spine tables moved from the base (D136): proves a run
    left the spine alone, independent of whatever it wrote to `run`/`run_step` or the FTS index."""
    actual = spine_hash(conn)
    if actual != expected:
        raise ValueError(f"spine hash moved: expected {expected}, got {actual}")
