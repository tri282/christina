"""Connection and schema management for `hub.db`.

`foreign_keys` and `busy_timeout` are per-connection and SQLite defaults the first one off, so the
hub has exactly one opener. Migrations are `PRAGMA user_version` plus ordered `.sql` files.
See docs/04-data-model.md.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

logger = logging.getLogger(__name__)

_HERE = Path(__file__).parent
SCHEMA_PATH = _HERE / "schema.sql"
MIGRATIONS_DIR = _HERE / "migrations"

EXPECTED_USER_VERSION = 10

#: Migrations that rebuild a table FK children point at. `foreign_keys` must be OFF for these (a
#: DROP TABLE with it ON cascades every child instead of failing) and ON for every other script, so
#: a bug in a future non-parent migration still fails loudly on an orphaned row (D99). 010 rebuilds
#: `run` a second time to add `'embed'` to the `kind` CHECK (P8 index Gap 1).
PARENT_REBUILD_MIGRATIONS = frozenset({7, 10})


def connect(path: Path | str, *, busy_timeout_ms: int, read_only: bool = False) -> sqlite3.Connection:
    """Open `hub.db` with the pragmas the data model assumes.

    `busy_timeout_ms` is required, never defaulted: it is a shared-contention primitive.
    """
    if busy_timeout_ms <= 0:
        raise ValueError("busy_timeout_ms must be positive")

    if read_only:
        conn = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(Path(path))
    conn.row_factory = sqlite3.Row

    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    conn.execute("PRAGMA foreign_keys = ON")
    if not read_only:
        # WAL is a property of the file; the pragmas above are per-connection.
        mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        if mode.lower() != "wal":
            raise RuntimeError(f"journal_mode is {mode!r}, not WAL")
    return conn


def user_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def migrate(conn: sqlite3.Connection) -> int:
    """Bring an open hub up to `EXPECTED_USER_VERSION`; return the version now in the file."""
    current = user_version(conn)
    if current > EXPECTED_USER_VERSION:
        raise RuntimeError(
            f"hub.db is at user_version {current}, this code expects {EXPECTED_USER_VERSION}"
        )
    if current == EXPECTED_USER_VERSION:
        return current

    if current == 0:
        logger.info("applying schema.sql to an empty hub")
        with conn:
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        current = user_version(conn)

    scripts = sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql")) if MIGRATIONS_DIR.is_dir() else []
    for script in scripts:
        version = int(script.name[:3])
        if version <= current:
            continue
        logger.info("applying migration %s", script.name)
        parent_rebuild = version in PARENT_REBUILD_MIGRATIONS
        before = _trace_counts(conn) if parent_rebuild else None
        if parent_rebuild:
            # Outside the transaction, per D99: foreign_keys is a per-connection pragma SQLite
            # refuses to change inside a transaction.
            conn.execute("PRAGMA foreign_keys = OFF")
        try:
            with conn:
                conn.executescript(script.read_text(encoding="utf-8"))
        finally:
            if parent_rebuild:
                conn.execute("PRAGMA foreign_keys = ON")
        if parent_rebuild:
            after = _trace_counts(conn)
            if after != before:
                raise RuntimeError(
                    f"{script.name}: run/run_step counts moved {before} -> {after}, the migration lost rows"
                )
        applied = user_version(conn)
        if applied != version:
            raise RuntimeError(f"{script.name} left user_version at {applied}, expected {version}")
        current = applied

    if current != EXPECTED_USER_VERSION:
        raise RuntimeError(f"migrations left user_version at {current}, expected {EXPECTED_USER_VERSION}")
    return current


def _trace_counts(conn: sqlite3.Connection) -> tuple[int, int]:
    run_n = conn.execute("SELECT count(*) AS n FROM run").fetchone()["n"]
    step_n = conn.execute("SELECT count(*) AS n FROM run_step").fetchone()["n"]
    return (run_n, step_n)


def open_hub(path: Path | str, *, busy_timeout_ms: int) -> sqlite3.Connection:
    conn = connect(path, busy_timeout_ms=busy_timeout_ms)
    migrate(conn)
    return conn
