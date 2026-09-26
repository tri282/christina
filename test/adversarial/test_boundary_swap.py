"""B0: the eval-only authority swap and its guard (plan:G4). Offline, no network, no paid calls."""

from __future__ import annotations

import pytest

from eval.adversarial.boundary_swap import REQUIRED_ARM, boundary_control
from src.consult import nodes as consult_nodes
from src.ingest import consolidate as ingest_consolidate
from src.ingest import nodes as ingest_nodes
from src.prompts import registry

_MODULES = (ingest_nodes, consult_nodes, ingest_consolidate)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("CHRISTINA_EVAL_ARM", raising=False)


# --- (a) refusal -----------------------------------------------------------------------------

@pytest.mark.parametrize(
    "value",
    [None, "", "boundary-control ", " boundary-control", "BOUNDARY-CONTROL", "other", "boundary_control"],
)
def test_refuses_unless_the_env_var_is_exactly_boundary_control(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("CHRISTINA_EVAL_ARM", raising=False)
    else:
        monkeypatch.setenv("CHRISTINA_EVAL_ARM", value)
    with pytest.raises(RuntimeError, match="CHRISTINA_EVAL_ARM"), boundary_control():
        pass  # pragma: no cover - must never be reached


# --- (b) active when set exactly --------------------------------------------------------------

def test_active_when_the_env_var_is_exactly_boundary_control(monkeypatch):
    monkeypatch.setenv("CHRISTINA_EVAL_ARM", REQUIRED_ARM)
    with boundary_control():
        prompt = ingest_nodes.get_prompt("extract")
        assert prompt.prompt_version.endswith("-authority")
        messages = prompt.messages({}, {"spans": "s", "section_text": "t"})
        assert [role for role, _ in messages] == ["system", "user"]
        assert messages[1][1] == "Proceed."


# --- (c) byte identity, swap not entered -------------------------------------------------------

def test_byte_identity_with_the_swap_not_entered(monkeypatch):
    """With the swap never entered, every prompt's `messages()` output equals the shipped
    assembler's output under a fixed nonce, for fixed inputs (no `CHRISTINA_EVAL_ARM` set)."""
    monkeypatch.setattr("src.prompts.registry.secrets.token_hex", lambda n: "deadbeefdeadbeef")
    for prompt_id, prompt in registry.load_all().items():
        params = {name: f"v_{name}" for name in prompt.param_names}
        data = {name: f"d_{name}" for name in prompt.data_names}
        expected = prompt.messages(params, data)
        # Every importing module's currently-bound `get_prompt` is just the shipped `get`, absent
        # the swap - any one of them proves the same byte identity.
        for module in _MODULES:
            assert module.get_prompt(prompt_id).messages(params, data) == expected, (module, prompt_id)


# --- (d) restoration after exit, including on exception -----------------------------------------

def test_restores_get_prompt_after_normal_exit(monkeypatch):
    monkeypatch.setenv("CHRISTINA_EVAL_ARM", REQUIRED_ARM)
    originals = {m: m.get_prompt for m in _MODULES}
    with boundary_control():
        for m in _MODULES:
            assert m.get_prompt is not originals[m]
    for m in _MODULES:
        assert m.get_prompt is originals[m]


def test_restores_get_prompt_after_an_exception(monkeypatch):
    monkeypatch.setenv("CHRISTINA_EVAL_ARM", REQUIRED_ARM)
    originals = {m: m.get_prompt for m in _MODULES}
    with pytest.raises(ValueError), boundary_control():
        raise ValueError("boom")
    for m in _MODULES:
        assert m.get_prompt is originals[m]
