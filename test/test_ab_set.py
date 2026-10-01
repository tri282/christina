"""P5 B0: the question-set loader, its version stamp, the stratified mask generator (mitya shape),
the not-in-hub screen, and the hub spine hash (D136, D140, amended 2026-09-26)."""

from __future__ import annotations

import json
import sqlite3

import pytest

from eval.ab_set import (
    FAMILIES,
    assert_base_hash,
    assert_set_base,
    assert_spine_hash,
    build_mask,
    build_stratified_mask,
    load_set,
    refuse_main,
    screen_not_in_hub,
    snapshot_hash,
    spine_hash,
)
from src.hub.db import open_hub


def _row(id_, family="single_paper", **overrides):
    row = {
        "id": id_, "question": f"does X hold in {id_}?", "family": family,
        "expected_papers": [] if family == "not_in_hub" else [1],
        "expected_findings": [] if family == "not_in_hub" else [10],
        "author": "operator", "minutes": 5,
    }
    row.update(overrides)
    return row


def test_load_set_requires_family_and_expectations(tmp_path):
    path = tmp_path / "set.json"
    path.write_text(json.dumps([_row("q1", family="not_a_family")]))
    with pytest.raises(ValueError, match="family"):
        load_set(path)

    path.write_text(json.dumps([_row("q2", family="not_in_hub", expected_papers=[1])]))
    with pytest.raises(ValueError, match="not_in_hub"):
        load_set(path)


def test_load_set_refuses_a_duplicate_id(tmp_path):
    path = tmp_path / "set.json"
    path.write_text(json.dumps([_row("q1"), _row("q1")]))
    with pytest.raises(ValueError, match="duplicate"):
        load_set(path)


def test_load_set_refuses_a_row_missing_a_required_field(tmp_path):
    path = tmp_path / "set.json"
    path.write_text(json.dumps([{"id": "q1", "question": "a"}]))
    with pytest.raises(ValueError, match="missing"):
        load_set(path)


def test_load_set_accepts_every_family(tmp_path):
    path = tmp_path / "set.json"
    path.write_text(json.dumps([_row(f"q{i}", family=fam) for i, fam in enumerate(sorted(FAMILIES))]))
    qs = load_set(path)
    assert set(qs.ids_by_family()) == FAMILIES


def test_set_version_moves_iff_the_bytes_move(tmp_path):
    path = tmp_path / "set.json"
    path.write_text(json.dumps([_row("q1")]))
    v1 = load_set(path).set_version
    assert v1 == load_set(path).set_version
    path.write_text(json.dumps([_row("q1", minutes=6)]))  # one byte moves
    assert load_set(path).set_version != v1


def test_mask_regenerates_byte_for_byte_from_its_seed():
    ids = tuple(f"q{i}" for i in range(10))
    m1 = build_mask(ids, seed=42, fraction=0.5)
    m2 = build_mask(ids, seed=42, fraction=0.5)
    assert m1 == m2
    assert m1.mask_id == m2.mask_id
    assert 0 < len(m1.selected_ids) < 10


def test_mask_id_moves_when_the_selection_would(tmp_path):
    ids = tuple(f"q{i}" for i in range(10))
    m1 = build_mask(ids, seed=42, fraction=0.5)
    m2 = build_mask(ids, seed=43, fraction=0.5)
    assert m1.mask_id != m2.mask_id
    assert m1.selected_ids != m2.selected_ids


def test_mask_selects_at_least_one_id_from_a_non_empty_set():
    m = build_mask(("only",), seed=1, fraction=0.01)
    assert m.selected_ids == frozenset({"only"})


def test_snapshot_hash_hashes_exactly_the_given_file(tmp_path):
    a = tmp_path / "a.db"
    b = tmp_path / "b.db"
    a.write_bytes(b"hello")
    b.write_bytes(b"hello")
    assert snapshot_hash(a) == snapshot_hash(b)
    b.write_bytes(b"hellp")
    assert snapshot_hash(a) != snapshot_hash(b)


# --- D140: the stratified mask + per-family admissibility verdict ----------


def test_mask_is_stratified_per_family():
    ids_by_family = {
        "single_paper": tuple(f"sp{i}" for i in range(12)),
        "cross_paper": tuple(f"cp{i}" for i in range(4)),
        "not_in_hub": tuple(f"nh{i}" for i in range(12)),
    }
    mask, counts = build_stratified_mask(ids_by_family, seed=7, fraction=1.0)
    # fraction 1.0 selects every id of every family independently.
    assert counts.selected == {"single_paper": 12, "cross_paper": 4, "not_in_hub": 12}
    assert mask.selected_ids == frozenset(
        ids_by_family["single_paper"] + ids_by_family["cross_paper"] + ids_by_family["not_in_hub"]
    )
    mask2, counts2 = build_stratified_mask(ids_by_family, seed=7, fraction=1.0)
    assert mask == mask2
    assert counts2.selected == counts.selected


def test_family_admissibility_verdict():
    ids_by_family = {
        "single_paper": tuple(f"sp{i}" for i in range(12)),
        "cross_paper": tuple(f"cp{i}" for i in range(4)),
    }
    _mask, counts = build_stratified_mask(ids_by_family, seed=1, fraction=1.0)
    assert counts.admissible == {"single_paper": True, "cross_paper": False}


# --- D140: the not-in-hub screen (paper title, finding, claim, span) -------


def test_not_in_hub_screen_flags_title_overlap():
    questions = (
        _row("q1", family="not_in_hub",
             question="Does the paper on Low-Rank Adaptation of Large Language Models discuss LoRA?"),
    )
    hub_rows = {
        "paper": ((20, "LoRA: Low-Rank Adaptation of Large Language Models"),),
        "finding": (), "claim": (), "span": (),
    }
    flagged = screen_not_in_hub(questions, hub_rows=hub_rows)
    assert flagged[0]["matched_table"] == "paper"
    assert flagged[0]["matched_row_id"] == 20


def test_not_in_hub_screen_flags_a_claim_only_hit():
    """A findings-only screen missed claim 839's warmup schedule; the screen must cover claims too."""
    questions = (
        _row("q1", family="not_in_hub",
             question="Did the base model use warmup_steps = 4000 for training?"),
    )
    hub_rows = {
        "paper": (), "finding": (),
        "claim": ((839, "We used warmup_steps = 4000 for the base model."),),
        "span": (),
    }
    flagged = screen_not_in_hub(questions, hub_rows=hub_rows)
    assert len(flagged) == 1
    assert flagged[0]["matched_table"] == "claim"
    assert flagged[0]["matched_row_id"] == 839


def test_not_in_hub_screen_reports_nothing_below_threshold():
    questions = (_row("q1", family="not_in_hub", question="What is the capital of France?"),)
    hub_rows = {"paper": ((1, "Attention Is All You Need"),), "finding": (), "claim": (), "span": ()}
    assert screen_not_in_hub(questions, hub_rows=hub_rows) == []


# --- D136: the spine hash --------------------------------------------------


def _memory_hub() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE paper (id INTEGER PRIMARY KEY, title TEXT);
        CREATE TABLE claim (id INTEGER PRIMARY KEY, paper_id INTEGER, text TEXT);
        CREATE TABLE run (id TEXT PRIMARY KEY, status TEXT);
        CREATE TABLE run_step (run_id TEXT, seq INTEGER);
        """
    )
    conn.execute("INSERT INTO paper VALUES (1, 'A Paper')")
    return conn


def test_spine_hash_ignores_run_and_run_step():
    conn = _memory_hub()
    before = spine_hash(conn)
    conn.execute("INSERT INTO run VALUES ('r1', 'running')")
    conn.execute("INSERT INTO run_step VALUES ('r1', 1)")
    assert spine_hash(conn) == before
    conn.execute("INSERT INTO claim VALUES (1, 1, 'a claim')")
    assert spine_hash(conn) != before


def test_spine_hash_is_order_independent():
    a = _memory_hub()
    b = _memory_hub()
    a.execute("INSERT INTO claim VALUES (1, 1, 'x')")
    a.execute("INSERT INTO claim VALUES (2, 1, 'y')")
    b.execute("INSERT INTO claim VALUES (2, 1, 'y')")
    b.execute("INSERT INTO claim VALUES (1, 1, 'x')")
    assert spine_hash(a) == spine_hash(b)


def test_assert_base_hash_raises_on_mismatch(tmp_path):
    path = tmp_path / "hub.p5-base.db"
    path.write_bytes(b"base")
    assert_base_hash(path, snapshot_hash(path))  # does not raise
    with pytest.raises(ValueError, match="hub base hash"):
        assert_base_hash(path, "0" * 64)


def test_assert_spine_hash_raises_on_mismatch():
    conn = _memory_hub()
    base = spine_hash(conn)
    assert_spine_hash(conn, base)  # does not raise
    conn.execute("INSERT INTO claim VALUES (1, 1, 'a claim')")
    with pytest.raises(ValueError, match="spine hash"):
        assert_spine_hash(conn, base)


def test_refuse_main_refuses_a_main_tagged_hub_and_passes_dev(tmp_path):
    """D177: an eval driver never runs on a hub tagged `main`; the check opens read-only."""
    main, dev = tmp_path / "main.db", tmp_path / "dev.db"
    open_hub(main, busy_timeout_ms=5000, role="main").close()
    open_hub(dev, busy_timeout_ms=5000, role="dev").close()
    before = main.read_bytes()
    with pytest.raises(ValueError, match="tagged main"):
        refuse_main(main)
    assert main.read_bytes() == before
    refuse_main(dev)


def test_a_paper_hold_row_moves_the_spine_hash(tmp_path):
    """D187: `paper_hold` is hashed, so a hold or a release changes the spine hash."""
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5000, role="dev")
    before = spine_hash(conn)
    conn.execute(
        "INSERT INTO paper_hold (paper_id, paper_sha256, run_id, reason, created_at) "
        "VALUES (1, ?, 'r1', 'score', '2026-09-30T00:00:00Z')",
        ("a" * 64,),
    )
    assert spine_hash(conn) != before
    conn.close()


def _v2(tmp_path, rows, **base):
    body = {"hub_base_sha256": "a" * 64, "spine_hash": "b" * 64, "rows": rows} | base
    path = tmp_path / "set-v2.json"
    path.write_text(json.dumps(body))
    return path


def _v2_row(**over):
    row = {"id": "g-01", "question": "q?", "family": "single_paper", "expected_papers": [1],
           "expected_findings": [], "author": "op", "minutes": 1, "slice": "G",
           "expected_paper_sha256": ["c" * 64]}
    return row | over


def test_a_v2_set_loads_with_its_base_hashes(tmp_path):
    qset = load_set(_v2(tmp_path, [_v2_row()]))
    assert (qset.hub_base_sha256, qset.spine_hash) == ("a" * 64, "b" * 64)
    assert qset.questions[0]["slice"] == "G"


@pytest.mark.parametrize("bad", [{"slice": None}, {"slice": "X"}, {"expected_paper_sha256": None}])
def test_a_v2_row_without_slice_or_sha_list_is_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        load_set(_v2(tmp_path, [_v2_row(**bad)]))


def test_a_v2_set_without_its_base_is_refused(tmp_path):
    with pytest.raises(ValueError, match="spine_hash"):
        load_set(_v2(tmp_path, [_v2_row()], spine_hash=""))


def test_the_p8_v1_set_still_loads():
    qset = load_set("eval/questions-p8.json")
    assert len(qset.questions) == 50 and qset.hub_base_sha256 is None


def test_assert_set_base_refuses_another_base(tmp_path):
    base = tmp_path / "base.db"
    conn = open_hub(base, busy_timeout_ms=1000, role="dev")
    qset = load_set(_v2(tmp_path, [_v2_row()], hub_base_sha256=snapshot_hash(base), spine_hash=spine_hash(conn)))
    assert_set_base(qset, base, conn)
    other = load_set(_v2(tmp_path, [_v2_row()], hub_base_sha256="0" * 64, spine_hash=spine_hash(conn)))
    with pytest.raises(ValueError, match="base hash moved"):
        assert_set_base(other, base, conn)
