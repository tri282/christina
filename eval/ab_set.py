"""A/B harness: the frozen question set, its version stamp, a selection mask, and a generic file
hash. See plans/christina/02-decide/d131-p5-harness.md (D131-D134).

G9 (the set's full field schema - family, answerability, expected findings, author, ...) is open;
this module accepts a minimal schema of immutable `id` + `question` and passes every other field
through unread, so a later G9 ruling only adds fields, never breaks the loader.

G5 (which artifacts get a hash column, and where) is open: `snapshot_hash()` hashes exactly the one
file it is given and commits to nothing about hub snapshots, columns, or a canonical hashing scope.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class QuestionSet:
    path: Path
    #: sha256[:16] of the set file's raw bytes - moves iff the file's bytes move.
    set_version: str
    questions: tuple[dict, ...]

    def ids(self) -> tuple[str, ...]:
        return tuple(q["id"] for q in self.questions)


def load_set(path: str | Path) -> QuestionSet:
    """Load a question-set file (JSON array of objects). Every object must carry an immutable `id`
    and a `question` string (G9's minimal schema); anything else is passed through untouched. Raises
    `ValueError` on a duplicate id or a row missing either required field - a set with an ambiguous
    row is not a fixed set."""
    p = Path(path)
    raw = p.read_bytes()
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError(f"{p}: a question set must be a JSON array")  # noqa: TRY004 - format error, not a type-check
    seen: set[str] = set()
    for row in rows:
        if "id" not in row or "question" not in row:
            raise ValueError(f"{p}: every row needs 'id' and 'question' (G9 minimal schema): {row}")
        if row["id"] in seen:
            raise ValueError(f"{p}: duplicate id {row['id']!r}")
        seen.add(row["id"])
    return QuestionSet(path=p, set_version=hashlib.sha256(raw).hexdigest()[:16], questions=tuple(rows))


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
