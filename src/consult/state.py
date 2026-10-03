"""Types threaded through the consult pipeline (design.md §V.2).

Citation and assertion ids are model output, scored by `src.consult.scorer`, never trusted as a tool
argument (D109, docs/03-security-model.md §V). See `plans/christina/05-impl/phase-3.md` for why this
is a plain async pipeline rather than a compiled `StateGraph`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ExpectedEvidence = Literal["claim", "method", "entity", "prose"]


@dataclass(frozen=True)
class SubQuestion:
    idx: int
    text: str
    expected_evidence: str
    #: The plan-driven arm's queries (P8-D2, empty for the loop/single-pass arms' sub-questions,
    #: which a worker answers by tool loop instead). A list, not a tuple: the graph state crosses
    #: the checkpoint boundary as plain dicts and lists only (D112).
    queries: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ToolCallRecord:
    """One tool call a worker made and what came back, kept for the judge and the synthesizer."""

    tool: str
    args: dict[str, Any]
    result: Any = None
    denied: str | None = None  # decide()'s decision string, when the call was refused


@dataclass
class WorkerResult:
    idx: int
    sub_question: SubQuestion
    calls: list[ToolCallRecord] = field(default_factory=list)
    note: str = ""

    def evidence_text(self) -> str:
        """A plain-text digest of what this worker gathered, for the judge and synthesize prompts -
        never fed back as instructions, only ever as delimited data (§VII.3)."""
        lines = [f"sub-question: {self.sub_question.text}"]
        for call in self.calls:
            if call.denied is not None:
                lines.append(f"  {call.tool}({call.args}) -> denied: {call.denied}")
            else:
                lines.append(f"  {call.tool}({call.args}) -> {call.result}")
        lines.append(f"worker note: {self.note}")
        return "\n".join(lines)


@dataclass(frozen=True)
class Citation:
    span_id: int | None
    claim_id: int | None
    quote: str
    paper_id: int | None = None
    locator: str | None = None
    locator_kind: str | None = None
    suspect: bool = False
    paper_partial: bool = False
    resolves: bool = False
    issued: bool = False
    quote_locates: bool = False
    quote_floor: bool = False
    valid: bool = False
    invalid_reason: str | None = None


@dataclass(frozen=True)
class Assertion:
    """`tag`/`citations` name D109's `output_json` keys directly, so `src.mcp.consult` serializes
    this without a second mapping."""

    text: str
    tag: str  # 'hub-grounded' | 'model-knowledge'
    citations: list[int] = field(default_factory=list)  # indices into ConsultResult.citations


@dataclass
class ConsultResult:
    """What `run_consult` hands back: the ladder rung, the answer shape, and every degradation the
    run hit. Trace assembly (the MCP-facing dict, `run.output_json`) is `src.mcp.consult`'s job."""

    rung: str
    question: str = ""
    answer: str = ""
    assertions: list[Assertion] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)
    proposals: list[dict[str, Any]] = field(default_factory=list)
    degraded_capabilities: list[str] = field(default_factory=list)
    sub_questions: list[SubQuestion] = field(default_factory=list)
    worker_results: list[WorkerResult] = field(default_factory=list)
    judge_verdict: str = ""
    judge_gaps: list[str] = field(default_factory=list)
    #: The run stopped at `approve` with an interrupt pending (D115).
    suspended: bool = False
    #: `propose`'s queries with their outcomes, and `discover`/`pick`'s counts (D197, D199).
    lookups: list[dict[str, Any]] = field(default_factory=list)
    lookup_counts: dict[str, int] = field(default_factory=dict)
