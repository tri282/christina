"""Telemetry: ids reach every log record, including records from code that never sets one."""

from __future__ import annotations

import logging

import pytest

from src.telemetry import (
    NO_NODE,
    NO_RUN,
    RunIdFilter,
    configure_logging,
    current_run_id,
    new_run_id,
    reset_run_id,
    scope,
    set_run_id,
)


def test_a_run_id_is_32_hex():
    run_id = new_run_id()
    assert len(run_id) == 32
    int(run_id, 16)


def test_ids_default_to_a_visible_non_value():
    assert current_run_id() == NO_RUN


def test_set_and_reset_restore_the_previous_value():
    token = set_run_id("abc")
    assert current_run_id() == "abc"
    reset_run_id(token)
    assert current_run_id() == NO_RUN


def test_the_filter_stamps_every_record():
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "msg", None, None)
    with scope(run_id="run-1", node="extract", worker_idx=3):
        assert RunIdFilter().filter(record) is True
    assert (record.run_id, record.node, record.worker_idx) == ("run-1", "extract", "3")


def test_scope_restores_every_id_on_the_way_out():
    with scope(run_id="run-1", node="extract", worker_idx=3):
        assert current_run_id() == "run-1"
    assert current_run_id() == NO_RUN
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "msg", None, None)
    RunIdFilter().filter(record)
    assert (record.node, record.worker_idx) == (NO_NODE, "-")


def test_scope_restores_even_when_the_block_raises():
    with pytest.raises(RuntimeError), scope(run_id="run-1", node="extract"):
        raise RuntimeError("boom")
    assert current_run_id() == NO_RUN


def test_a_record_from_uninstrumented_code_still_formats():
    record = logging.LogRecord("third.party", logging.INFO, __file__, 1, "msg", None, None)
    RunIdFilter().filter(record)
    assert record.node == NO_NODE


def test_configure_logging_is_idempotent():
    configure_logging()
    configure_logging()
    handler = logging.getLogger().handlers[0]
    assert sum(isinstance(f, RunIdFilter) for f in handler.filters) == 1
