"""P5 B0: the question-set loader, its version stamp, and the mask generator (mitya shape)."""

from __future__ import annotations

import json

import pytest

from eval.ab_set import build_mask, load_set, snapshot_hash


def test_load_set_accepts_the_minimal_g9_schema(tmp_path):
    path = tmp_path / "set.json"
    path.write_text(json.dumps([{"id": "q1", "question": "does X hold?", "family": "primary"}]))
    qs = load_set(path)
    assert qs.ids() == ("q1",)
    assert qs.questions[0]["family"] == "primary"  # passed through untouched


def test_load_set_refuses_a_duplicate_id(tmp_path):
    path = tmp_path / "set.json"
    path.write_text(json.dumps([{"id": "q1", "question": "a"}, {"id": "q1", "question": "b"}]))
    with pytest.raises(ValueError, match="duplicate"):
        load_set(path)


def test_load_set_refuses_a_row_missing_a_required_field(tmp_path):
    path = tmp_path / "set.json"
    path.write_text(json.dumps([{"id": "q1"}]))
    with pytest.raises(ValueError, match="id.*question"):
        load_set(path)


def test_set_version_moves_iff_the_bytes_move(tmp_path):
    path = tmp_path / "set.json"
    path.write_text(json.dumps([{"id": "q1", "question": "a"}]))
    v1 = load_set(path).set_version
    assert v1 == load_set(path).set_version
    path.write_text(json.dumps([{"id": "q1", "question": "a "}]))  # one byte moves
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
