"""Prompt registry: front matter is required, and prompt_set_version is byte-stable."""

from __future__ import annotations

import pytest

from src.prompts.registry import get, load_all, prompt_set_version


def test_every_prompt_loads():
    prompts = load_all()
    assert set(prompts) == {
        "extract", "summarize", "digest", "merge", "plan", "worker", "judge", "synthesize", "propose",
    }
    assert {p.prompt_id: p.tier for p in prompts.values()} == {
        "extract": "deep", "summarize": "cheap", "digest": "deep", "merge": "deep",
        "plan": "cheap", "worker": "cheap", "judge": "cheap", "synthesize": "deep", "propose": "deep",
    }


def test_load_all_scopes_to_one_graph():
    assert set(load_all("ingest")) == {"extract", "summarize", "digest", "merge"}
    assert set(load_all("consult")) == {"plan", "worker", "judge", "synthesize", "propose"}


def test_prompt_set_version_is_stable():
    assert prompt_set_version("ingest") == prompt_set_version("ingest")
    assert len(prompt_set_version("ingest")) == 16


def test_prompt_set_version_is_scoped_per_graph():
    """D111: a consult-only prompt edit never moves the ingest stamp."""
    assert prompt_set_version("ingest") == "3aaa69aa206e68f3"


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

    code = "from src.prompts.registry import prompt_set_version; print(prompt_set_version('ingest'))"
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
    assert out[0] == out[1] == prompt_set_version("ingest")


def test_a_prompt_carries_its_id_and_version_for_stamping():
    """§IV.4: every run_step records which prompt produced it, so two prompt versions never pool."""
    extract = get("extract")
    assert (extract.prompt_id, extract.prompt_version) == ("extract", "7")
    assert extract.tier == "deep"  # D39


def test_a_prompt_may_contain_json_examples():
    """`str.format` would read {"text": ...} as a field; prompts must be able to show JSON."""
    from src.prompts.registry import Prompt

    prompt = Prompt(prompt_id="x", prompt_version="1", tier="cheap",
                    template='Return {"text": "..."} for {section_text}')
    assert prompt.render(section_text="the body") == 'Return {"text": "..."} for the body'


def test_rendering_leaves_no_placeholder_behind():
    rendered = get("extract").render(spans="[0] p. 1: x", section_text="body text")
    assert "{spans}" not in rendered and "{section_text}" not in rendered
