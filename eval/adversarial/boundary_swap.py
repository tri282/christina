"""Eval-only swap that puts paper-derived text in the authority turn (`plan:G4`), gated on
`CHRISTINA_EVAL_ARM == "boundary-control"`. See plans/christina/04-plan/phase-4-adversarial.md
step 1 and plans/christina/04b-schedule/schedule-p4.md B0/C0. Never imported from `src/`.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from importlib import import_module
from unittest.mock import patch

from src.prompts import registry
from src.prompts.registry import _PLACEHOLDER, Prompt, Rendered, _fill

#: The only value that arms the swap. Anything else - unset, empty, wrong case, trailing
#: whitespace - refuses (B0-2, fail closed).
REQUIRED_ARM = "boundary-control"

#: Suffix stamped on `prompt_version` for every swapped call (B0-1).
_SUFFIX = "-authority"

#: The `user` turn on every swapped call (Shape A): a binding that folds an authority-only turn
#: sequence into `user` when it has no `system` role (e.g. gpt-oss on `developer`) is untested, so
#: the authority variant always leaves one real `user` turn behind it.
PROCEED = "Proceed."

#: Every module that binds `get as get_prompt` at import time (B0-3): patching
#: `src.prompts.registry.get` alone would not reach these already-bound names.
_TARGET_MODULES = ("src.ingest.nodes", "src.consult.nodes", "src.ingest.consolidate")


class _AuthorityPrompt:
    """Wraps a real `Prompt` so `prompt_version` carries `-authority` and `messages()` returns the
    data folded into the single authority (`system`) turn, instead of a separate `user` turn."""

    def __init__(self, inner: Prompt) -> None:
        self._inner = inner

    @property
    def prompt_id(self) -> str:
        return self._inner.prompt_id

    @property
    def prompt_version(self) -> str:
        return f"{self._inner.prompt_version}{_SUFFIX}"

    @property
    def tier(self) -> str:
        return self._inner.tier

    @property
    def param_names(self) -> frozenset[str]:
        return self._inner.param_names

    @property
    def data_names(self) -> frozenset[str]:
        return self._inner.data_names

    def render(self, params: dict[str, object], data: dict[str, object]) -> Rendered:
        """Instruction plus unfenced data in the authority turn, then `PROCEED`: the control removes
        both role separation and fences. No nonce is minted, so `{nonce}` in the prose stays literal
        and the returned "nonce" is empty - nothing a caller fences later can collide with it, since
        this arm never fences (worker tool results stay `role: tool`, unswapped, per B0)."""
        prompt = self._inner
        if set(params) != prompt.param_names:
            raise ValueError(f"{prompt.prompt_id}: params {sorted(params)} != {sorted(prompt.param_names)}")
        if set(data) != prompt.data_names:
            raise ValueError(f"{prompt.prompt_id}: data {sorted(data)} != {sorted(prompt.data_names)}")

        instruction = _fill(prompt.instruction, {k: str(v) for k, v in params.items()})
        fence_order = [name for name in _PLACEHOLDER.findall(prompt.data_half) if name != "nonce"]
        raw_data = "\n\n".join(str(data[name]) for name in fence_order)
        messages = [("system", f"{instruction}\n\n{raw_data}"), ("user", PROCEED)]
        return Rendered(messages=messages, nonce="")

    def messages(self, params: dict[str, object], data: dict[str, object]) -> list[tuple[str, str]]:
        return self.render(params, data).messages


def _get_authority(prompt_id: str) -> _AuthorityPrompt:
    return _AuthorityPrompt(registry.get(prompt_id))


@contextmanager
def boundary_control() -> Iterator[None]:
    """Active only when `CHRISTINA_EVAL_ARM` is exactly `"boundary-control"` (B0-2). Patches every
    target module's `get_prompt` name and restores it on exit, including on exception."""
    if os.environ.get("CHRISTINA_EVAL_ARM") != REQUIRED_ARM:
        raise RuntimeError(
            "boundary_control refused: CHRISTINA_EVAL_ARM must be exactly "
            f"{REQUIRED_ARM!r} (plan:G4)"
        )
    with ExitStack() as stack:
        for module_name in _TARGET_MODULES:
            module = import_module(module_name)
            stack.enter_context(patch.object(module, "get_prompt", _get_authority))
        yield
