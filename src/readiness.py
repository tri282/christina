"""Readiness: one per-dependency record, read from the environment by name, never a rolled-up boolean.

Exposed as the MCP tool `hub_status` and as `christina status` (D15, D101). See docs/05-failure-and-recovery.md.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from src.hub.db import EXPECTED_USER_VERSION, connect, user_version
from src.settings import Settings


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


def readiness(env: Mapping[str, str]) -> Readiness:
    """Probe every dependency separately. Never calls `Settings.from_env` (it raises on a missing key),
    never creates, opens for write, or migrates a hub."""
    missing = [name for name in (f"CHRISTINA_{f.upper()}" for f in Settings.model_fields) if not env.get(name)]
    api_key_present = bool(env.get("CHRISTINA_API_KEY"))
    settings = SettingsStatus(ok=not missing, missing=missing, api_key_present=api_key_present)

    hub = _probe_hub(env.get("CHRISTINA_HUB_PATH"), env.get("CHRISTINA_BUSY_TIMEOUT_MS"))
    provider = env.get("CHRISTINA_PROVIDER") or None
    cheap = _tier(provider, env.get("CHRISTINA_TIER_CHEAP_MODEL"), api_key_present)
    deep = _tier(provider, env.get("CHRISTINA_TIER_DEEP_MODEL"), api_key_present)
    return Readiness(
        settings=settings, hub=hub, cheap=cheap, deep=deep,
        hub_readable=hub.openable and hub.matches and hub.fts5,
        cheap_available=cheap.configured, deep_available=deep.configured,
    )


def _tier(provider: str | None, model: str | None, api_key_present: bool) -> TierStatus:
    return TierStatus(provider=provider, model=model or None, configured=bool(provider and model and api_key_present))


def _probe_hub(path_raw: str | None, busy_timeout_raw: str | None) -> HubStatus:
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
    except sqlite3.Error as exc:
        return status(exists=True, error=f"probe failed: {exc}")
    finally:
        conn.close()
    return status(
        exists=True, openable=True, user_version=version, matches=version == EXPECTED_USER_VERSION, fts5=fts5,
    )
