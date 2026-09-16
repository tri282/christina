"""Prompts as files with one loader, and the hash that versions the set.

A prompt is never assembled from paper content, so hashing a static asset is meaningful (D21 keeps
paper text in the hub, not in a template). `prompt_set_version` must be byte-stable across runs on an
unchanged tree — C5 checks exactly that. See docs/04-data-model.md §III.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

_HERE = Path(__file__).parent


@dataclass(frozen=True)
class Prompt:
    prompt_id: str
    prompt_version: str
    tier: str
    template: str

    def render(self, **values: object) -> str:
        """Substitute only the declared placeholders.

        Not `str.format`: a prompt that shows the model a JSON example contains `{"text": ...}`,
        which `format` reads as a field and rejects. Explicit replacement keeps the prompt writable
        in the language the model must answer in.
        """
        rendered = self.template
        for name, value in values.items():
            rendered = rendered.replace("{" + name + "}", str(value))
        return rendered


def _parse(path: Path) -> Prompt:
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("---\n"):
        raise ValueError(f"{path.name}: missing front matter")
    _, front, body = raw.split("---\n", 2)

    header: dict[str, str] = {}
    for line in front.splitlines():
        if not line.strip():
            continue
        key, _, value = line.partition(":")
        header[key.strip()] = value.strip()

    missing = {"prompt_id", "prompt_version", "tier"} - header.keys()
    if missing:
        raise ValueError(f"{path.name}: front matter missing {', '.join(sorted(missing))}")
    if header["prompt_id"] != path.stem:
        raise ValueError(f"{path.name}: prompt_id {header['prompt_id']!r} does not match the filename")

    return Prompt(
        prompt_id=header["prompt_id"],
        prompt_version=header["prompt_version"],
        tier=header["tier"],
        template=body.lstrip("\n"),
    )


def load_all() -> dict[str, Prompt]:
    return {p.stem: _parse(p) for p in sorted(_HERE.glob("*.md"))}


def get(prompt_id: str) -> Prompt:
    prompts = load_all()
    if prompt_id not in prompts:
        raise KeyError(f"no prompt {prompt_id!r}; have {sorted(prompts)}")
    return prompts[prompt_id]


def prompt_set_version() -> str:
    """Hash of every prompt's id, version and body. Sorted, so it does not depend on glob order."""
    digest = hashlib.sha256()
    for prompt_id, prompt in sorted(load_all().items()):
        digest.update(prompt_id.encode("utf-8"))
        digest.update(prompt.prompt_version.encode("utf-8"))
        digest.update(prompt.template.encode("utf-8"))
    return digest.hexdigest()[:16]
