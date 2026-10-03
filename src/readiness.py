"""Readiness: one per-dependency record, read from the environment by name, never a rolled-up boolean.

Exposed as the MCP tool `hub_status` and as `christina status` (D15, D101). See docs/05-failure-and-recovery.md.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from src.hub.db import (
    EXPECTED_USER_VERSION,
    HubRoleError,
    check_hub,
    connect,
    hub_role,
    user_version,
)
from src.hub.read import read_aliases
from src.settings import EMBED_FIELDS, MODES, Settings


@dataclass(frozen=True)
class SettingsStatus:
    ok: bool
    #: `CHRISTINA_*` names absent from the environment.
    missing: list[str]
    #: Presence only; the value is never read into this record.
    api_key_present: bool


@dataclass(frozen=True)
class HubStatus:
    path: str | None
    exists: bool
    openable: bool
    user_version: int | None
    expected: int
    matches: bool
    fts5: bool
    #: The file's `application_id` decoded (D177); `None` untagged or unprobed.
    role: str | None = None
    #: The tag equals `CHRISTINA_HUB_ROLE`, read by name.
    role_matches: bool = False
    #: Open holds (D187); `None` when the hub is not readable.
    held: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class TierStatus:
    provider: str | None
    model: str | None
    #: Bound from configuration, never called.
    configured: bool


@dataclass(frozen=True)
class Readiness:
    settings: SettingsStatus
    hub: HubStatus
    cheap: TierStatus
    deep: TierStatus
    #: The degradation ladder's inputs (§VIII.2), each one dependency's own verdict. `budget_remaining`
    #: is run-scoped and absent by design.
    hub_readable: bool
    cheap_available: bool
    deep_available: bool
    #: D211: `MODES` keys in table order that this process can bind; report only, `ask_hub` is not
    #: gated on it.
    modes_available: list[str]
    #: Rows in the hub's `aliases.json` (D195 (iv)): 0 when absent, `None` when malformed or no hub
    #: path is set; `aliases_error` says why.
    aliases: int | None = None
    aliases_error: str | None = None


def readiness(env: Mapping[str, str]) -> Readiness:
    """Probe every dependency separately. Never calls `Settings.from_env` (it raises on a missing key),
    never creates, opens for write, or migrates a hub."""
    missing = Settings.missing_env(env)
    api_key_present = bool(env.get("CHRISTINA_API_KEY"))
    settings = SettingsStatus(ok=not missing, missing=missing, api_key_present=api_key_present)

    hub = _probe_hub(env.get("CHRISTINA_HUB_PATH"), env.get("CHRISTINA_BUSY_TIMEOUT_MS"), env.get("CHRISTINA_HUB_ROLE"))
    provider = env.get("CHRISTINA_PROVIDER") or None
    cheap = _tier(provider, env.get("CHRISTINA_TIER_CHEAP_MODEL"), api_key_present)
    deep = _tier(provider, env.get("CHRISTINA_TIER_DEEP_MODEL"), api_key_present)
    hub_readable = hub.openable and hub.matches and hub.fts5 and hub.role_matches
    embed_bound = all(env.get(f"CHRISTINA_{f.upper()}") for f in EMBED_FIELDS)
    modes = [
        name for name, row in MODES.items() if row["retriever"] == "fts5" or embed_bound
    ] if hub_readable and cheap.configured and deep.configured else []
    aliases, aliases_error = _probe_aliases(env.get("CHRISTINA_HUB_PATH"))
    return Readiness(
        settings=settings, hub=hub, cheap=cheap, deep=deep, hub_readable=hub_readable,
        cheap_available=cheap.configured, deep_available=deep.configured, modes_available=modes,
        aliases=aliases, aliases_error=aliases_error,
    )


def _probe_aliases(path_raw: str | None) -> tuple[int | None, str | None]:
    if not path_raw:
        return None, "CHRISTINA_HUB_PATH is not set"
    try:
        return len(read_aliases(Path(path_raw).parent / "aliases.json")), None
    except (ValueError, OSError) as exc:
        return None, str(exc)


def _tier(provider: str | None, model: str | None, api_key_present: bool) -> TierStatus:
    return TierStatus(provider=provider, model=model or None, configured=bool(provider and model and api_key_present))


def _probe_hub(path_raw: str | None, busy_timeout_raw: str | None, role_raw: str | None) -> HubStatus:
    base = HubStatus(
        path=path_raw, exists=False, openable=False, user_version=None,
        expected=EXPECTED_USER_VERSION, matches=False, fts5=False,
    )

    def status(**kw: object) -> HubStatus:
        return replace(base, **kw)  # type: ignore[arg-type]

    if not path_raw:
        return status(error="CHRISTINA_HUB_PATH is not set")
    path = Path(path_raw)
    if not path.exists():
        return status(error="no file at path")
    if not busy_timeout_raw:
        return status(exists=True, error="CHRISTINA_BUSY_TIMEOUT_MS is not set")

    try:
        conn = connect(path, busy_timeout_ms=int(busy_timeout_raw), read_only=True)
    except (sqlite3.Error, ValueError) as exc:
        return status(exists=True, error=f"open failed: {exc}")
    try:
        version = user_version(conn)
        fts5 = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'spine_fts'").fetchone() is not None
        role, role_error = _probe_role(conn, role_raw)
        readable = version == EXPECTED_USER_VERSION and fts5 and role_error is None
        held = conn.execute("SELECT count(*) FROM paper_hold WHERE decision IS NULL").fetchone()[0] if readable else None
    except sqlite3.Error as exc:
        return status(exists=True, error=f"probe failed: {exc}")
    finally:
        conn.close()
    return status(
        exists=True, openable=True, user_version=version, matches=version == EXPECTED_USER_VERSION, fts5=fts5,
        role=role, role_matches=role_error is None, held=held, error=role_error,
    )


def _probe_role(conn: sqlite3.Connection, role_raw: str | None) -> tuple[str | None, str | None]:
    """The decoded tag and, when it does not match the env role, why."""
    try:
        role = hub_role(conn)
    except HubRoleError as exc:
        return None, str(exc)
    if not role_raw:
        return role, "CHRISTINA_HUB_ROLE is not set"
    try:
        check_hub(conn, role_raw)
    except HubRoleError as exc:
        return role, str(exc)
    return role, None
