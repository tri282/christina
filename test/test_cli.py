"""`christina consolidate --kind eval`: one arm exists, so `run.eval_arm` is a fixed label (D60
item 12), not a value the caller chooses."""

from __future__ import annotations

from src.ingest.consolidate import EVAL_ARM_LABEL


def test_eval_arm_label_is_fixed():
    assert EVAL_ARM_LABEL == "digest"
