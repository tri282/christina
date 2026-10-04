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
    char_start: int | None = None
    char_end: int | None = None


@dataclass(frozen=True)
class MethodInput:
    name: str
    description: str
    span_index: int
    char_start: int | None = None
    char_end: int | None = None


@dataclass(frozen=True)
class MentionInput:
    canonical_name: str
    entity_kind: str
    surface: str
    span_index: int
    char_start: int | None = None
    char_end: int | None = None


@dataclass(frozen=True)
class ProseInput:
    section: str
    markdown: str


@dataclass(frozen=True)
class FindingInput:
    """A `digest` node's proposed finding. Claims referenced by local index into the claim list the
    node ran over, never by id (docs/03-security-model.md §V; D47 item 3)."""

    text: str
    kind: str  # 'verbatim' | 'synthesized' (D61)
    role: str  # 'problem' | 'approach' | 'result' | 'limitation' (D61), model-supplied, report-only
    rules_version: str
    claim_indices: list[int]
    canonical_claim_index: int | None = None  # local index, verbatim only (D61)
    title: str = ""  # digest v2's per-finding title (D72), model-supplied, report-only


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
class ScreenRow:
    """One `span_screen` row by span index (D187); `p` is None unless `outcome == 'scored'`."""

    span_index: int
    stage: str
    model: str
    question_version: str
    outcome: str
    p: float | None = None


@dataclass(frozen=True)
class ScreenRecord:
    """A paper's screen result: the per-span trail, and the hold reason (None when it passed)."""

    rows: list[ScreenRow] = field(default_factory=list)
    hold_reason: str | None = None


@dataclass(frozen=True)
class IngestRecord:
    paper: PaperInput
    doc_text: DocTextInput
    spans: list[SpanInput]
    claims: list[ClaimInput] = field(default_factory=list)
    methods: list[MethodInput] = field(default_factory=list)
    mentions: list[MentionInput] = field(default_factory=list)
    prose: list[ProseInput] = field(default_factory=list)
    #: D187: `persist` refuses a record without one.
    screen: ScreenRecord | None = None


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
    #: R5 (D202): the claim's own kind on a claim hit; None for method and prose hits.
    claim_kind: str | None = None

    @property
    def citable(self) -> bool:
        return self.span_id is not None


@dataclass(frozen=True)
class RunStep:
    """One `run_step` row. Built by the executor, written by `src/hub/runs.py`."""

    run_id: str
    seq: int
    node: str
    tool: str
    args_hash: str
    decision: str
    decide_version: str
    checks_applied: str
    #: Which fan-out worker made the call, i.e. the section index. None for a linear node. Passed
    #: explicitly, never read off the logging ContextVar: a trace row must not depend on an ambient
    #: value a caller can forget to set.
    worker_idx: int | None = None
    tier: str | None = None
    model: str | None = None
    prompt_id: str | None = None
    prompt_version: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    usage_estimated: bool = False
    usd_actual: float | None = None
    usd_notional: float | None = None
    degraded_capability: str | None = None
    latency_ms: float | None = None
    error: str | None = None
    #: Canonical `json.dumps` bytes of the tool args, granular READ tools' allow rows only (D160).
    args_json: str | None = None
    #: `["kind:ref_id", ...]` in returned rank order on `search_hub` allow rows; base arXiv ids in rank
    #: order on an answering `paper.lookup` row (D194).
    result_refs: str | None = None
    #: Router-reported upstream host on router calls; the host actually called on lookup rows (D194).
    upstream: str | None = None


@dataclass(frozen=True)
class SpanDetail:
    """`get_span` result. `suspect` is the boolean projection of `suspect_span` (any rule, D98)."""

    id: int
    paper_id: int
    locator_kind: str
    locator: str
    char_start: int
    char_end: int
    text: str
    suspect: bool


@dataclass(frozen=True)
class ClaimDetail:
    """`get_claim` result. `finding_id` is 0-or-1 (D63's unique index on finding_claim.claim_id)."""

    id: int
    paper_id: int
    text: str
    kind: str
    span_id: int
    char_start: int | None
    char_end: int | None
    locator: str
    suspect: bool
    finding_id: int | None


@dataclass(frozen=True)
class MethodDetail:
    id: int
    name: str
    description: str
    span_id: int
    suspect: bool


@dataclass(frozen=True)
class PaperDetail:
    """`get_paper` result: the row, its counts, and its methods (D83)."""

    paper: Paper
    span_count: int
    claim_count: int
    method_count: int
    finding_count: int
    methods: list[MethodDetail]


@dataclass(frozen=True)
class PaperSummary:
    """A `list_papers` row: the paper, its counts, and the titles of its `problem` findings.
    `matches` (hits by kind) is set only when the listing was filtered by a query."""

    paper: Paper
    claim_count: int
    method_count: int
    finding_count: int
    problems: list[str]
    matches: dict[str, int] | None = None


@dataclass(frozen=True)
class HitDetail:
    """A `search_hub` result: `Hit` plus `suspect` (D98)."""

    kind: str
    ref_id: str
    paper_id: int
    span_id: int | None
    text: str
    locator: str | None
    locator_kind: str | None
    score: float
    suspect: bool
    claim_kind: str | None = None


@dataclass(frozen=True)
class SupportClaim:
    claim_id: int
    text: str
    kind: str
    span_id: int
    char_start: int | None
    char_end: int | None
    locator: str
    suspect: bool


@dataclass(frozen=True)
class DigestFinding:
    id: int
    title: str
    kind: str
    role: str
    text: str
    canonical_claim_id: int | None
    support: list[SupportClaim]


@dataclass(frozen=True)
class RunTotals:
    """What `finish_run` writes. Tokens split by tier and never pooled; the two USD columns never
    conflate. Computed in `src/mediation/trace.py`, because the poisoning rule lives with the costs."""

    steps: int
    cheap_prompt_tokens: int
    cheap_completion_tokens: int
    deep_prompt_tokens: int
    deep_completion_tokens: int
    usd_actual: float | None
    usd_notional: float | None
    usd_notional_unpriced: bool
    degradation_rung: str | None = None
