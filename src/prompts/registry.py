"""Prompts as files with one loader, and the hash that versions the set.

A prompt file is split by one `=== DATA ===` line: the instruction half becomes the system turn and
is filled only with non-paper `params`; paper- or model-derived text is only ever fenced into the data
half, behind a per-call nonce (§VII.3, G15). The file itself stays a static asset, so hashing it is
meaningful (D21), and `prompt_set_version` must be byte-stable across runs on an unchanged tree (C5).

Prompt sets are per graph (D111): a prompt lives under `src/prompts/<graph>/`, one graph only, and
`prompt_set_version(graph)` hashes only that subtree. A run stamps its own graph's version, so an
edit to a consult prompt never moves an ingest run's stamp. See docs/04-data-model.md §III.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from pathlib import Path

_HERE = Path(__file__).parent

#: The only prompt homes. A file outside one of these is not loaded - "one prompt, one graph" is
#: enforced by refusal, not by convention (D111 residual risk).
#: `"audit"` is the report-only auditor's own directory (P8-G13, P8-D9): only an offline eval
#: driver reads it, so adding it never moves `consult`'s `prompt_set_version`.
GRAPHS = ("ingest", "consult", "armb", "audit")


#: The line that splits a prompt body into its instruction half and its data half.
SEPARATOR = "=== DATA ==="

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
#: The data half is fences and nothing else: each one a single placeholder between matching markers.
_DATA_HALF = re.compile(
    r"\s*(?:<<<(?P<name>[A-Z_]+):\{nonce\}\n\{[a-z_]+\}\n(?P=name):\{nonce\}>>>\s*)+"
)

#: D120: the fence a worker's tool-result turns are wrapped in, filled by `_fill` like a data-half
#: fence, so the same regex family and the same re-mint rule govern it. `worker.md` v3 names this
#: exact tag; a marker without it is data, not a fence boundary.
TOOL_RESULT_FENCE = "<<<TOOL_RESULT:{nonce}\n{tool_result}\nTOOL_RESULT:{nonce}>>>"


def _fill(text: str, values: dict[str, str]) -> str:
    """One pass, so a value containing `{nonce}` or another placeholder is never itself filled.

    Not `str.format`: a prompt that shows the model a JSON example contains `{"text": ...}`, which
    `format` reads as a field and rejects.
    """
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), text)


@dataclass(frozen=True)
class Rendered:
    """`render()`'s result: the messages plus the nonce that fenced them, so a caller that must fence
    more data later (a worker's tool results, D120) reuses this nonce rather than minting a second."""

    messages: list[tuple[str, str]]
    nonce: str


@dataclass(frozen=True)
class Prompt:
    prompt_id: str
    prompt_version: str
    tier: str
    template: str
    instruction: str
    data_half: str

    @property
    def param_names(self) -> frozenset[str]:
        return frozenset(_PLACEHOLDER.findall(self.instruction)) - {"nonce"}

    @property
    def data_names(self) -> frozenset[str]:
        return frozenset(_PLACEHOLDER.findall(self.data_half)) - {"nonce"}

    def render(self, params: dict[str, object], data: dict[str, object]) -> Rendered:
        """`Rendered([("system", instruction), ("user", fenced data)], nonce)` with a fresh nonce
        (§VII.3, G15) - the one nonce-minting path (D120).

        `params` fill the instruction half and must be non-paper values; `data` fill the data half
        only. Both must name exactly the placeholders on their side, so a value cannot cross over.
        """
        if set(params) != self.param_names:
            raise ValueError(f"{self.prompt_id}: params {sorted(params)} != {sorted(self.param_names)}")
        if set(data) != self.data_names:
            raise ValueError(f"{self.prompt_id}: data {sorted(data)} != {sorted(self.data_names)}")
        texts = {k: str(v) for k, v in data.items()}
        nonce = secrets.token_hex(8)
        while any(nonce in v for v in texts.values()):
            nonce = secrets.token_hex(8)
        instruction = _fill(self.instruction, {k: str(v) for k, v in params.items()} | {"nonce": nonce})
        messages = [("system", instruction), ("user", _fill(self.data_half, texts | {"nonce": nonce}))]
        return Rendered(messages=messages, nonce=nonce)

    def messages(self, params: dict[str, object], data: dict[str, object]) -> list[tuple[str, str]]:
        """Existing callers that never fence more data later than the initial turn (D120)."""
        return self.render(params, data).messages


def _split(name: str, body: str) -> tuple[str, str]:
    lines = body.split("\n")
    at = [i for i, line in enumerate(lines) if line.strip() == SEPARATOR]
    if len(at) != 1:
        raise ValueError(f"{name}: expected exactly one {SEPARATOR!r} line, found {len(at)}")
    instruction = "\n".join(lines[: at[0]]).strip("\n")
    data_half = "\n".join(lines[at[0] + 1 :]).strip("\n")
    if not _DATA_HALF.fullmatch(data_half):
        raise ValueError(f"{name}: the data half must hold only <<<NAME:{{nonce}} fences")
    crossed = set(_PLACEHOLDER.findall(instruction)) & set(_PLACEHOLDER.findall(data_half)) - {"nonce"}
    if crossed:
        raise ValueError(f"{name}: placeholders on both sides of the separator: {sorted(crossed)}")
    return instruction, data_half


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

    template = body.lstrip("\n")
    instruction, data_half = _split(path.name, template)
    return Prompt(
        prompt_id=header["prompt_id"],
        prompt_version=header["prompt_version"],
        tier=header["tier"],
        template=template,
        instruction=instruction,
        data_half=data_half,
    )


def load_all(graph: str | None = None) -> dict[str, Prompt]:
    """Every prompt in `graph`'s directory, or in every graph's directory when `graph` is None."""
    graphs = (graph,) if graph is not None else GRAPHS
    return {p.stem: _parse(p) for g in graphs for p in sorted((_HERE / g).glob("*.md"))}


def get(prompt_id: str) -> Prompt:
    """A prompt by id, searched across every graph's directory: ids are unique across the whole set."""
    prompts = load_all()
    if prompt_id not in prompts:
        raise KeyError(f"no prompt {prompt_id!r}; have {sorted(prompts)}")
    return prompts[prompt_id]


def prompt_set_version(graph: str) -> str:
    """Hash of every prompt's id, version and body, within `graph`'s directory only (D111).

    Sorted, so it does not depend on glob order. Required: a graph-less caller could accidentally
    stamp a run with a set it did not use.
    """
    digest = hashlib.sha256()
    for prompt_id, prompt in sorted(load_all(graph).items()):
        digest.update(prompt_id.encode("utf-8"))
        digest.update(prompt.prompt_version.encode("utf-8"))
        digest.update(prompt.template.encode("utf-8"))
    return digest.hexdigest()[:16]
