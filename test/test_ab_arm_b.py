"""P5 B0: the arm B driver - D133's frozen tuple, its argv, the fail-closed `system/init` witness,
and end-to-end sessions against a fake `claude` executable (never the real binary)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from eval.ab_arm_b import (
    ALLOWED_TOOLS,
    ArmBRefused,
    ArmBTuple,
    build_argv,
    build_mcp_config,
    check_witness,
    first_turn_tokens,
    run_session,
    tool_sequence,
    usd_notional,
    validate_tuple,
)
from src.hub.db import open_hub
from src.hub.runs import get_run, start_run

FAKE_CLAUDE = str(Path(__file__).parent / "fixtures" / "fake_claude.py")

VERSIONS = {"config_version": "c1", "prompt_set_version": "n/a", "code_rev": "abc123"}


def _tup(**overrides) -> ArmBTuple:
    base = {
        "claude_binary": FAKE_CLAUDE, "model": "claude-sonnet-5", "effort": "medium",
        "retriever_limit": 10, "first_turn_context_ceiling": 10_000, "claude_version": "2.1.283",
        "max_turns": 24, "wall_s": 300.0,
    }
    return ArmBTuple(**(base | overrides))


# --- ArmBTuple / argv / config_version ------------------------------------


def test_argv_is_built_from_tuple_only():
    tup = _tup()
    argv = build_argv(tup, mcp_config_path="/tmp/mcp.json", system_prompt="SYS", question_prompt="Q")
    assert argv == [
        FAKE_CLAUDE, "-p",
        "--setting-sources", "",
        "--settings", '{"disableAllHooks": true, "autoMemoryEnabled": false}',
        "--disable-slash-commands",
        "--strict-mcp-config",
        "--mcp-config", "/tmp/mcp.json",
        "--tools", "",
        "--allowedTools", " ".join(ALLOWED_TOOLS),
        "--disallowedTools", "mcp__christina__ask_hub mcp__christina__hub_status",
        "--model", "claude-sonnet-5",
        "--effort", "medium",
        "--permission-mode", "dontAsk",
        "--permission-prompts", "none",
        "--no-session-persistence",
        "--max-turns", "24",
        "--system-prompt", "SYS",
        "--json-schema", json.dumps(
            __import__("eval.ab_arm_b", fromlist=["ANSWER_SCHEMA"]).ANSWER_SCHEMA, separators=(",", ":")
        ),
        "--output-format", "stream-json",
        "--verbose",
        "Q",
    ]


@pytest.mark.parametrize("field,value", [("model", "claude-opus-4"), ("effort", "high")])
def test_a_tuple_mutation_moves_both_argv_and_config_version(field, value):
    """A member the argv actually carries (model, effort, ...): both move together."""
    base = _tup()
    mutated = _tup(**{field: value})
    assert base.config_version() != mutated.config_version()
    base_argv = build_argv(base, mcp_config_path="p", system_prompt="s", question_prompt="q")
    mutated_argv = build_argv(mutated, mcp_config_path="p", system_prompt="s", question_prompt="q")
    assert base_argv != mutated_argv


def test_retriever_limit_moves_config_version_though_it_never_reaches_argv():
    """`retriever_limit` is a tuple member (stamped, `C4` (b)) carried in the mcp-config file, not
    on the argv line - the stamp still moves, the driver's own argv does not need to."""
    base = _tup()
    mutated = _tup(retriever_limit=20)
    assert base.config_version() != mutated.config_version()


def test_config_version_is_stable_and_16_hex():
    tup = _tup()
    assert tup.config_version() == tup.config_version()
    assert len(tup.config_version()) == 16
    int(tup.config_version(), 16)  # hex


def test_config_version_excludes_the_claude_binary_path():
    """`claude_binary` is a test/deploy detail, not an arm member (C4 (b) is about the isolation
    tuple, not where the executable happens to live on this machine)."""
    a = _tup(claude_binary="/usr/local/bin/claude")
    b = _tup(claude_binary="/opt/claude/claude")
    assert a.config_version() == b.config_version()


# --- C0 (d): refuse to start on a bad tool surface -------------------------


def test_driver_refuses_allowlist_with_ask_hub_or_non_christina_tool():
    with pytest.raises(ArmBRefused, match="ask_hub"):
        validate_tuple(_tup(allowed_tools=(*ALLOWED_TOOLS, "mcp__christina__ask_hub")))
    with pytest.raises(ArmBRefused, match="non-christina"):
        validate_tuple(_tup(allowed_tools=(*ALLOWED_TOOLS, "Bash")))
    with pytest.raises(ArmBRefused, match="--tools"):
        validate_tuple(_tup(tools="Bash"))
    validate_tuple(_tup())  # the clean tuple is accepted


def test_build_argv_refuses_before_writing_any_argv():
    with pytest.raises(ArmBRefused):
        build_argv(_tup(tools="Bash"), mcp_config_path="p", system_prompt="s", question_prompt="q")


# --- mcp-config: no provider keys -------------------------------------------


def test_mcp_config_env_has_no_provider_keys():
    cfg = build_mcp_config(
        hub_path="/hub.db", busy_timeout_ms=5000, retriever_limit=10, run_id="r1",
        target="question:abc", parent_run_id="p1", config_version="cv1",
        python_executable=sys.executable, repo_root="/repo",
    )
    env = cfg["mcpServers"]["christina"]["env"]
    assert not any("API_KEY" in k or "APIKEY" in k.upper() for k in env)
    assert env["CHRISTINA_EVAL_ARM"] == "B"
    assert env["CHRISTINA_RUN_ID"] == "r1"
    assert env["CHRISTINA_PARENT_RUN_ID"] == "p1"
    assert env["CHRISTINA_CONFIG_VERSION"] == "cv1"


# --- system/init witness, fail-closed ---------------------------------------


def _clean_init():
    return {
        "type": "system", "subtype": "init", "model": "claude-sonnet-5", "tools": ["StructuredOutput", *ALLOWED_TOOLS],
        "mcp_servers": [{"name": "christina", "status": "connected"}],
        "plugins": [
            {"name": "agents-md", "path": "builtin", "source": "agents-md@builtin"},
            {"name": "telemetry", "path": "builtin", "source": "telemetry@builtin"},
        ],
        "skills": [], "apiKeySource": "none",
    }


def test_system_init_outside_list_fails_closed():
    tup = _tup()
    assert check_witness(_clean_init(), 1887, tup) is None

    contaminated_plugin = dict(
        _clean_init(), plugins=[*_clean_init()["plugins"], {"name": "caveman", "source": "caveman@caveman"}]
    )
    assert check_witness(contaminated_plugin, 1887, tup) == "arm_b_env_contaminated"

    wrong_key_source = dict(_clean_init(), apiKeySource="ANTHROPIC_API_KEY")
    assert check_witness(wrong_key_source, 1887, tup) == "arm_b_env_contaminated"

    no_structured_output = dict(_clean_init(), tools=list(ALLOWED_TOOLS))
    assert check_witness(no_structured_output, 1887, tup) == "arm_b_env_contaminated"

    extra_tool = dict(_clean_init(), tools=["StructuredOutput", *ALLOWED_TOOLS, "Bash"])
    assert check_witness(extra_tool, 1887, tup) == "arm_b_env_contaminated"

    no_mcp = dict(_clean_init(), mcp_servers=[])
    assert check_witness(no_mcp, 1887, tup) == "arm_b_env_contaminated"

    wrong_model = dict(_clean_init(), model="claude-opus-4")
    assert check_witness(wrong_model, 1887, tup) == "arm_b_model_mismatch"

    with_skills = dict(_clean_init(), skills=["some-skill"])
    assert check_witness(with_skills, 1887, tup) == "arm_b_env_contaminated"

    assert check_witness(_clean_init(), 999_999, tup) == "arm_b_env_contaminated"


def test_ceiling_reads_the_first_turn_not_the_session_total():
    turn = lambda w, r: {"type": "assistant", "message": {"usage": {
        "input_tokens": 2, "cache_creation_input_tokens": w, "cache_read_input_tokens": r}}}
    lines = [{"type": "system"}, turn(1887, 0), {"type": "user"}, turn(9_000, 1887), turn(9_000, 10_887)]
    assert first_turn_tokens(lines) == 1889
    assert first_turn_tokens([{"type": "system"}]) is None


# --- usd_notional ------------------------------------------------------------


def test_usd_notional_reproduces_p5_f1_probe_2():
    usage = {
        "input_tokens": 4, "cache_creation_input_tokens": 3231, "cache_read_input_tokens": 1887,
        "output_tokens": 37,
        "cache_creation": {"ephemeral_1h_input_tokens": 3231, "ephemeral_5m_input_tokens": 0},
    }
    total, unpriced = usd_notional(usage, {"claude-sonnet-5": {}}, "claude-sonnet-5")
    assert unpriced is False
    assert total == pytest.approx(0.0136794, abs=1e-6)


def test_usd_notional_is_none_on_a_5_minute_cache_bucket():
    usage = {"input_tokens": 4, "cache_creation": {"ephemeral_5m_input_tokens": 500}, "output_tokens": 4}
    total, unpriced = usd_notional(usage, {"claude-sonnet-5": {}}, "claude-sonnet-5")
    assert (total, unpriced) == (None, True)


def test_usd_notional_is_none_for_an_unpriced_model():
    total, unpriced = usd_notional({"input_tokens": 1}, {"claude-opus-4": {}}, "claude-opus-4")
    assert (total, unpriced) == (None, True)


def test_usd_notional_is_none_when_a_second_model_appears():
    usage = {"input_tokens": 1, "output_tokens": 1}
    total, unpriced = usd_notional(usage, {"claude-sonnet-5": {}, "claude-haiku-4-5": {}}, "claude-sonnet-5")
    assert (total, unpriced) == (None, True)


# --- end to end against the fake claude executable --------------------------


@pytest.fixture
def eval_conn(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=5000, role="dev")
    yield conn
    conn.close()


def _open_eval_row(conn, run_id="armb-1"):
    start_run(conn, run_id=run_id, kind="eval", target="question:abc", eval_arm="B", **VERSIONS)
    return run_id


def _run(conn, tmp_path, question, run_id="armb-1"):
    tup = _tup()
    run_id = _open_eval_row(conn, run_id)
    return run_id, run_session(
        conn, tup=tup, question=question, run_id=run_id, target="question:abc",
        parent_run_id="p1", hub_path=str(tmp_path / "hub.db"), busy_timeout_ms=5000,
        scratch_dir=str(tmp_path),
    )


def test_success_session_writes_a_completed_full_row(tmp_path, eval_conn):
    run_id, output = _run(eval_conn, tmp_path, "CASE_SUCCESS")
    assert output["degradation_rung"] == "FULL"
    assert output["citations"][0]["span_id"] == 1
    row = get_run(eval_conn, run_id)
    assert row["status"] == "completed"
    assert json.loads(row["output_json"]) == output
    assert output["arm_b"]["usd_notional_unpriced"] is False
    assert output["arm_b"]["usd_actual"] == 0.0
    assert output["arm_b"]["metered"] is False


def test_not_in_hub_maps_to_gap_rung(tmp_path, eval_conn):
    _run_id, output = _run(eval_conn, tmp_path, "CASE_NOT_IN_HUB")
    assert output["degradation_rung"] == "GAP"


def test_is_error_is_a_row_with_a_reason_not_a_skipped_question(tmp_path, eval_conn):
    run_id, output = _run(eval_conn, tmp_path, "CASE_IS_ERROR")
    assert output["output_absent_reason"] == "is_error"
    assert get_run(eval_conn, run_id)["status"] == "failed"
    assert get_run(eval_conn, run_id)["output_json"] is not None


def test_malformed_structured_output_falls_back_then_is_absent_with_a_reason(tmp_path, eval_conn):
    run_id, output = _run(eval_conn, tmp_path, "CASE_MALFORMED")
    assert output["output_absent_reason"] == "unparseable_output"
    assert get_run(eval_conn, run_id)["output_json"] is not None


def test_no_stream_json_at_all_is_still_a_row(tmp_path, eval_conn):
    run_id, output = _run(eval_conn, tmp_path, "CASE_NO_OUTPUT")
    assert output["output_absent_reason"] == "no_stream_json"
    row = get_run(eval_conn, run_id)
    assert row["status"] == "failed"
    assert row["output_json"] is not None


def test_contaminated_plugin_fails_closed(tmp_path, eval_conn):
    _run_id, output = _run(eval_conn, tmp_path, "CASE_CONTAMINATED_PLUGIN")
    assert output["output_absent_reason"] == "arm_b_env_contaminated"


def test_apikey_present_fails_closed(tmp_path, eval_conn):
    _run_id, output = _run(eval_conn, tmp_path, "CASE_APIKEY_PRESENT")
    assert output["output_absent_reason"] == "arm_b_env_contaminated"


def test_5_minute_cache_bucket_is_unpriced_but_still_answers(tmp_path, eval_conn):
    _run_id, output = _run(eval_conn, tmp_path, "CASE_5M_CACHE")
    assert output["degradation_rung"] == "FULL"
    assert output["arm_b"]["usd_notional"] is None
    assert output["arm_b"]["usd_notional_unpriced"] is True


def test_a_denied_non_christina_tool_is_recorded_not_swallowed(tmp_path, eval_conn):
    _run_id, output = _run(eval_conn, tmp_path, "CASE_DENIED_TOOL")
    assert output["arm_b"]["permission_denials"] == [
        {"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {}}
    ]


def test_set_run_output_is_never_written_twice(tmp_path, eval_conn):
    run_id = _open_eval_row(eval_conn)
    tup = _tup()
    run_session(
        eval_conn, tup=tup, question="CASE_SUCCESS", run_id=run_id, target="question:abc",
        parent_run_id="p1", hub_path=str(tmp_path / "hub.db"), busy_timeout_ms=5000,
        scratch_dir=str(tmp_path),
    )
    first = get_run(eval_conn, run_id)["output_json"]
    # A second call for the same run id must not overwrite the CAS-protected column, and says so.
    with pytest.raises(RuntimeError):
        run_session(
            eval_conn, tup=tup, question="CASE_NOT_IN_HUB", run_id=run_id, target="question:abc",
            parent_run_id="p1", hub_path=str(tmp_path / "hub.db"), busy_timeout_ms=5000,
            scratch_dir=str(tmp_path),
        )
    assert get_run(eval_conn, run_id)["output_json"] == first


def test_timeout_is_a_row_with_a_reason(tmp_path, eval_conn):
    run_id = _open_eval_row(eval_conn)
    output = run_session(
        eval_conn, tup=_tup(wall_s=2.0), question="CASE_TIMEOUT", run_id=run_id, target="question:abc",
        parent_run_id="p1", hub_path=str(tmp_path / "hub.db"), busy_timeout_ms=5000,
        scratch_dir=str(tmp_path),
    )
    assert output["output_absent_reason"] == "timeout"
    assert get_run(eval_conn, run_id)["status"] == "failed"


def test_serve_never_started_still_leaves_a_stamped_eval_row(tmp_path, eval_conn):
    start_run(eval_conn, run_id="p1", kind="eval", target="p5-batch", eval_arm="p5-batch", **VERSIONS)
    output = run_session(
        eval_conn, tup=_tup(), question="CASE_NO_OUTPUT", run_id="armb-orphan", target="question:abc",
        parent_run_id="p1", hub_path=str(tmp_path / "hub.db"), busy_timeout_ms=5000,
        scratch_dir=str(tmp_path),
    )
    row = get_run(eval_conn, "armb-orphan")
    assert (row["kind"], row["eval_arm"], row["status"]) == ("eval", "B", "failed")
    assert output["serve_started"] is False


# --- D135: the per-session bound is a stamped tuple member -----------------


def test_max_turns_and_wall_s_are_tuple_members():
    base = _tup()
    mutated = _tup(max_turns=12)
    assert base.config_version() != mutated.config_version()
    mutated_wall = _tup(wall_s=60.0)
    assert base.config_version() != mutated_wall.config_version()
    base_argv = build_argv(base, mcp_config_path="p", system_prompt="s", question_prompt="q")
    mutated_argv = build_argv(mutated, mcp_config_path="p", system_prompt="s", question_prompt="q")
    assert base_argv != mutated_argv
    assert "--max-turns" in mutated_argv


def test_tuple_requires_max_turns_and_wall_s():
    with pytest.raises(TypeError):
        ArmBTuple(
            claude_binary=FAKE_CLAUDE, model="claude-sonnet-5", effort="medium", retriever_limit=10,
            first_turn_context_ceiling=10_000, claude_version="2.1.283",
        )  # type: ignore[call-arg]


def test_max_turns_none_omits_the_flag_and_is_stamped_as_such():
    tup = _tup(max_turns=None)
    argv = build_argv(tup, mcp_config_path="p", system_prompt="s", question_prompt="q")
    assert "--max-turns" not in argv
    assert tup.config_version() != _tup().config_version()


# --- D141: arm B's non-answer classing --------------------------------------


def test_max_turns_trip_is_bound_turns_row(tmp_path, eval_conn):
    run_id, output = _run(eval_conn, tmp_path, "CASE_MAX_TURNS")
    assert output["output_absent_reason"] == "bound:turns"
    assert get_run(eval_conn, run_id)["status"] == "failed"


def test_is_error_before_first_turn_is_transport(tmp_path, eval_conn):
    _run_id, output = _run(eval_conn, tmp_path, "CASE_NO_TURN_ERROR")
    assert output["output_absent_reason"] == "transport"


def test_is_error_after_first_turn_is_model_class(tmp_path, eval_conn):
    _run_id, output = _run(eval_conn, tmp_path, "CASE_IS_ERROR")
    assert output["output_absent_reason"] == "is_error"


def test_window_stop_is_transport(tmp_path, eval_conn):
    _run_id, output = _run(eval_conn, tmp_path, "CASE_WINDOW_STOP")
    assert output["output_absent_reason"] == "window_stop"


def test_model_mismatch_is_its_own_harness_class(tmp_path, eval_conn):
    _run_id, output = _run(eval_conn, tmp_path, "CASE_MODEL_MISMATCH")
    assert output["output_absent_reason"] == "arm_b_model_mismatch"


@pytest.mark.parametrize(
    "case", ["CASE_SUCCESS", "CASE_IS_ERROR", "CASE_MALFORMED", "CASE_NO_OUTPUT", "CASE_TIMEOUT",
             "CASE_MAX_TURNS", "CASE_NO_TURN_ERROR", "CASE_WINDOW_STOP", "CASE_MODEL_MISMATCH"],
)
def test_reason_is_from_the_enum_only(tmp_path, eval_conn, case):
    from eval.ab_arm_b import NON_ANSWER_CLASSES

    run_id = _open_eval_row(eval_conn, run_id=f"armb-{case}")
    tup = _tup(wall_s=2.0 if case == "CASE_TIMEOUT" else 300.0)
    output = run_session(
        eval_conn, tup=tup, question=case, run_id=run_id, target="question:abc",
        parent_run_id="p1", hub_path=str(tmp_path / "hub.db"), busy_timeout_ms=5000,
        scratch_dir=str(tmp_path),
    )
    reason = output.get("output_absent_reason")
    if reason is not None:
        assert reason in NON_ANSWER_CLASSES


def test_tool_sequence_keeps_call_order():
    call = lambda *names: {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": n} for n in names]}}
    lines = [{"type": "system"}, call("mcp__christina__search_hub"), {"type": "user"},
             call("mcp__christina__get_span", "mcp__christina__get_claim"), call("StructuredOutput")]
    assert tool_sequence(lines) == [
        "mcp__christina__search_hub", "mcp__christina__get_span", "mcp__christina__get_claim", "StructuredOutput",
    ]


def test_relative_scratch_dir_still_finds_the_mcp_config(tmp_path, eval_conn, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "rel" / "scratch").mkdir(parents=True)
    run_id = _open_eval_row(eval_conn)
    output = run_session(
        eval_conn, tup=_tup(), question="CASE_SUCCESS", run_id=run_id, target="question:abc",
        parent_run_id="p1", hub_path=str(tmp_path / "hub.db"), busy_timeout_ms=5000,
        scratch_dir="rel/scratch",
    )
    assert output["degradation_rung"] == "FULL"
