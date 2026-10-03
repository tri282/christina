"""Readiness (D101): one field per dependency, the two P2-exit failures distinguishable, nothing created."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from pathlib import Path

from src.hub.db import open_hub
from src.readiness import readiness

KEY = "not-a-real-key-but-secret-shaped"


def _env(hub: Path, **extra: str) -> dict[str, str]:
    return {
        "CHRISTINA_HUB_PATH": str(hub), "CHRISTINA_HUB_ROLE": "dev", "CHRISTINA_BUSY_TIMEOUT_MS": "5000",
        "CHRISTINA_PROVIDER": "baseten", "CHRISTINA_TIER_CHEAP_MODEL": "cheap-m",
        "CHRISTINA_TIER_DEEP_MODEL": "deep-m", "CHRISTINA_API_KEY": KEY, **extra,
    }


def _hub(tmp_path: Path) -> Path:
    path = tmp_path / "hub.db"
    open_hub(path, busy_timeout_ms=5000, role="dev").close()
    return path


def test_a_ready_hub_and_configured_tiers(tmp_path):
    r = readiness(_env(_hub(tmp_path)))
    assert (r.hub_readable, r.cheap_available, r.deep_available) == (True, True, True)
    assert r.hub.matches and r.hub.fts5


def test_hub_missing_is_reported_and_no_file_is_created(tmp_path):
    missing = tmp_path / "moved-away.db"
    r = readiness(_env(missing))
    assert r.hub.exists is False and r.hub_readable is False
    assert r.deep_available is True
    assert not missing.exists()


def test_no_provider_key_is_distinguishable_from_a_missing_hub(tmp_path):
    hub = _hub(tmp_path)
    no_key = readiness({k: v for k, v in _env(hub).items() if k != "CHRISTINA_API_KEY"})
    no_hub = readiness(_env(tmp_path / "gone.db"))
    assert no_key.hub_readable is True and no_key.deep_available is False
    assert no_hub.hub_readable is False and no_hub.deep_available is True
    assert "CHRISTINA_API_KEY" in no_key.settings.missing


def test_a_version_mismatch_is_not_readable(tmp_path):
    hub = _hub(tmp_path)
    conn = open_hub(hub, busy_timeout_ms=5000, role="dev")
    conn.execute("PRAGMA user_version = 1")
    conn.close()
    r = readiness(_env(hub))
    assert r.hub.openable and not r.hub.matches and not r.hub_readable


def test_the_key_value_never_reaches_the_record(tmp_path):
    r = readiness(_env(_hub(tmp_path)))
    assert r.settings.api_key_present is True
    assert KEY not in json.dumps(dataclasses.asdict(r))


def test_a_deliberately_empty_setting_is_present_not_missing(tmp_path):
    """`CHRISTINA_REASONING_EFFORT=''` means "send no field"; `Settings.from_env` accepts it too."""
    r = readiness(_env(_hub(tmp_path), CHRISTINA_REASONING_EFFORT=""))
    assert "CHRISTINA_REASONING_EFFORT" not in r.settings.missing


# --- D177: the role tag, read by name, never written ----------------------------------------------

def test_the_role_is_reported_and_matches(tmp_path):
    r = readiness(_env(_hub(tmp_path)))
    assert (r.hub.role, r.hub.role_matches, r.hub_readable) == ("dev", True, True)


def test_a_missing_role_is_not_readable(tmp_path):
    env = {k: v for k, v in _env(_hub(tmp_path)).items() if k != "CHRISTINA_HUB_ROLE"}
    r = readiness(env)
    assert (r.hub.role, r.hub.role_matches, r.hub_readable) == ("dev", False, False)
    assert r.hub.error == "CHRISTINA_HUB_ROLE is not set"
    assert "CHRISTINA_HUB_ROLE" in r.settings.missing


def test_a_role_mismatch_is_not_readable_and_the_probe_writes_nothing(tmp_path):
    hub = _hub(tmp_path)
    before = hub.read_bytes()
    r = readiness(_env(hub, CHRISTINA_HUB_ROLE="main"))
    assert (r.hub.role, r.hub.role_matches, r.hub_readable) == ("dev", False, False)
    assert "tagged 'dev'" in (r.hub.error or "")
    assert hub.read_bytes() == before


def test_an_untagged_hub_is_not_readable(tmp_path):
    hub = _hub(tmp_path)
    raw = sqlite3.connect(hub)
    raw.execute("PRAGMA application_id = 0")
    raw.commit()
    raw.close()
    r = readiness(_env(hub))
    assert (r.hub.role, r.hub.role_matches, r.hub_readable) == (None, False, False)


def test_held_counts_open_holds_only_and_is_none_when_not_readable(tmp_path):
    """D187: `held` is open holds; a released or dropped hold is not counted."""
    hub = _hub(tmp_path)
    assert readiness(_env(hub)).hub.held == 0
    raw = sqlite3.connect(hub)
    raw.executemany(
        "INSERT INTO paper_hold (paper_id, paper_sha256, run_id, reason, created_at, decision) "
        "VALUES (?, 'x', 'r', 'score', '2026-09-30T00:00:00Z', ?)",
        [(1, None), (2, None), (3, "release"), (4, "drop")],
    )
    raw.commit()
    raw.close()
    assert readiness(_env(hub)).hub.held == 2
    assert readiness(_env(hub, CHRISTINA_HUB_ROLE="main")).hub.held is None


_EMBED_ENV = {
    "CHRISTINA_EMBED_MODEL": "qwen/qwen3-embedding-8b", "CHRISTINA_EMBED_BASE_URL": "https://openrouter.ai/api/v1",
    "CHRISTINA_EMBED_ROUTING": "{}", "CHRISTINA_EMBED_API_KEY": "k", "CHRISTINA_EMBED_RPD": "2000",
}


def test_modes_available_in_table_order_shrink_with_missing_embed_fields(tmp_path):
    """D211: report only; `low` needs every embed field, `medium` only the hub and the tiers."""
    hub = _hub(tmp_path)
    assert readiness(_env(hub, **_EMBED_ENV)).modes_available == ["low", "medium"]
    no_key = {k: v for k, v in _EMBED_ENV.items() if k != "CHRISTINA_EMBED_API_KEY"}
    assert readiness(_env(hub, **no_key)).modes_available == ["medium"]
    assert readiness(_env(tmp_path / "gone.db", **_EMBED_ENV)).modes_available == []
    assert readiness({k: v for k, v in _env(hub).items() if k != "CHRISTINA_API_KEY"}).modes_available == []


def test_settings_missing_matches_from_env_and_skips_unbound_hybrid_fields():
    """readiness reports exactly what `Settings.from_env` would refuse; hybrid-only fields are not
    missing when nothing binds hybrid."""
    from src.settings import Settings
    from test.test_settings import ENV

    env = {k: v for k, v in ENV.items() if k not in ("CHRISTINA_RRF_K", "CHRISTINA_HYBRID_POOL")}
    assert Settings.missing_env(env) == []
    assert readiness(env).settings.missing == []
    assert readiness({k: v for k, v in env.items() if k != "CHRISTINA_CONSULT_MODE"}).settings.missing == ["CHRISTINA_CONSULT_MODE"]


def test_the_alias_row_count_is_reported_and_a_malformed_file_is_named(tmp_path):
    """D195 (iv): readiness reports `aliases.json` beside the hub; it never raises."""
    hub = _hub(tmp_path)
    assert (readiness(_env(hub)).aliases, readiness(_env(hub)).aliases_error) == (0, None)
    (tmp_path / "aliases.json").write_text('{"' + "a" * 64 + '": "2408.03314", "' + "b" * 64 + '": "1706.03762"}')
    assert readiness(_env(hub)).aliases == 2
    (tmp_path / "aliases.json").write_text('{"' + "a" * 64 + '": "2408.03314v1"}')
    status = readiness(_env(hub))
    assert status.aliases is None and status.aliases_error is not None and "aliases.json:1" in status.aliases_error


def test_lookup_rpd_is_missing_only_when_lookup_is_on():
    from src.settings import Settings
    from test.test_settings import ENV

    assert Settings.missing_env(ENV) == []
    assert readiness(ENV | {"CHRISTINA_PAPER_LOOKUP": "on"}).settings.missing == [
        "CHRISTINA_LOOKUP_RPD_OPENALEX", "CHRISTINA_LOOKUP_RPD_ARXIV",
    ]
