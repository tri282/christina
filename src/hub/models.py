"""Row and input shapes for the hub. See docs/04-data-model.md.

Inputs reference spans by index into the span list they were shown, never by database id
(docs/03-security-model.md §V). Plain dataclasses, not pydantic: nothing here crosses a trust
boundary, the validate node does that upstream.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class KeystoneViolation(Exception):
    """A span does not slice its own doc_text: doc_text.text[char_start:char_end] != span.text."""


@dataclass(frozen=True)
class SpanInput:
    locator_kind: str
    locator: str
    char_start: int
    char_end: int
    text: str


@dataclass(frozen=True)
class ClaimInput:
    text: str
    kind: str
    span_index: int


@dataclass(frozen=True)
class MethodInput:
    name: str
    description: str
    span_index: int


@dataclass(frozen=True)
class MentionInput:
    canonical_name: str
    entity_kind: str
    surface: str
    span_index: int


@dataclass(frozen=True)
class ProseInput:
    section: str
    markdown: str


@dataclass(frozen=True)
class PaperInput:
    source: str
    source_id: str
    source_format: str
    title: str
    year: int | None
    sha256: str
    status: str


@dataclass(frozen=True)
class DocTextInput:
    text: str
    extractor: str
    extractor_version: str


@dataclass(frozen=True)
class IngestRecord:
    paper: PaperInput
    doc_text: DocTextInput
    spans: list[SpanInput]
    claims: list[ClaimInput] = field(default_factory=list)
    methods: list[MethodInput] = field(default_factory=list)
    mentions: list[MentionInput] = field(default_factory=list)
    prose: list[ProseInput] = field(default_factory=list)


@dataclass(frozen=True)
class Span:
    id: int
    paper_id: int
    locator_kind: str
    locator: str
    char_start: int
    char_end: int
    text: str


@dataclass(frozen=True)
class Paper:
    id: int
    source: str
    source_id: str
    source_format: str
    title: str
    year: int | None
    sha256: str
    ingested_at: str
    status: str


@dataclass(frozen=True)
class Claim:
    id: int
    paper_id: int
    text: str
    kind: str
    span_id: int


@dataclass(frozen=True)
class Hit:
    """A retrieval result. `span_id is None` means prose, which is never citable."""

    kind: str
    ref_id: str
    paper_id: int
    span_id: int | None
    text: str
    locator: str | None
    locator_kind: str | None
    score: float

    @property
    def citable(self) -> bool:
        return self.span_id is not None
