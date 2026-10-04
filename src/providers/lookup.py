"""Paper metadata lookup: OpenAlex search (arXiv search on its failure), arXiv id resolution, OpenAlex
enrichment. Two hosts fixed in code, HTTPS only, no redirect, capped reads, hardened parsing.

See D193, D204-D208 in plans/christina/02-decide/d191-p9a-research-surface.md.
"""

from __future__ import annotations

import asyncio
import dataclasses
import http.client
import json
import logging
import math
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from email.message import Message
from typing import Any, Literal, Protocol

from lxml import etree
from pydantic import BaseModel, ConfigDict, ValidationError

from src.providers.arxiv import _ID, base_id
from src.providers.contract import TransportError
from src.providers.limits import LimitError, RateLimiter
from src.providers.registry import _limiter_for

logger = logging.getLogger(__name__)

OPENALEX_HOST = "api.openalex.org"
ARXIV_HOST = "export.arxiv.org"
OPENALEX_SEARCH_PATH = "/works"
OPENALEX_DOI_PATH = "/works/doi:10.48550/arXiv.{id}"
ARXIV_PATH = "/api/query"

CAP_BYTES = 512 * 1024
#: Seconds between two requests to one host: arXiv 3.0 (P9-F13), OpenAlex 1.0 [estimate] (D208).
#: OpenAlex 3.0: searches ~1 s apart drew 429s with credits left (P9-F23, ruling 2026-10-03).
MIN_INTERVAL_S: dict[str, float] = {OPENALEX_HOST: 3.0, ARXIV_HOST: 3.0}
#: Per-host requests/minute, the interval's own ceiling; one request is one tpm unit (D194).
RPM: dict[str, int] = {OPENALEX_HOST: 20, ARXIV_HOST: 20}

#: arXiv search form F-A, chosen by the pre-registered form probe (P9-F13 addendum 2).
ARXIV_SEARCH_FORM = 'ti:"{query}"'
ARXIV_SORT = "relevance"
#: The approve loop's `s` (index Gap P4): OpenAlex only. Vendor parameter, not probed (P9-F13 has none).
OPENALEX_SORT = "cited_by_count:desc"

TITLE_CAP, AUTHOR_CAP, ABSTRACT_CAP, MAX_AUTHORS = 300, 80, 600, 5
INSTITUTION_CAP, MAX_INSTITUTIONS = 120, 5
QUERY = re.compile(r"[\x20-\x7e]{3,120}")
QUERY_MAX = 120

Engine = Literal["openalex", "arxiv"]
#: Ruling 1 on the D204 addendum: only these classes fail over (timeout, network error, 5xx, 429). A 200
#: with `X-RateLimit-Remaining: 0` succeeds and marks OpenAlex exhausted (operator ruling 2026-10-02).
FAILOVER_CLASSES = frozenset({"quota", "transport"})

_ATOM = "{http://www.w3.org/2005/Atom}"
_ARXIV_REF = re.compile(rf"(?:arxiv\.org/(?:abs|pdf)/|10\.48550/arxiv\.)({_ID})", re.IGNORECASE)
_NORM = re.compile(r"[^a-z0-9]")


class LookupFailed(TransportError):
    """A lookup that produced no usable answer. `error_class` leads the message and the row's `error`:
    `quota`, `transport`, `redirect_refused`, `over_cap`, `parse`, `http`, `rpd`."""

    def __init__(
        self, error_class: str, message: str, *, host: str, status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(f"{error_class}: {message}", status=status, retry_after=retry_after)
        self.error_class = error_class
        self.host = host
        self.attempts: list[Attempt] = []
        #: Enrichment only: the step that failed (`doi` or `title`).
        self.path: str | None = None


@dataclass(frozen=True)
class Attempt:
    """One HTTP request of a lookup: the row the executor writes for it (gap ruling P1)."""

    host: str
    latency_ms: float
    error: str | None = None
    failover: bool = False
    #: On a failover attempt: the class of the OpenAlex failure, or `quota` when OpenAlex was skipped
    #: as exhausted.
    failover_reason: str | None = None


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    arxiv_id: str
    title: str
    authors: list[str]
    published: str | None
    abstract: str


@dataclass(frozen=True)
class LookupResult:
    candidates: list[Candidate]
    engine: Engine
    failover: bool
    #: Records with no recoverable arXiv id, or of a shape the raw model refuses.
    dropped: int
    attempts: list[Attempt]


class Enrichment(BaseModel):
    """Third-party computed fields, shown source-tagged at approve (D196)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    arxiv_id: str
    path: Literal["doi", "title"]
    cited_by_count: int | None
    institutions: list[str]
    fwci: float | None
    is_retracted: bool | None


@dataclass(frozen=True)
class EnrichResult:
    """`enrichment is None` is `unmatched` (D207)."""

    enrichment: Enrichment | None
    path: Literal["doi", "title"]


class LookupClient(Protocol):
    async def lookup(
        self, query: str, *, engine: Engine | None = None, page: int = 1, sort: str | None = None,
    ) -> LookupResult: ...

    async def by_id(self, arxiv_id: str) -> Candidate | None: ...

    async def enrich(self, arxiv_id: str, title: str) -> EnrichResult: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


def _opener() -> urllib.request.OpenerDirector:
    """HTTPS, no-redirect and the error processors only. `build_opener()` would re-add HTTP, FTP,
    File, Data and Proxy handlers (index Gap 7), so the director is assembled by hand."""
    director = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.HTTPSHandler(), _NoRedirect(), urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
    ):
        director.add_handler(handler)
    return director


_OPENER = _opener()


def _urlopen(request: urllib.request.Request, timeout: float) -> Any:
    """The HTTP seam. Tests replace this; nothing in the suite reaches the network."""
    return _OPENER.open(request, timeout=timeout)


def _read(request: urllib.request.Request, timeout: float) -> tuple[Message, bytes]:
    with _urlopen(request, timeout) as response:
        return response.headers, response.read(CAP_BYTES + 1)


#: Next free request slot per host, process-wide (D194's monotonic gate).
_NEXT_SLOT: dict[str, float] = {}


async def _pace(host: str, clock: Callable[[], float], sleep: Callable[[float], Awaitable[None]]) -> None:
    now = clock()
    slot = max(now, _NEXT_SLOT.get(host, now))
    # Reserved before the wait, so two coroutines never take the same slot.
    _NEXT_SLOT[host] = slot + MIN_INTERVAL_S[host]
    if slot > now:
        await sleep(slot - now)


#: Per host, the clock time until which a `Remaining: 0` answer marks it exhausted, process-wide.
_EXHAUSTED_UNTIL: dict[str, float] = {}


def reset_pacing() -> None:
    """Tests only: forget every host's slot and exhaustion mark."""
    _NEXT_SLOT.clear()
    _EXHAUSTED_UNTIL.clear()


def check_query(query: str) -> None:
    if QUERY.fullmatch(query) is None:
        raise ValueError("a lookup query is 3..120 printable ASCII characters")


def clean(text: str, cap: int) -> str:
    """Control and format characters dropped, whitespace folded, cut to `cap`."""
    kept = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in text)
    return " ".join(kept.split())[:cap]


def norm_title(title: str) -> str:
    return _NORM.sub("", title.lower())


def _recover_id(refs: list[str | None]) -> str | None:
    for ref in refs:
        match = _ARXIV_REF.search(ref or "")
        if match is not None:
            try:
                return base_id(match.group(1))
            except ValueError:
                continue
    return None


# --- OpenAlex JSON -----------------------------------------------------------------------------------


class _Raw(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _OAName(_Raw):
    display_name: str | None = None


class _OAAuthorship(_Raw):
    author: _OAName | None = None
    institutions: list[_OAName] = []


class _OALocation(_Raw):
    landing_page_url: str | None = None
    pdf_url: str | None = None


class _OAIds(_Raw):
    doi: str | None = None


class _OAWork(_Raw):
    title: str | None = None
    doi: str | None = None
    ids: _OAIds | None = None
    primary_location: _OALocation | None = None
    locations: list[_OALocation] = []
    authorships: list[_OAAuthorship] = []
    publication_date: str | None = None
    abstract_inverted_index: dict[str, list[int]] | None = None
    cited_by_count: int | None = None
    fwci: float | None = None
    is_retracted: bool | None = None

    def arxiv_id(self) -> str | None:
        locations = ([self.primary_location] if self.primary_location else []) + self.locations
        refs = [self.doi, self.ids.doi if self.ids else None]
        refs += [url for loc in locations for url in (loc.landing_page_url, loc.pdf_url)]
        return _recover_id(refs)


def _json(body: bytes, host: str) -> Any:
    try:
        return json.loads(body)
    except (ValueError, RecursionError) as exc:  # nesting is bounded by the byte cap and the recursion limit
        raise LookupFailed("parse", f"not JSON: {type(exc).__name__}", host=host) from None


def _oa_works(body: bytes) -> tuple[list[_OAWork], int]:
    data = _json(body, OPENALEX_HOST)
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise LookupFailed("parse", "no results list", host=OPENALEX_HOST)
    works, dropped = [], 0
    for raw in results:
        try:
            works.append(_OAWork.model_validate(raw))
        except ValidationError:
            dropped += 1
    return works, dropped


def _abstract(index: dict[str, list[int]] | None) -> str:
    if not index:
        return ""
    return " ".join(word for _, word in sorted((pos, word) for word, positions in index.items() for pos in positions))


def _oa_candidates(body: bytes) -> tuple[list[Candidate], int]:
    works, dropped = _oa_works(body)
    candidates = []
    for work in works:
        arxiv_id = work.arxiv_id()
        if arxiv_id is None:
            dropped += 1
            continue
        authors = [a.author.display_name for a in work.authorships if a.author and a.author.display_name]
        candidates.append(Candidate(
            arxiv_id=arxiv_id, title=clean(work.title or "", TITLE_CAP),
            authors=[clean(a, AUTHOR_CAP) for a in authors[:MAX_AUTHORS]],
            published=clean(work.publication_date, 32) if work.publication_date else None,
            abstract=clean(_abstract(work.abstract_inverted_index), ABSTRACT_CAP),
        ))
    return candidates, dropped


def _enrichment(work: _OAWork, arxiv_id: str, path: Literal["doi", "title"]) -> Enrichment:
    institutions: list[str] = []
    for authorship in work.authorships:
        for inst in authorship.institutions:
            name = clean(inst.display_name or "", INSTITUTION_CAP)
            if name and name not in institutions:
                institutions.append(name)
    return Enrichment(
        arxiv_id=arxiv_id, path=path, cited_by_count=work.cited_by_count,
        institutions=institutions[:MAX_INSTITUTIONS], fwci=work.fwci, is_retracted=work.is_retracted,
    )


# --- arXiv Atom ----------------------------------------------------------------------------------------


def _atom_parser() -> etree.XMLParser:
    # Three of the four are lxml defaults; stated so a default change fails a test (D193 step 5).
    return etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)


def _atom_candidates(body: bytes) -> tuple[list[Candidate], int]:
    try:
        root = etree.fromstring(body, parser=_atom_parser())
    except etree.XMLSyntaxError as exc:
        raise LookupFailed("parse", f"malformed Atom: {exc}", host=ARXIV_HOST) from None
    if root.getroottree().docinfo.doctype:
        raise LookupFailed("parse", "a DTD in an Atom response is refused", host=ARXIV_HOST)
    if root.tag != f"{_ATOM}feed":
        raise LookupFailed("parse", f"root is {root.tag!r}, not an Atom feed", host=ARXIV_HOST)
    candidates, dropped = [], 0
    for entry in root.iterfind(f"{_ATOM}entry"):
        arxiv_id = _recover_id([entry.findtext(f"{_ATOM}id")])
        if arxiv_id is None:
            dropped += 1
            continue
        authors = [name for name in (a.findtext(f"{_ATOM}name") for a in entry.iterfind(f"{_ATOM}author")) if name]
        published = entry.findtext(f"{_ATOM}published")
        candidates.append(Candidate(
            arxiv_id=arxiv_id, title=clean(entry.findtext(f"{_ATOM}title") or "", TITLE_CAP),
            authors=[clean(a, AUTHOR_CAP) for a in authors[:MAX_AUTHORS]],
            published=clean(published, 32) if published else None,
            abstract=clean(entry.findtext(f"{_ATOM}summary") or "", ABSTRACT_CAP),
        ))
    return candidates, dropped


# --- the client ----------------------------------------------------------------------------------------


def _remaining(headers: Message) -> int | None:
    try:
        return int(headers["X-RateLimit-Remaining"])
    except (TypeError, ValueError):
        return None


def _reset_s(headers: Message) -> float | None:
    try:
        return float(headers["X-RateLimit-Reset"])
    except (TypeError, ValueError):
        return None


def _retry_after(headers: Message | None) -> float | None:
    try:
        return float(headers["Retry-After"]) if headers is not None else None
    except (TypeError, ValueError):
        return None


@dataclass
class HttpLookupClient:
    """`lookup` on the configured engine with automatic failover OpenAlex -> arXiv (ruling 1 on the
    D204 addendum; `failover=False` is the eval-only pin, gap ruling P2); `by_id` always arXiv
    (D205); `enrich` always OpenAlex (D207). Keyless (D208)."""

    engine: Engine
    #: `("lookup", host)` scope limiters from D174's process cache.
    limiters: dict[str, RateLimiter]
    results_per_query: int
    user_agent: str
    #: No default (D193 control 3).
    timeout_s: float
    failover: bool
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], Awaitable[None]] = field(default=asyncio.sleep)

    async def lookup(
        self, query: str, *, engine: Engine | None = None, page: int = 1, sort: str | None = None,
    ) -> LookupResult:
        """`engine` pins a page or sort request to the engine that answered the first page, with no
        failover (index Gap P4); `sort` is OpenAlex only."""
        check_query(query)
        if page < 1 or (sort is not None and (sort != OPENALEX_SORT or engine != "openalex")):
            raise ValueError("page >= 1; sort is OPENALEX_SORT on a pinned OpenAlex request")
        bare = re.fullmatch(rf"(?:(?i:arxiv):\s*)?({_ID})", query)
        if bare is not None:
            # A bare id, `arXiv:`-prefixed or not, is resolved, not searched (ruling 2 on the D204 addendum).
            started = self.clock()
            try:
                found = await self.by_id(bare.group(1))
            except LookupFailed as exc:
                exc.attempts = [Attempt(ARXIV_HOST, _ms(self.clock() - started), str(exc))]
                raise
            return LookupResult(
                [found] if found else [], "arxiv", False, 0, [Attempt(ARXIV_HOST, _ms(self.clock() - started))],
            )
        if engine is not None:
            if engine == "openalex" and self.clock() < _EXHAUSTED_UNTIL.get(OPENALEX_HOST, -math.inf):
                exhausted = LookupFailed("quota", f"{OPENALEX_HOST} exhausted; no request made", host=OPENALEX_HOST)
                exhausted.attempts = [Attempt(OPENALEX_HOST, 0.0, str(exhausted))]
                raise exhausted
            return await self._search(engine, query, failover=False, page=page, sort=sort)
        if self.engine == "openalex" and self.clock() < _EXHAUSTED_UNTIL.get(OPENALEX_HOST, -math.inf):
            # Exhausted by an earlier `Remaining: 0`: no OpenAlex request until its reset.
            if not self.failover:
                exhausted = LookupFailed("quota", f"{OPENALEX_HOST} exhausted; no request made", host=OPENALEX_HOST)
                exhausted.attempts = [Attempt(OPENALEX_HOST, 0.0, str(exhausted))]
                raise exhausted
            return await self._search("arxiv", query, failover=True, reason="quota")
        try:
            return await self._search(self.engine, query, failover=False)
        except LookupFailed as exc:
            if not (self.failover and self.engine == "openalex" and exc.error_class in FAILOVER_CLASSES):
                raise
            failed, reason = exc.attempts, exc.error_class
        try:
            result = await self._search("arxiv", query, failover=True, reason=reason)
        except LookupFailed as exc:
            exc.attempts = failed + exc.attempts
            raise
        return dataclasses.replace(result, attempts=failed + result.attempts)

    async def _search(
        self, engine: Engine, query: str, *, failover: bool, reason: str | None = None, page: int = 1,
        sort: str | None = None,
    ) -> LookupResult:
        if engine == "openalex":
            host, path = OPENALEX_HOST, OPENALEX_SEARCH_PATH
            params: dict[str, str | int] = {"search": query, "per-page": self.results_per_query}
            if page > 1:
                params["page"] = page
            if sort is not None:
                params["sort"] = sort
            parse = _oa_candidates
        else:
            host, path = ARXIV_HOST, ARXIV_PATH
            params = {
                "search_query": ARXIV_SEARCH_FORM.format(query=query.replace('"', " ")),
                "sortBy": ARXIV_SORT, "max_results": self.results_per_query,
            }
            if page > 1:
                params["start"] = (page - 1) * self.results_per_query
            parse = _atom_candidates
        started = self.clock()
        try:
            candidates, dropped = parse(await self._get(host, path, params))
        except LookupFailed as exc:
            exc.attempts = [Attempt(host, _ms(self.clock() - started), str(exc), failover, reason)]
            raise
        attempt = Attempt(host, _ms(self.clock() - started), None, failover, reason)
        return LookupResult(candidates, engine, failover, dropped, [attempt])

    async def by_id(self, arxiv_id: str) -> Candidate | None:
        base = base_id(arxiv_id)
        candidates, _ = _atom_candidates(await self._get(ARXIV_HOST, ARXIV_PATH, {"id_list": base}))
        # An unknown id is a 200 with an empty feed, not a 404 (P9-F13): `None` is `unindexed`.
        return next((c for c in candidates if c.arxiv_id == base), None)

    async def enrich(self, arxiv_id: str, title: str) -> EnrichResult:
        base = base_id(arxiv_id)
        try:
            body = await self._get(OPENALEX_HOST, OPENALEX_DOI_PATH.format(id=urllib.parse.quote(base)), {})
            work = _OAWork.model_validate(_json(body, OPENALEX_HOST))
            return EnrichResult(_enrichment(work, base, "doi"), "doi")
        except ValidationError:
            failed = LookupFailed("parse", "by-DOI record shape refused", host=OPENALEX_HOST)
            failed.path = "doi"
            raise failed from None
        except LookupFailed as exc:
            if exc.status != 404:
                exc.path = "doi"
                raise
        full = clean(title, len(title))
        query = "".join(ch for ch in full if " " <= ch <= "~")[:QUERY_MAX].strip()
        if QUERY.fullmatch(query) is None:
            return EnrichResult(None, "title")
        try:
            works, _ = _oa_works(
                await self._get(OPENALEX_HOST, OPENALEX_SEARCH_PATH, {"search": query, "per-page": self.results_per_query})
            )
        except LookupFailed as exc:
            exc.path = "title"
            raise
        want = norm_title(full)
        for work in works:
            if norm_title(work.title or "") == want and work.arxiv_id() == base:
                return EnrichResult(_enrichment(work, base, "title"), "title")
        return EnrichResult(None, "title")

    async def _get(self, host: str, path: str, params: dict[str, str | int]) -> bytes:
        """One request: limiter, pacing gate, capped read, every failure mapped to a class."""
        url = urllib.parse.urlunsplit(("https", host, path, urllib.parse.urlencode(params), ""))
        try:
            await self.limiters[host].acquire(1)
        except LimitError as exc:
            raise LookupFailed("rpd", str(exc), host=host) from None
        await _pace(host, self.clock, self.sleep)
        request = urllib.request.Request(url, headers={"User-Agent": self.user_agent}, method="GET")
        try:
            headers, body = await asyncio.to_thread(_read, request, self.timeout_s)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise LookupFailed("redirect_refused", f"HTTP {exc.code} from {host}", host=host, status=exc.code) from None
            if exc.code == 429:
                raise LookupFailed(
                    "quota", f"HTTP 429 from {host}", host=host, status=429, retry_after=_retry_after(exc.headers),
                ) from None
            error_class = "transport" if exc.code >= 500 else "http"
            raise LookupFailed(error_class, f"HTTP {exc.code} from {host}", host=host, status=exc.code) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
            raise LookupFailed("transport", f"{host} unreachable: {type(exc).__name__}", host=host) from None
        remaining = _remaining(headers)
        logger.info(
            "lookup %s%s: %d bytes, content-type %s, ratelimit-remaining %s",
            host, path, len(body), headers.get("Content-Type"), remaining,
        )
        if len(body) > CAP_BYTES:
            raise LookupFailed("over_cap", f"{host} answered over {CAP_BYTES} bytes", host=host)
        if remaining == 0:
            # Still a success; later lookups skip the host until its reset (operator ruling 2026-10-02).
            reset = _reset_s(headers)
            _EXHAUSTED_UNTIL[host] = self.clock() + reset if reset is not None else math.inf
            logger.warning("lookup %s: X-RateLimit-Remaining 0, exhausted for %s s", host, reset)
        return body


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 3)


def build_lookup_client(
    *, engine: Engine, rpd_openalex: int, rpd_arxiv: int, results_per_query: int, user_agent: str,
    timeout_s: float, failover: bool,
) -> HttpLookupClient:
    """Two `("lookup", host)` limiter scopes from D174's cache, one rpd each (D208)."""
    limiters = {
        host: _limiter_for(("lookup", host), rpm=RPM[host], tpm=RPM[host], rpd=rpd, bills_reservation=False)
        for host, rpd in ((OPENALEX_HOST, rpd_openalex), (ARXIV_HOST, rpd_arxiv))
    }
    return HttpLookupClient(
        engine=engine, limiters=limiters, results_per_query=results_per_query, user_agent=user_agent,
        timeout_s=timeout_s, failover=failover,
    )
