"""`christina consolidate`: the configured arm runs, so an eval label that names another is refused."""

from __future__ import annotations

import pytest

from src.cli import main
from test.test_settings import ENV


def test_an_eval_arm_label_that_disagrees_with_the_configured_arm_is_refused(monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CHRISTINA_CONSOLIDATION_ARM", "listing")

    with pytest.raises(SystemExit, match="does not match CHRISTINA_CONSOLIDATION_ARM"):
        main(["consolidate", "1", "--kind", "eval", "--eval-arm", "tier1_only", "--dry-run",
              "--max-steps", "1", "--max-wall-s", "1", "--max-tokens", "1"])
