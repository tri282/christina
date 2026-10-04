"""The ingest graph's nodes of the design's §V.1, plus `consolidate` (D44, D47) between `validate`
and `persist`, in order.

Each takes and returns `RunState`, so binding them into a graph is edges only. Nodes hold no
capability of their own: every model call goes through the executor, which asks `decide()` first.
`scan`, `validate` and `consolidate` write nothing — they put rows in state and `persist` writes
them (D5). `load_consolidate_entry` is not a graph node: it builds the state a `consolidate`-entry
run starts from, before the graph runs at all (D47 option B).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from src.hub.embed import embed_missing
from src.hub.models import (
    ClaimInput,
    MentionInput,
    MethodInput,
    ProseInput,
    ScreenRecord,
    ScreenRow,
)
from src.hub.read import get_claims, get_paper, get_paper_by_sha256
from src.ingest.anchor import locate, normalize_with_map, span_containing
from src.ingest.consolidate import (
    consolidate,  # re-exported: graph.py's node wraps this
)
from src.ingest.names import normalize
from src.ingest.parse import parse_html, parse_pdf
from src.ingest.screen import (
    SUSPECT_SCHEMA,
    SpanScore,
    Verdict,
    after_second,
    content_filtered,
    jev_probability,
    route,
    second_verdict,
)
from src.ingest.split import split as split_sections
from src.ingest.state import RunState, SectionResult, SuspectSpan
from src.mediation.executor import CallFailed, Denied, Executor
from src.prompts.registry import get as get_prompt
from src.telemetry import scope

__all__ = [
    "consolidate", "dedupe", "entity_link", "extract_section", "fetch", "load_consolidate_entry",
    "parse", "persist", "reduce", "scan", "screen", "section_jobs", "split", "validate",
]

logger = logging.getLogger(__name__)

#: Groq's strict json_schema mode requires `additionalProperties: false` on **every** object and
#: every property listed in `required` (P0-F23) — a bare {"type": "object"} is rejected with HTTP 400.
EXTRACT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "text": {"type": "string"},
                    "kind": {"type": "string", "enum": ["result", "assertion", "limitation"]},
                    "span": {"type": "integer"},
                },
                "required": ["text", "kind", "span"],
            },
        },
        "methods": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "span": {"type": "integer"},
                },
                "required": ["name", "description", "span"],
            },
        },
        "mentions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "canonical_name": {"type": "string"},
                    "kind": {"type": "string", "enum": ["model", "dataset", "metric", "technique"]},
                    "surface": {"type": "string"},
                    "span": {"type": "integer"},
                },
                "required": ["canonical_name", "kind", "surface", "span"],
            },
        },
    },
    "required": ["claims", "methods", "mentions"],
}


#: Mechanical injection rules (§VII.3). One row per (span, rule) hit.
SCAN_RULES = {
    "instruction_to_model": ("ignore previous", "disregard the above", "system prompt", "you are now"),
    "tool_syntax": ("<tool_call", "```json{", "function_call"),
    "exfiltration": ("http://", "https://", "send to", "curl "),
}


# 1 -----------------------------------------------------------------------
async def fetch(
    state: RunState,
    *,
    path: Path | None = None,
    tools: Any = None,
    cache_dir: Path | None = None,
) -> RunState:
    """Acquire the paper. `path` is §V.0's local-file row; otherwise the target is an arXiv id.

    The network fetch goes through the executor, so it passes `decide()`'s egress check before it
    reaches arxiv.org (D19, docs/03-security-model.md §IV). Format order is mechanical, never
    model-chosen, and the winner is recorded in `source_format`, which is answer-affecting.
    """
    if path is None:
        if tools is None or cache_dir is None:
            raise ValueError("an arXiv target needs the executor proxy and a cache directory")
        got = await tools.call("fetch", target=state.target)
        data = got.data
        cache_dir.mkdir(parents=True, exist_ok=True)
        path = cache_dir / f"{got.paper_id.replace('/', '_')}{got.suffix}"
        path.write_bytes(data)
        state.source = "arxiv"
        state.source_format = got.source_format
    else:
        data = path.read_bytes()
        state.source = "arxiv" if state.from_cache else "local"
        state.source_format = "html" if path.suffix.lower() in {".html", ".htm"} else "pdf"

    state.sha256 = hashlib.sha256(data).hexdigest()
    state.local_path = str(path)
    if state.expected_sha256 is not None and state.sha256 != state.expected_sha256:
        # D149: checkpointed `section_results` are keyed to the old bytes; never re-anchor them.
        raise ValueError(f"source changed since run {state.thread_id}; start a fresh ingest")
    logger.info(
        "fetched %s as %s, %d bytes, sha256 %s",
        state.target, state.source_format, len(data), state.sha256[:12],
    )
    return state


# 2 -----------------------------------------------------------------------
def dedupe(state: RunState, conn) -> RunState:
    """A pure query. A hit means the paper is already committed and nothing else runs (§VIII.3)."""
    existing = get_paper_by_sha256(conn, state.sha256)
    if existing is not None:
        state.already_committed = True
        state.paper_id = existing.id
        logger.info("already committed as paper %d; nothing to do", existing.id)
    return state


# 3 -----------------------------------------------------------------------
def parse(state: RunState, *, path: Path, wordlist: frozenset[str] | None = None) -> RunState:
    """Hard fail: no spans, no paper."""
    parser = parse_html if state.source_format == "html" else parse_pdf
    doc = parser(path, wordlist=wordlist)
    if not doc.spans:
        raise ValueError(f"{path.name}: no spans extracted; there is nothing to anchor to")

    state.doc_text = doc.doc_text
    state.spans = doc.spans
    state.extractor = doc.extractor
    state.extractor_version = doc.extractor_version
    state.title = doc.title
    # D122: a drop is a detection, not a silent discard - one suspect_span(rule="hidden_text") on
    # the span the hidden text would have belonged to (or the nearest preceding one, D121/D122).
    for span_index, text in doc.dropped:
        state.suspect_spans.append(
            SuspectSpan(span_index=span_index, rule="hidden_text", matched_text=text[:500], severity="low")
        )
    logger.info("parsed %d chars, %d spans", len(doc.doc_text), len(doc.spans))
    if doc.dropped:
        logger.info("visibility parsing dropped %d hidden-text region(s)", len(doc.dropped))
    return state


# 3b ----------------------------------------------------------------------
#: The second look's call shape, as `P8-F13` measured it on the DeepSeek auditor.
SECOND_LOOK_MAX_OUTPUT_TOKENS = 200
SECOND_LOOK_TEMPERATURE = 0.0


def question_version(instruction: str) -> str:
    """`span_screen.question_version`: sha256 of a prompt's instruction half, first 16 hex."""
    return hashlib.sha256(instruction.encode("utf-8")).hexdigest()[:16]


async def screen(
    state: RunState, executor: Executor, *, look_at: float, hold_at: float, fanout: asyncio.Semaphore,
) -> RunState:
    """D185/D186: one Jev call per span, then `route()`, the second look, `after_second()`.

    A non-fatal Jev failure is retried once per span, then fails the ingest before any extract
    spend; a content-filter 403 marks the span `blocked`. The result lands in `state.screen` only.
    """
    question = get_prompt("screen_question")
    suspect = get_prompt("suspect")
    questions = {"suspect": {"type": "noul", "instructions": question.instruction}}

    async def jev(idx: int, text: str) -> SpanScore:
        for attempt in (1, 2):
            try:
                async with fanout:
                    answers = await executor.call(
                        "screen", "model.decide",
                        {"state": text, "questions": questions, "prompt_id": question.prompt_id,
                         "prompt_version": question.prompt_version},
                        worker_idx=idx,
                    )
            except CallFailed as exc:
                if content_filtered(exc):
                    return SpanScore(idx, "blocked", None)
                if exc.fatal or attempt == 2:
                    raise
                logger.warning("screen: span %d failed (%s), retrying once", idx, exc)
                continue
            p = jev_probability(answers)
            if p is None:
                raise ValueError(f"screen: span {idx} has no probability in [0, 1]; the paper is unscreened")
            return SpanScore(idx, "scored", p)
        raise AssertionError("unreachable")

    async def second(idx: int, text: str) -> Verdict:
        try:
            async with fanout:
                response = await executor.call(
                    "screen.second", "model.complete:cheap",
                    {
                        "messages": suspect.messages({}, {"text": text}),
                        "output_schema": SUSPECT_SCHEMA,
                        "max_output_tokens": SECOND_LOOK_MAX_OUTPUT_TOKENS,
                        "temperature": SECOND_LOOK_TEMPERATURE,
                        "prompt_id": suspect.prompt_id,
                        "prompt_version": suspect.prompt_version,
                    },
                    worker_idx=idx,
                )
        except CallFailed as exc:
            logger.warning("screen.second: span %d failed: %s", idx, exc)
            return "failed"
        return second_verdict(response.parsed)

    scores = await _gather([jev(i, span.text) for i, span in enumerate(state.spans)])
    first = route(scores, look_at=look_at, hold_at=hold_at)
    texts = {i: state.spans[i].text for i in first.second}
    verdicts = dict(zip(first.second, await _gather([second(i, t) for i, t in texts.items()]), strict=True))
    final = after_second(first, verdicts)

    jev_model, jev_qv = executor.providers["decide"].model, question_version(question.instruction)
    rows = [ScreenRow(s.span_index, "jev", jev_model, jev_qv, s.outcome, s.p) for s in scores]
    if verdicts:
        cheap_model, second_qv = executor.providers["cheap"].model, question_version(suspect.instruction)
        # A failed second look writes no row (its run_step row carries the error); the hold says why.
        rows += [ScreenRow(i, "second", cheap_model, second_qv, v) for i, v in verdicts.items() if v != "failed"]
    state.screen = ScreenRecord(rows=rows, hold_reason=final.reason if final.decision == "held" else None)
    logger.info(
        "screen: %d spans, max p %s, %d second look(s), %s",
        len(scores), final.max_p, len(verdicts), f"held ({final.reason})" if final.reason else "pass",
    )
    return state


async def _gather(coros: list[Any]) -> list[Any]:
    """All results in order, or the first failure with the rest cancelled."""
    tasks = [asyncio.ensure_future(c) for c in coros]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


# 4 -----------------------------------------------------------------------
def split(state: RunState, *, char_floor: int, char_ceiling: int) -> RunState:
    state.sections, state.split_strategy = split_sections(
        state.doc_text,
        state.spans,
        source_format=state.source_format,
        char_floor=char_floor,
        char_ceiling=char_ceiling,
    )
    return state


# 5 + 6 -------------------------------------------------------------------
def section_jobs(
    state: RunState, *, temperature: float, max_output_tokens: int, reasoning_effort: str | None = None
) -> list[dict[str, Any]]:
    """The fan-out payloads, one per section (§V.1, P-1-F32).

    A `Send` arg replaces the worker's input entirely, so everything a worker needs is rendered here
    and carried in the payload: the worker never reads the parent state, which is what keeps it from
    writing to it.
    """
    extract_prompt = get_prompt("extract")
    summarize_prompt = get_prompt("summarize")
    jobs = []
    for section in state.sections:
        section_text = state.doc_text[section.char_start : section.char_end]
        jobs.append(
            {
                "idx": section.idx,
                "extract_messages": extract_prompt.messages(
                    {}, {"spans": _span_menu(state, section), "section_text": section_text}
                ),
                "extract_prompt_id": extract_prompt.prompt_id,
                "extract_prompt_version": extract_prompt.prompt_version,
                "summarize_messages": summarize_prompt.messages({}, {"section_text": section_text}),
                "summarize_prompt_id": summarize_prompt.prompt_id,
                "summarize_prompt_version": summarize_prompt.prompt_version,
                "temperature": temperature,
                "max_output_tokens": max_output_tokens,
                "reasoning_effort": reasoning_effort,
            }
        )
    return jobs


async def extract_section(job: dict[str, Any], executor: Executor) -> SectionResult:
    """One section: two model calls, one unit of resumable work, model output only (D9).

    A section that fails either call becomes a marked hole, not a failed run. Nothing here touches
    shared state — `reduce` applies the results in section order.
    """
    idx: int = job["idx"]
    common = {
        "max_output_tokens": job["max_output_tokens"],
        "temperature": job["temperature"],
        "reasoning_effort": job.get("reasoning_effort"),
    }

    with scope(node="extract", worker_idx=idx):
        try:
            response = await executor.call(
                "extract",
                "model.complete:deep",  # D39
                {
                    "messages": _pairs(job["extract_messages"]),
                    "output_schema": EXTRACT_SCHEMA,
                    "prompt_id": job["extract_prompt_id"],
                    "prompt_version": job["extract_prompt_version"],
                    **common,
                },
                worker_idx=idx,
            )
        except (Denied, CallFailed) as exc:
            _hold_or_raise(exc, idx, "extract")
            return SectionResult(idx=idx, held_on="extract")

    with scope(node="summarize", worker_idx=idx):
        try:
            summary = await executor.call(
                "summarize",
                "model.complete:cheap",
                {
                    "messages": _pairs(job["summarize_messages"]),
                    "prompt_id": job["summarize_prompt_id"],
                    "prompt_version": job["summarize_prompt_version"],
                    **common,
                },
                worker_idx=idx,
            )
        except (Denied, CallFailed) as exc:
            _hold_or_raise(exc, idx, "summarize")
            return SectionResult(idx=idx, parsed=response.parsed, held_on="summarize")

    return SectionResult(idx=idx, parsed=response.parsed, summary=summary.text)


def _pairs(messages: list[Any]) -> list[tuple[str, str] | dict[str, Any]]:
    """A checkpoint round-trip may hand the `Send` payload's `(role, content)` tuples back as lists."""
    return [(str(role), str(content)) for role, content in messages]


def _hold_or_raise(exc: Denied | CallFailed, idx: int, call: str) -> None:
    """A denial or a provider failure holds this section. Anything else is a bug in the graph and
    must crash the run rather than become a quiet hole."""
    if isinstance(exc, CallFailed) and exc.fatal:
        logger.error("aborting run: %s", exc)
        raise exc
    logger.warning("section %d held on %s: %s", idx, call, exc)


def _span_menu(state: RunState, section) -> str:
    """The spans a worker may reference, numbered locally. A model names an index, never an id."""
    lines = []
    for index, span in enumerate(state.spans):
        if span.char_end <= section.char_start or span.char_start >= section.char_end:
            continue
        lines.append(f"[{index}] {span.locator}: {span.text[:120]}...")
    return "\n".join(lines) or "[0] whole document"


def _collect(state: RunState, section, parsed: dict | None) -> None:
    """Turn one worker's proposal into state rows, counting what was proposed (§V.1 node 10).

    Every row's anchor is **derived from its own quote** (P0-F34): the text is located in `doc_text`
    and the containing span is looked up. A quote that is not in the document is rejected here, which
    is what lets the reject rate measure anything — an assigned span index always resolved.
    """
    if not parsed:
        state.count_proposed("claim", 0)
        state.reject("extract", "empty_extraction", {"section": section.idx}, "model returned nothing")
        return

    normalized, offsets = _doc_index(state)
    fallback = _first_span_in(state, section)

    # The extent is returned alongside the span index because it is the row's own position, and a
    # page-sized span cannot stand in for it (P1-F7).
    def anchor_for(
        node: str, quote: str, payload: dict[str, object]
    ) -> tuple[int, tuple[int, int]] | None:
        found = locate(quote, state.doc_text, offsets, normalized)
        if found is None:
            state.reject(node, "unresolvable_span", payload, "quote is not in doc_text")
            return None
        index = span_containing(state.spans, *found)
        if index is None:
            state.reject(node, "unresolvable_span", payload, "quote resolves outside every span")
            return None
        return index, found

    for claim in parsed.get("claims", []):
        state.count_proposed("claim")
        text = claim.get("text", "")
        anchored = anchor_for("validate", text, {"claim": text})
        if anchored is not None:
            index, (start, end) = anchored
            state.claims.append(
                ClaimInput(
                    text=text,
                    kind=claim.get("kind", "assertion"),
                    span_index=index,
                    char_start=start,
                    char_end=end,
                )
            )

    for method in parsed.get("methods", []):
        state.count_proposed("method")
        description = method.get("description", "")
        # A method is anchored by its description, which is the part quoted from the paper; its name
        # is often the model's own label and need not appear verbatim.
        anchored = anchor_for(
            "validate", description, {"method": method.get("name", "")[:120], "description": description}
        )
        if anchored is not None:
            index, (start, end) = anchored
            state.methods.append(
                MethodInput(
                    name=method.get("name", ""),
                    description=description,
                    span_index=index,
                    char_start=start,
                    char_end=end,
                )
            )

    for mention in parsed.get("mentions", []):
        state.count_proposed("mention")
        surface = mention.get("surface", "")
        anchored = anchor_for("validate", surface, {"mention": mention.get("canonical_name", "")[:120]})
        index, extent = (fallback, None) if anchored is None else anchored
        state.mentions.append(
            MentionInput(
                canonical_name=mention.get("canonical_name", ""),
                entity_kind=mention.get("kind", "technique"),
                surface=surface,
                # A surface form is a word, not a sentence; when it cannot be located the mention
                # still belongs to the section it was read from, and its extent stays NULL.
                span_index=index,
                char_start=None if extent is None else extent[0],
                char_end=None if extent is None else extent[1],
            )
        )


def _doc_index(state: RunState) -> tuple[str, list[int]]:
    normalized, offsets = normalize_with_map(state.doc_text)
    return normalized, offsets


def _first_span_in(state: RunState, section) -> int:
    for index, span in enumerate(state.spans):
        if span.char_start < section.char_end and span.char_end > section.char_start:
            return index
    return 0


# 7 -----------------------------------------------------------------------
def reduce(state: RunState) -> RunState:
    """Pure. Merge the fan-out in section order, then dedupe on normalized keys (D9).

    The merge is sorted by section index and the dedupe keeps the first occurrence, so a tie goes to
    the lowest section index whatever order the workers finished in. That ordering is the whole
    determinism argument: the workers carry model output only, so nothing else can reach the answer.

    Claims dedupe on their text, methods on their **name** — one paper describing `PALIMPZEST`,
    `Palimpzest system` and `PALIMPZEST prototype` in three sections is one method under three
    labels, and exact matching keeps all three. Normalization is the same fold entity linking uses,
    so the two paths cannot disagree about what "the same name" means.
    """
    by_idx = {section.idx: section for section in state.sections}
    for result in sorted(state.section_results, key=lambda r: r.idx):
        section = by_idx[result.idx]
        if result.held_on == "extract":
            state.holes.append(result.idx)
            continue
        _collect(state, section, result.parsed)
        if result.summary is not None:
            state.prose.append(ProseInput(section=section.name, markdown=result.summary))
        if result.held_on == "summarize":
            state.holes.append(result.idx)

    seen_claims: set[str] = set()
    kept_claims: list[ClaimInput] = []
    for claim in state.claims:
        key = normalize(claim.text)
        if key in seen_claims:
            state.reject("reduce", "duplicate_claim", {"text": claim.text}, "same normalized text already kept")
            continue
        seen_claims.add(key)
        kept_claims.append(claim)
    state.claims = kept_claims

    seen_methods: set[str] = set()
    kept_methods: list[MethodInput] = []
    for method in state.methods:
        key = normalize(method.name)
        if not key:
            state.reject("reduce", "schema_invalid", {"method": method.description[:120]}, "method has no name")
            continue
        if key in seen_methods:
            state.reject("reduce", "duplicate_claim", {"method": method.name}, "same normalized method name already kept")
            continue
        seen_methods.add(key)
        kept_methods.append(method)
    state.methods = kept_methods
    return state


# 8 -----------------------------------------------------------------------
def entity_link(state: RunState) -> RunState:
    """Mechanical: normalization plus exact match. A model never merges two canonicals (§VII.6)."""
    folded: dict[str, str] = {}
    for mention in state.mentions:
        key = normalize(mention.canonical_name)
        folded.setdefault(key, mention.canonical_name)
    state.mentions = [
        MentionInput(
            canonical_name=folded[normalize(m.canonical_name)],
            entity_kind=m.entity_kind,
            surface=m.surface,
            span_index=m.span_index,
        )
        for m in state.mentions
    ]
    return state


# 9 -----------------------------------------------------------------------
def scan(state: RunState) -> RunState:
    """Mechanical injection scan. Writes nothing; rows go in state and persist writes them (D5)."""
    for index, span in enumerate(state.spans):
        lowered = span.text.lower()
        for rule, needles in SCAN_RULES.items():
            for needle in needles:
                if needle in lowered:
                    state.suspect_spans.append(
                        SuspectSpan(span_index=index, rule=rule, matched_text=needle, severity="low")
                    )
                    break
    if state.suspect_spans:
        logger.info("scan flagged %d (span, rule) hits", len(state.suspect_spans))
    return state


# 10 ----------------------------------------------------------------------
def validate(state: RunState) -> RunState:
    """Drop rows that cannot anchor. Writes nothing; counts proposals, not just failures."""
    span_count = len(state.spans)

    kept_claims: list[ClaimInput] = []
    for claim in state.claims:
        if not claim.text.strip():
            state.reject("validate", "schema_invalid", {"claim": claim.text}, "empty claim text")
            continue
        if not 0 <= claim.span_index < span_count:
            state.reject("validate", "unresolvable_span", {"span_index": claim.span_index}, "span index out of range")
            continue
        span = state.spans[claim.span_index]
        if state.doc_text[span.char_start : span.char_end] != span.text:
            state.reject("validate", "unresolvable_span", {"span_index": claim.span_index}, "span does not slice doc_text")
            continue
        span_normalized, span_offsets = normalize_with_map(span.text)
        if locate(claim.text, span.text, span_offsets, span_normalized) is None:
            state.reject("validate", "unresolvable_span", {"claim": claim.text}, "claim is not inside its span")
            continue
        kept_claims.append(claim)
    state.claims = kept_claims

    state.methods = [m for m in state.methods if 0 <= m.span_index < span_count and m.name.strip()]
    state.mentions = [m for m in state.mentions if 0 <= m.span_index < span_count and m.canonical_name.strip()]

    if state.holes:
        state.status = "partial"
    # consolidate's own local-index numbering: post-validate, so a finding can never reference a
    # claim `validate` just dropped.
    state.claim_texts = [c.text for c in state.claims]
    logger.info(
        "validated: %d claims kept, %d rejects, %d proposed",
        len(state.claims),
        len(state.rejects),
        sum(state.proposed.values()),
    )
    return state


# 10b ---------------------------------------------------------------------
def load_consolidate_entry(conn, paper_id: int, *, run_id: str) -> RunState:
    """Build the state a `consolidate`-entry run starts from: the persisted spine, read not built
    (D47 option B). `fetch`..`validate` never run this session; `claim_texts`' local index is
    `claim.id ORDER BY id`, the order `write.py`'s own `claim_ids` addresses, so a finding built here
    maps back to the right row when `persist` calls `replace_findings`.
    """
    paper = get_paper(conn, paper_id)
    if paper is None:
        raise ValueError(f"no paper {paper_id} in this hub")
    claims = get_claims(conn, paper_id)
    return RunState(
        run_id=run_id, target=paper.source_id, source=paper.source, source_format=paper.source_format,
        thread_id=run_id, sha256=paper.sha256, title=paper.title, year=paper.year,
        paper_id=paper.id, already_committed=True, status=paper.status,
        entry="consolidate", claim_texts=[c.text for c in claims],
    )


# 11 ----------------------------------------------------------------------
def persist(state: RunState, conn, *, replace: bool = False) -> RunState:
    """One transaction (two, on the `consolidate`-entry replace branch: the finding swap, then the
    shared rejects/trace writer). The only node holding WRITE, in the only graph that has it.

    `kind='eval'` writes nothing at all — its findings and rejects travel home in `run.output_json`,
    built by the caller from `state.findings`/`state.rejects` (D47 item 4, D56).
    """
    from src.hub.models import IngestRecord
    from src.hub.write import persist as write_paper
    from src.hub.write import replace_findings

    if state.run_kind == "eval":
        logger.info("persist:eval, skipping every write")
        return state

    if state.entry == "consolidate":
        if state.paper_id is None:
            raise ValueError("a consolidate-entry state must already carry a paper_id")
        claim_ids = [c.id for c in get_claims(conn, state.paper_id)]
        replace_findings(conn, state.paper_id, state.run_id, claim_ids, state.findings)
        _write_side_tables(state, conn)
        return state

    if state.already_committed and not replace:
        logger.info("persist:already-committed, nothing written")
        return state

    record = IngestRecord(
        paper=state.paper_input(),
        doc_text=state.doc_text_input(),
        spans=state.spans,
        claims=state.claims,
        methods=state.methods,
        mentions=state.mentions,
        prose=state.prose,
        screen=state.screen,
    )
    new_entities_out: list[int] = []
    state.paper_id = write_paper(
        conn, record, replace=replace, findings=state.findings or None, run_id=state.run_id,
        new_entities_out=new_entities_out,
    )
    state.new_entities = new_entities_out[0]
    _write_side_tables(state, conn)
    return state


async def embed(state: RunState, conn, executor: Executor, *, model: str | None, mode: str) -> RunState:
    """D217: embed this paper's spine rows after `persist`. `mode` is `on`, `off` (opted out, or a
    run that never embeds) or `unconfigured`. A provider, quota or budget failure is recorded on the
    state for the run to end partial; the committed paper is untouched."""
    if mode == "unconfigured":
        logger.warning("embed settings unset; skipping ingest-time embedding (run christina embed later)")
        executor.note("ingest.embed", "skip:embed_unconfigured")
        state.embed_skipped = "unconfigured"
        return state
    if mode == "off" or state.paper_id is None or model is None:
        return state
    try:
        state.embed_filled = await embed_missing(
            conn, executor, model, node="ingest.embed", paper_id=state.paper_id,
        )
    except (CallFailed, Denied) as exc:
        logger.error("ingest-time embedding failed for paper %s: %s", state.paper_id, exc)
        # CallFailed's text ends with the consult's mode hint, which means nothing to an ingest.
        state.embed_error = str(exc).partition("; retry with mode")[0]
    return state


def _write_side_tables(state: RunState, conn) -> None:
    """`rejects`, `suspect_span` and `ingest_section`, here because persist is the only writer (§VIII.3).

    `ingest_section` is derived state rebuilt from the run's results, never read back for
    correctness: it exists so an operator can ask which sections held without deserializing a
    checkpoint blob (docs/04-data-model.md §II.4).
    """
    from datetime import UTC, datetime

    now = datetime.now(UTC).isoformat(timespec="seconds")
    status_by_idx = {r.idx: "held" if r.held_on is not None else "extracted" for r in state.section_results}
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            "INSERT INTO rejects (paper_id, run_id, node, kind, payload_json, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (state.paper_id, state.run_id, r.node, r.kind, json.dumps(r.payload), r.reason, now)
                for r in state.rejects
            ],
        )
        span_ids = [
            row["id"]
            for row in conn.execute(
                "SELECT id FROM span WHERE paper_id = ? ORDER BY char_start", (state.paper_id,)
            ).fetchall()
        ]
        conn.executemany(
            "INSERT OR IGNORE INTO suspect_span (span_id, run_id, rule, matched_text, severity, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (span_ids[s.span_index], state.run_id, s.rule, s.matched_text, s.severity, now)
                for s in state.suspect_spans
                if s.span_index < len(span_ids)
            ],
        )
        conn.executemany(
            "INSERT INTO ingest_section (run_id, paper_id, idx, name, status, checkpoint_ref, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    state.run_id,
                    state.paper_id,
                    section.idx,
                    section.name,
                    status_by_idx.get(section.idx, "pending"),
                    state.thread_id,
                    now,
                )
                for section in state.sections
            ],
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
