"""Read-only hub check for 8d steps 3-5: file sha256, spine hashes, embedding coverage. See D158.

    python -m eval.p8_hub_check <hub-path> [<hub-path> ...]
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from unittest import mock

from eval import ab_set
from src.hub.embed import doc_template_for, missing_or_stale

EMBED_MODEL = "qwen/qwen3-embedding-8b"


def check(path: Path) -> dict[str, object]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        excluded = ab_set._SPINE_HASH_EXCLUDED_TABLES | {"embedding"}
        with mock.patch.object(ab_set, "_SPINE_HASH_EXCLUDED_TABLES", excluded):
            spine_no_embedding = ab_set.spine_hash(conn)
        total = sum(
            conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("claim", "method", "prose")
        )
        missing = len(missing_or_stale(conn, EMBED_MODEL, doc_template_for(EMBED_MODEL)))
        upstreams = [
            row[0] for row in conn.execute(
                "SELECT DISTINCT upstream FROM run_step WHERE tier = 'embed' ORDER BY 1"
            )
        ]
        return {
            "path": str(path),
            "file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "user_version": conn.execute("PRAGMA user_version").fetchone()[0],
            "spine_hash": ab_set.spine_hash(conn),
            "spine_hash_without_embedding": spine_no_embedding,
            "coverage": f"{total - missing}/{total}",
            "embed_upstreams": upstreams,
            "run_rows": conn.execute("SELECT count(*) FROM run").fetchone()[0],
            "run_step_rows": conn.execute("SELECT count(*) FROM run_step").fetchone()[0],
        }
    finally:
        conn.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: python -m eval.p8_hub_check <hub-path> [<hub-path> ...]")
    for arg in sys.argv[1:]:
        print(json.dumps(check(Path(arg)), indent=2))
