"""The citation-validity scorer (docs/08-consult.md §III, D109). Mechanical, Tier 1 - no judge involved.

Four terms per citation: `resolves` (the span id names a real row), `issued` (that id was actually
returned to *this* consult run - checked by re-reading it through the run's own `ToolProxy`, so an
unissued id is a `deny:identity` row rather than a second, parallel check), `quote_locates`
(`src.ingest.anchor.locate` finds the quote inside the resolved span's text), and `quote_floor`
(>= 8 words, or - when `claim_id` is given - the quote matches that claim's own text under
`locate()`; D109 operator ruling). `valid` is `resolves and issued and quote_locates`; `quote_floor`
is reported beside it and never gates.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.ingest.anchor import locate, normalize_with_map
from src.mediation.executor import CallFailed, Denied, Executor

#: D109 operator ruling: the floor on a quote's own length, in words.
QUOTE_FLOOR_WORDS = 8

#: Stamped into `run.output_json` (D109), set before any consult run.
CITATION_SCORER_VERSION = "cs1"


@dataclass(frozen=True)
class CitationScore:
    resolves: bool
    issued: bool
    quote_locates: bool
    quote_floor: bool
    valid: bool
    invalid_reason: str | None
    #: The span this citation resolved to, so a caller does not re-fetch it (D95's argument model's
    #: dict shape, `id`/`paper_id`/`locator`/`locator_kind`/`text`/`suspect`). None when unresolved.
    span: dict[str, Any] | None = None


def _locates(needle: str, haystack: str) -> bool:
    normalized, offsets = normalize_with_map(haystack)
    return locate(needle, haystack, offsets, normalized) is not None


async def score_citation(executor: Executor, citation: dict[str, Any]) -> CitationScore:
    """Re-reads the cited span (and, if given, claim) through `executor`'s own proxy: an id the run
    never issued to itself is `deny:identity` at decide() step 3, which is exactly what `issued`
    measures - not a second, parallel identity check that could drift from the real one."""
    span_id = citation.get("span_id")
    quote = citation.get("quote") or ""

    if span_id is None:
        return CitationScore(False, False, False, False, False, "no_span_id")

    proxy = executor.proxy("score")
    try:
        span = await proxy.call("get_span", id=span_id)
    except Denied as exc:
        issued = exc.decision.reason != "identity"
        return CitationScore(False, issued, False, False, False, exc.decision.decision)
    except CallFailed:
        return CitationScore(False, True, False, False, False, "not_found")

    quote_locates = _locates(quote, span["text"])
    floor = len(quote.split()) >= QUOTE_FLOOR_WORDS

    claim_id = citation.get("claim_id")
    if not floor and claim_id is not None:
        try:
            claim = await proxy.call("get_claim", id=claim_id)
        except (Denied, CallFailed):
            claim = None
        if claim is not None:
            floor = _locates(quote, claim["text"])

    valid = quote_locates  # resolves and issued both held to reach here
    reason = None if valid else "quote_does_not_locate"
    return CitationScore(True, True, quote_locates, floor, valid, reason, span=span)


async def score_citations(executor: Executor, citations: list[dict[str, Any]]) -> list[CitationScore]:
    return [await score_citation(executor, c) for c in citations]
