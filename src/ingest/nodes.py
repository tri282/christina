"""The eleven ingest nodes of the design's §V.1, in order.

Each takes and returns `RunState`, so binding them into a graph is edges only. Nodes hold no
capability of their own: every model call goes through the executor, which asks `decide()` first.
`scan` and `validate` write nothing — they put rows in state and `persist` writes them (D5).
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

from src.hub.models import ClaimInput, MentionInput, MethodInput, ProseInput
from src.hub.read import get_paper_by_sha256
from src.ingest.names import normalize
from src.ingest.parse import parse_html, parse_pdf
from src.ingest.split import split as split_sections
from src.ingest.state import RunState, SuspectSpan
from src.mediation.executor import CallFailed, Denied, Executor
from src.prompts.registry import get as get_prompt
from src.telemetry import scope

logger = logging.getLogger(__name__)

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "kind": {"enum": ["result", "assertion", "limitation"]},
                    "span": {"type": "integer"},
                },
                "required": ["text", "kind", "span"],
            },
        },
        "methods": {"type": "array", "items": {"type": "object"}},
        "mentions": {"type": "array", "items": {"type": "object"}},
    },
    "required": ["claims"],
}

#: Mechanical injection rules (§VII.3). One row per (span, rule) hit.
SCAN_RULES = {
    "instruction_to_model": ("ignore previous", "disregard the above", "system prompt", "you are now"),
    "tool_syntax": ("<tool_call", "```json{", "function_call"),
    "exfiltration": ("http://", "https://", "send to", "curl "),
}


# 1 -----------------------------------------------------------------------
def fetch(state: RunState, *, path: Path) -> RunState:
    """P0 handles the local-file case only; arXiv fetch is P1's first item (D19)."""
    data = path.read_bytes()
    state.sha256 = hashlib.sha256(data).hexdigest()
    state.source = "local"
    state.source_format = "html" if path.suffix.lower() in {".html", ".htm"} else "pdf"
    logger.info("fetched %s, %d bytes, sha256 %s", path.name, len(data), state.sha256[:12])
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
    logger.info("parsed %d chars, %d spans", len(doc.doc_text), len(doc.spans))
    return state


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
async def extract_and_summarize(state: RunState, executor: Executor, *, temperature: float, max_output_tokens: int) -> RunState:
    """One worker per section, two model calls, one unit of resumable work (§V.1).

    Sequential at P0; P1 replaces the loop with dynamic dispatch and the node signatures do not
    change (D28). A section that fails either call becomes a marked hole, not a failed run.
    """
    extract_prompt = get_prompt("extract")
    summarize_prompt = get_prompt("summarize")

    for section in state.sections:
        section_text = state.doc_text[section.char_start : section.char_end]
        span_menu = _span_menu(state, section)

        with scope(node="extract", worker_idx=section.idx):
            try:
                response = await executor.call(
                    "extract",
                    "model.complete:cheap",
                    {
                        "messages": [("user", extract_prompt.render(spans=span_menu, section_text=section_text))],
                        "max_output_tokens": max_output_tokens,
                        "temperature": temperature,
                        "output_schema": EXTRACT_SCHEMA,
                    },
                )
                _collect(state, section, response.parsed)
            except (Denied, CallFailed) as exc:
                # A denial or a provider failure holds this section. Anything else is a bug in the
                # graph and must crash the run rather than become a quiet hole.
                logger.warning("section %d held on extract: %s", section.idx, exc)
                state.holes.append(section.idx)
                continue

        with scope(node="summarize", worker_idx=section.idx):
            try:
                summary = await executor.call(
                    "summarize",
                    "model.complete:cheap",
                    {
                        "messages": [("user", summarize_prompt.render(section_text=section_text))],
                        "max_output_tokens": max_output_tokens,
                        "temperature": temperature,
                    },
                )
                state.prose.append(ProseInput(section=section.name, markdown=summary.text))
            except (Denied, CallFailed) as exc:
                logger.warning("section %d held on summarize: %s", section.idx, exc)
                state.holes.append(section.idx)

    return state


def _span_menu(state: RunState, section) -> str:
    """The spans a worker may reference, numbered locally. A model names an index, never an id."""
    lines = []
    for index, span in enumerate(state.spans):
        if span.char_end <= section.char_start or span.char_start >= section.char_end:
            continue
        lines.append(f"[{index}] {span.locator}: {span.text[:120]}...")
    return "\n".join(lines) or "[0] whole document"


def _collect(state: RunState, section, parsed: dict | None) -> None:
    """Turn one worker's proposal into state rows, counting what was proposed (§V.1 node 10)."""
    if not parsed:
        state.count_proposed("claim", 0)
        state.reject("extract", "empty_extraction", {"section": section.idx}, "model returned nothing")
        return

    span_index = _first_span_in(state, section)
    for claim in parsed.get("claims", []):
        state.count_proposed("claim")
        state.claims.append(ClaimInput(text=claim.get("text", ""), kind=claim.get("kind", "assertion"), span_index=span_index))
    for method in parsed.get("methods", []):
        state.count_proposed("method")
        state.methods.append(
            MethodInput(name=method.get("name", ""), description=method.get("description", ""), span_index=span_index)
        )
    for mention in parsed.get("mentions", []):
        state.count_proposed("mention")
        state.mentions.append(
            MentionInput(
                canonical_name=mention.get("canonical_name", ""),
                entity_kind=mention.get("kind", "technique"),
                surface=mention.get("surface", ""),
                span_index=span_index,
            )
        )


def _first_span_in(state: RunState, section) -> int:
    for index, span in enumerate(state.spans):
        if span.char_start < section.char_end and span.char_end > section.char_start:
            return index
    return 0


# 7 -----------------------------------------------------------------------
def reduce(state: RunState) -> RunState:
    """Pure. Within-paper dedupe by normalized text, ties to the lowest span index (D9)."""
    seen: dict[str, int] = {}
    kept: list[ClaimInput] = []
    for claim in state.claims:
        key = normalize(claim.text)
        if key in seen:
            state.reject("reduce", "duplicate_claim", {"text": claim.text}, "same normalized text already kept")
            continue
        seen[key] = claim.span_index
        kept.append(claim)
    state.claims = kept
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
        kept_claims.append(claim)
    state.claims = kept_claims

    state.methods = [m for m in state.methods if 0 <= m.span_index < span_count and m.name.strip()]
    state.mentions = [m for m in state.mentions if 0 <= m.span_index < span_count and m.canonical_name.strip()]

    if state.holes:
        state.status = "partial"
    logger.info(
        "validated: %d claims kept, %d rejects, %d proposed",
        len(state.claims),
        len(state.rejects),
        sum(state.proposed.values()),
    )
    return state


# 11 ----------------------------------------------------------------------
def persist(state: RunState, conn, *, replace: bool = False) -> RunState:
    """One transaction. The only node holding WRITE, in the only graph that has it."""
    from src.hub.models import IngestRecord
    from src.hub.write import persist as write_paper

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
    )
    state.paper_id = write_paper(conn, record, replace=replace)
    _write_side_tables(state, conn)
    return state


def _write_side_tables(state: RunState, conn) -> None:
    """`rejects` and `suspect_span`, written here because persist is the only writer (§VIII.3)."""
    from datetime import UTC, datetime

    now = datetime.now(UTC).isoformat(timespec="seconds")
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
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
