"""P9 hybrid tuning (9j-a step 7, D183, `p9_rules.md` revision 2): paper recall@10 on R only, the
tie-break, and a $0 dry run end to end on a scratch copy."""

from __future__ import annotations

import asyncio
import json

from eval import p9_tune
from eval.ab_set import load_set, snapshot_hash
from eval.p9_tune import HashEmbed, paper_recall, pick, r_rows
from src.mediation.wiring import reset_spend_ceiling
from test.test_p9_run import _ROOT, make_base, row


def test_paper_recall_is_the_fraction_of_expected_papers_retrieved():
    assert paper_recall(["a", "a", "b"], ["a", "c"]) == 0.5
    assert paper_recall([], ["a"]) == 0.0


def test_pick_takes_max_recall_then_smaller_k_then_smaller_pool():
    table = {(10, 10): 0.5, (10, 30): 0.7, (30, 10): 0.7, (60, 30): 0.6}
    assert pick(table) == (10, 30)
    assert pick({(30, 30): 0.7, (30, 10): 0.7, (60, 10): 0.7}) == (30, 10)


def test_only_r_answerable_rows_are_tuned_on(tmp_path):
    _base, set_path = make_base(tmp_path, [row("r1", "R"), row("r2", "R", "not_in_hub"), row("g1", "G")])
    assert [q["id"] for q in r_rows(load_set(set_path))] == ["r1"]


def test_hash_embed_is_deterministic_and_free():
    e = HashEmbed(4)
    first = asyncio.run(e.embed(["x"]))
    assert first.vectors == asyncio.run(e.embed(["x"])).vectors and len(first.vectors[0]) == 4
    assert first.usage.cost.usd_actual == 0.0 and e.estimate_notional_embed(["x"]) == 0.0


def test_dry_run_tunes_the_six_cells_on_a_scratch_copy_at_zero_cost(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake")
    monkeypatch.setenv("BASETEN_API_KEY", "fake")
    reset_spend_ceiling()
    base, set_path = make_base(tmp_path, [row("r1", "R"), row("g1", "G")])
    base_sha = snapshot_hash(base)
    out = tmp_path / "tune.json"
    argv = ["--set", str(set_path), "--base", str(base), "--work", str(tmp_path / "scratch.db"),
            "--env", str(_ROOT / "env.baseten.example.sh"), "--rate-card", "pricing/2026-09-30.json",
            "--max-tokens", "10000", "--max-wall-s", "60", "--max-usd", "0.01", "--out", str(out), "--dry-run"]
    try:
        assert p9_tune.main(argv) == 0
        report = json.loads(out.read_text(encoding="utf-8"))
        assert [(c["rrf_k"], c["hybrid_pool"]) for c in report["table"]] == [
            (10, 10), (10, 30), (30, 10), (30, 30), (60, 10), (60, 30)]
        assert all(c["recall"] == 1.0 for c in report["table"])
        assert report["pick"] == {"rrf_k": 10, "hybrid_pool": 10}
        assert report["n"] == 1 and report["dry_run"] and report["usd_actual"] == 0.0
        assert snapshot_hash(base) == base_sha
        assert p9_tune.main(argv) == 2  # the scratch copy must not exist
    finally:
        reset_spend_ceiling()
