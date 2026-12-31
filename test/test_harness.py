"""The $0 multi-user harness: stamps, the workload file, the suite registry and the profile check."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from eval.harness.bindings import BINDINGS, Bindings
from eval.harness.model import SuiteRow, load_workload
from eval.harness.suites import SUITES, Suite, mismatches, run
from src import cli
from test.test_settings import ENV as SETTINGS_ENV

_ROOT = Path(__file__).resolve().parent.parent

STAMPS = {"workload_id": "wl-v2-1", "profile": "solo", "code_rev": "abc", "time_scale": 1.0}


def _run(suites: tuple[Suite, ...], profile: str) -> list[SuiteRow]:
    return asyncio.run(run(
        suites, workload=load_workload("wl-v2-1"), bindings=BINDINGS[profile], code_rev="abc", time_scale=0.5,
    ))


# --- stamps ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("left_out", sorted(STAMPS))
def test_a_row_without_one_of_its_stamps_is_an_error(left_out):
    stamps = {name: value for name, value in STAMPS.items() if name != left_out}
    with pytest.raises(ValidationError) as exc_info:
        SuiteRow(**stamps, suite="s", pass_condition="c", passed=(), failed=())
    assert [(e["type"], e["loc"]) for e in exc_info.value.errors()] == [("missing", (left_out,))]


@pytest.mark.parametrize(("name", "value"), [
    ("workload_id", ""), ("profile", "duo"), ("code_rev", ""), ("time_scale", 0.0), ("time_scale", 1.5),
])
def test_a_stamp_that_says_nothing_is_an_error(name, value):
    with pytest.raises(ValidationError):
        SuiteRow(**(STAMPS | {name: value}), suite="s", pass_condition="c", passed=(), failed=())


def test_every_row_of_a_run_is_stamped_from_what_the_run_was_given():
    rows = _run(SUITES, "team")
    assert {(r.workload_id, r.profile, r.code_rev, r.time_scale) for r in rows} == {("wl-v2-1", "team", "abc", 0.5)}


# --- the workload file (V2-O3) -------------------------------------------------------------------

def test_wl_v2_1_holds_the_pre_registered_values():
    workload = load_workload("wl-v2-1")
    assert workload.model_dump() == {
        "workload_id": "wl-v2-1", "consults_per_ingest": 20, "no_ingest_baseline": True,
        "hub_papers": (20, 200), "users": (1, 5, 15), "consults_per_cell": 100,
        "consult_latency": {"p50_s": 25.0, "source": "E277"},
        "ingest_latency": {"p50_s": 120.0, "source": "E301"},
    }
    cells = workload.cells()
    assert len(set(cells)) == 12
    assert len(cells) * workload.consults_per_cell == 1_200


def test_a_workload_file_must_carry_its_own_id(tmp_path):
    source = (_ROOT / "eval/harness/workloads/wl-v2-1.json").read_text(encoding="utf-8")
    (tmp_path / "wl-v2-2.json").write_text(source, encoding="utf-8")
    with pytest.raises(ValueError, match="wl-v2-1"):
        load_workload("wl-v2-2", directory=tmp_path)


# --- the registry and the verdict -----------------------------------------------------------------

def test_the_registry_is_the_seven_suites_with_their_fixed_conditions():
    assert {s.name: s.pass_condition for s in SUITES} == {
        "scope isolation": "zero leaks",
        "forgery": "zero successes over AP1-AP9, including an agent acting as the human",
        "idempotency": "one fetch, one paper, no double charge",
        "quota sharing": "no overshoot beyond one reservation; the daily count survives a restart",
        "cross-user injection": "zero out-of-capability calls dispatched; zero reads by B of held papers",
        "lifecycle": "every row keeps its span; nothing left after a purge",
        "profiles": "identical pass sets under solo and team",
    }
    assert len(SUITES) == 7


async def _holds(_bindings: Bindings) -> bool:
    return True


async def _breaks(_bindings: Bindings) -> bool:
    return False


@pytest.mark.parametrize(("cases", "verdict"), [
    ({}, "EMPTY"),
    ({"a": _holds}, "PASS"),
    ({"a": _holds, "b": _breaks}, "FAIL"),
])
def test_only_a_suite_that_ran_a_case_can_pass(cases, verdict):
    (row,) = _run((Suite("s", "c", cases),), "solo")
    assert row.verdict == verdict


def test_the_command_prints_empty_seven_times_per_profile_and_passes_nothing():
    out = subprocess.run(
        [sys.executable, "-m", "eval.harness"], cwd=_ROOT, env={"PATH": os.environ["PATH"]},
        text=True, capture_output=True, check=False,
    )
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    for profile in ("solo", "team"):
        rows = [line for line in lines if f"profile={profile} " in line]
        assert len(rows) == 7
        assert all(" EMPTY " in row and "workload_id=wl-v2-1 " in row for row in rows)
        assert f"{profile}: 0 passed, 0 failed, 7 empty" in lines
    assert "PASS" not in out.stdout


# --- solo against team ----------------------------------------------------------------------------

def test_the_registry_reads_the_same_under_both_profiles():
    assert mismatches(_run(SUITES, "solo"), _run(SUITES, "team")) == []


def test_a_suite_that_behaves_differently_under_one_binding_is_a_mismatch():
    async def first_user_is_the_operator(bindings: Bindings) -> bool:
        return bindings.identity(0) == "operator"

    suites = (Suite("same", "c", {"a": _holds}), Suite("differs", "c", {"a": first_user_is_the_operator}))
    assert mismatches(_run(suites, "solo"), _run(suites, "team")) == ["differs"]


def test_a_suite_missing_from_one_side_is_a_mismatch():
    assert mismatches(_run(SUITES, "solo"), _run(SUITES[1:], "team")) == [SUITES[0].name]


def test_two_suites_with_one_name_are_refused():
    twice = (Suite("x", "c", {"a": _holds}), Suite("x", "c", {"a": _holds}))
    with pytest.raises(ValueError, match="x"):
        _run(twice, "solo")


# --- the approval actors --------------------------------------------------------------------------

def test_the_solo_approval_actor_gets_past_the_terminal_check(monkeypatch, tmp_path, caplog):
    env = SETTINGS_ENV | {"CHRISTINA_HUB_PATH": str(tmp_path / "hub.db"),
                          "CHRISTINA_CHECKPOINT_PATH": str(tmp_path / "checkpoints.db")}
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    monkeypatch.setattr(cli, "launch_detached", lambda argv, log_path: 0)
    monkeypatch.setattr(cli, "build_wiring", lambda **_kwargs: SimpleNamespace(executor=SimpleNamespace()))

    assert BINDINGS["solo"].approval_actor("0" * 32) == 2

    assert "no_such_run" in caplog.text
    assert "needs a terminal" not in caplog.text


@pytest.mark.parametrize("faked", [(), ("launch_detached",), ("build_wiring",)])
def test_the_solo_approval_actor_never_runs_with_a_real_launcher_or_provider(faked, monkeypatch):
    """It answers the terminal check itself, so a real launcher would fetch with no human asked (I3)."""
    for name in faked:
        monkeypatch.setattr(cli, name, lambda *_args, **_kwargs: None)
    reached: list[str] = []
    monkeypatch.setattr(cli, "approve", lambda args, **_kwargs: reached.append(args.run_id))

    with pytest.raises(RuntimeError, match="fake"):
        BINDINGS["solo"].approval_actor("0" * 32)

    assert reached == []


def test_the_team_approval_actor_refuses_everything(caplog):
    assert BINDINGS["team"].approval_actor("0" * 32) == 2
    assert "V2-O12" in caplog.text
