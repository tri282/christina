"""Prompt registry: front matter is required, and prompt_set_version is byte-stable."""

from __future__ import annotations

import pytest

from src.prompts.registry import get, load_all, prompt_set_version


def test_both_p0_prompts_load():
    prompts = load_all()
    assert set(prompts) == {"extract", "summarize"}
    assert all(p.tier == "cheap" for p in prompts.values())


def test_prompt_set_version_is_stable():
    assert prompt_set_version() == prompt_set_version()
    assert len(prompt_set_version()) == 16


def test_an_unknown_prompt_raises():
    with pytest.raises(KeyError):
        get("nonexistent")


def test_render_fills_the_template():
    rendered = get("summarize").render(section_text="Some section.")
    assert "Some section." in rendered
    assert "{section_text}" not in rendered


def test_prompt_set_version_is_identical_across_processes():
    """C5(b): two hashes on an unchanged tree must be byte-identical.

    Separate interpreters with different PYTHONHASHSEED, because seed-dependent iteration order is
    how a registry hash silently stops being reproducible.
    """
    import os
    import subprocess
    import sys

    code = "from src.prompts.registry import prompt_set_version; print(prompt_set_version())"
    out = [
        subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            cwd=os.getcwd(),
            env=os.environ | {"PYTHONHASHSEED": seed, "PYTHONPATH": os.getcwd()},
        ).stdout.strip()
        for seed in ("0", "12345")
    ]
    assert out[0] == out[1] == prompt_set_version()
