"""The state the ingest graph threads through its nodes.

One mutable object rather than eleven signatures: LangGraph nodes take and return state, and the
node list is fixed by the design's §V.1. Ids in here originate from the run, never from a model
(docs/03-security-model.md §V) — a node proposes a span *index*, and `persist` maps it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Any

from src.hub.models import (
    ClaimInput,
    DocTextInput,
    FindingInput,
    MentionInput,
    MethodInput,
    PaperInput,
    ProseInput,
    ScreenRecord,
    SpanInput,
)


@dataclass
class Section:
    idx: int
    name: str
    char_start: int
    char_end: int

    @property
    def chars(self) -> int:
        return self.char_end - self.char_start


@dataclass
class SectionResult:
    """One fan-out worker's output, and nothing else (D9, P-1-F32).

    A worker carries model output home rather than writing rows itself, so `reduce` can apply the
    sections in index order and the merged record cannot depend on which worker finished first.
    `held_on` names the call that held the section: an extract hold has no payload, a summarize hold
    still has the extract's.
    """

    idx: int
    parsed: dict[str, Any] | None = None
    summary: str | None = None
    held_on: str | None = None


def merge_section_results(
    left: list[SectionResult], right: list[SectionResult]
) -> list[SectionResult]:
    """Keep one result per section index, a successful retry superseding a held one.

    Not `operator.add`: LangGraph turns a dataclass return into a write of **every** field, so each
    linear node downstream of the fan-out re-writes this channel and a plain append would duplicate
    the whole list on every hop. Merging by index is also what makes a resumed run idempotent, and
    the supersede rule is what lets a resume retry a held section (§VIII.4) on a channel that can
    only be written, never shrunk.
    """
    merged = {result.idx: result for result in left}
    for result in right:
        current = merged.get(result.idx)
        if current is None or (current.held_on is not None and result.held_on is None):
            merged[result.idx] = result
    return [merged[idx] for idx in sorted(merged)]


@dataclass
class Reject:
    """A proposed row that did not survive validation. The extraction-quality metric's numerator."""

    node: str
    kind: str
    payload: dict[str, Any]
    reason: str


@dataclass
class SuspectSpan:
    span_index: int
    rule: str
    matched_text: str
    severity: str


@dataclass
class RunState:
    """Everything one ingest knows. `proposed` counts rows the model offered, not rows that survived
    — the reject rate's denominator (§V.1 node 10)."""

    run_id: str
    target: str
    source: str
    source_format: str
    #: The checkpointer thread this run works on. On a resume it is the **original** run's id, not
    #: this run's (D2, §VIII.4); empty means "use run_id".
    thread_id: str = ""
    sha256: str = ""
    #: D149: on a resume, the checkpointed run's `sha256`; `fetch` refuses a mismatch. `None` fresh.
    expected_sha256: str | None = None
    #: Where the bytes are on disk: the operator's file, or the arXiv download's cache entry.
    local_path: str = ""
    #: D180 (ii): an arXiv target read from its cache entry with no `fetch` call; `source` stays 'arxiv'.
    from_cache: bool = False
    title: str = ""
    year: int | None = None

    doc_text: str = ""
    extractor: str = ""
    extractor_version: str = ""
    spans: list[SpanInput] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    split_strategy: str = ""
    #: The fan-out's merge slot. Annotated, because parallel branches may only write a channel that
    #: carries a reducer; every other field here is written by exactly one node.
    section_results: Annotated[list[SectionResult], merge_section_results] = field(default_factory=list)

    claims: list[ClaimInput] = field(default_factory=list)
    methods: list[MethodInput] = field(default_factory=list)
    mentions: list[MentionInput] = field(default_factory=list)
    prose: list[ProseInput] = field(default_factory=list)

    proposed: dict[str, int] = field(default_factory=dict)
    rejects: list[Reject] = field(default_factory=list)
    suspect_spans: list[SuspectSpan] = field(default_factory=list)
    #: D185 (v): the `screen` node's result, checkpointed; `persist` refuses a paper without one.
    screen: ScreenRecord | None = None

    holes: list[int] = field(default_factory=list)
    #: The ceiling a budget trip stopped this run on, `None` if nothing tripped. A partial run says
    #: which ceiling made it partial (D12); the sections it lost are `holes`.
    tripped_ceiling: str | None = None
    already_committed: bool = False
    paper_id: int | None = None
    status: str = "complete"
    error: str | None = None
    #: D126: the exact count of `entity` rows this run's `persist` created, captured inside its own
    #: transaction. `None` until `persist` runs (or on the `run_kind == "eval"` no-write path).
    new_entities: int | None = None

    #: Where the graph starts: `fetch` (the whole pipeline) or `consolidate` (D47 option B, a
    #: persisted paper re-entered for consolidation only). `fetch`..`validate` are skipped on entry.
    entry: str = "fetch"
    #: `ingest` persists findings (through `persist` on a fresh paper, `replace_findings` on a
    #: consolidate entry); `eval` skips every write and carries findings/rejects home in
    #: `run.output_json` (D47 item 4, D56).
    run_kind: str = "ingest"
    eval_arm: str | None = None
    #: D86: an extraction-only ingest. `consolidate` records a skip step and does nothing, so the
    #: spine is measured without by-product findings.
    skip_consolidate: bool = False
    #: This run's claim texts, local index = list position — the numbering `consolidate` shows a
    #: model and the numbering `FindingInput.claim_indices` addresses (docs/03-security-model.md §V).
    #: Populated by `split`/`reduce` on a `fetch` entry, or loaded from the hub on a `consolidate`
    #: entry (`src/hub/read.get_claims`, `ORDER BY id`, matching `write.py`'s own `claim_ids` order).
    claim_texts: list[str] = field(default_factory=list)
    findings: list[FindingInput] = field(default_factory=list)
    #: A finding a D52 check rejected before it ever became a `FindingInput`. Shares `Reject` and
    #: `persist`'s existing rejects-table writer; `node` is always `"consolidate"`.
    #: Markers present in a finding's text but absent from every support member (D52: reported, never
    #: a reject). Keyed by the finding's position in `findings`, for the run's report only.
    polarity_drift: dict[int, frozenset[str]] = field(default_factory=dict)

    #: D217: the `embed` node's outcome. Rows written, the failure's cause, or the skip reason.
    embed_filled: int | None = None
    embed_error: str | None = None
    embed_skipped: str | None = None

    def count_proposed(self, kind: str, n: int = 1) -> None:
        self.proposed[kind] = self.proposed.get(kind, 0) + n

    def reject(self, node: str, kind: str, payload: dict[str, Any], reason: str) -> None:
        self.rejects.append(Reject(node=node, kind=kind, payload=payload, reason=reason))

    def paper_input(self) -> PaperInput:
        return PaperInput(
            source=self.source,
            source_id=self.target,
            source_format=self.source_format,
            title=self.title or self.target,
            year=self.year,
            sha256=self.sha256,
            status="partial" if self.holes else "complete",
        )

    def doc_text_input(self) -> DocTextInput:
        return DocTextInput(
            text=self.doc_text, extractor=self.extractor, extractor_version=self.extractor_version
        )
