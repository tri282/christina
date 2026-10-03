"""arXiv acquisition: stdlib urllib, one GET per format tried, no client library (D19).

Format order is §V.0's and the winner becomes `paper.source_format`. See docs/01-architecture.md §III.
"""

from __future__ import annotations

import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from src.providers.contract import TransportError

logger = logging.getLogger(__name__)

#: Modern `2401.12345` and legacy `<archive>[.<SUBJ>]/<YYMMNNN>`, either with an optional version
#: suffix (P-1-F35). The id matched here is the only part of an operator target that reaches a URL.
_ID = r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Za-z][A-Za-z-]*)?/\d{7})(?:v\d+)?"
_TARGET = re.compile(rf"^(?:arxiv:|https?://arxiv\.org/abs/)?({_ID})$")
_VERSION = re.compile(r"v\d+$")

#: §V.0's order, first available wins, mechanical.
FORMAT_ORDER: tuple[tuple[str, str, str], ...] = (
    ("html", "https://arxiv.org/html/{id}", ".html"),
    ("latex", "https://arxiv.org/e-print/{id}", ".tar.gz"),
    ("pdf", "https://arxiv.org/pdf/{id}", ".pdf"),
)

#: What `parse` can actually read. LaTeX keeps its D22 position above and is skipped until a reader
#: exists: `arxiv.org/e-print/` answers for nearly every id (P-1-F35), so trying it would win every
#: time and mask the PDF fallback with a tarball. Not an argument — the egress tool takes one vetted
#: argument, the operator target, and nothing else may steer which URLs are tried.
PARSEABLE = frozenset({"html", "pdf"})

#: The default opener follows a 3xx to any host; the landing host is checked before the body is
#: read (D193 (b)).
ALLOWED_FINAL_HOSTS = frozenset({"arxiv.org"})


@dataclass(frozen=True)
class Fetched:
    paper_id: str
    source_format: str
    url: str
    suffix: str
    data: bytes


def is_arxiv_target(target: str) -> bool:
    return _TARGET.match(target) is not None


def parse_target(target: str) -> str:
    """The id, or a refusal. A target that is not an arXiv id never becomes a URL."""
    match = _TARGET.match(target)
    if match is None:
        raise ValueError(f"not an arXiv target: {target!r}")
    return match.group(1)


def base_id(arxiv_id: str) -> str:
    """The id without its `vN` suffix (D195 (iii), P9a-G7); anything `_ID` does not match is refused."""
    if re.fullmatch(_ID, arxiv_id) is None:
        raise ValueError(f"not an arXiv id: {arxiv_id!r}")
    return _VERSION.sub("", arxiv_id)


def _urlopen(request: urllib.request.Request, timeout: float) -> Any:
    """The HTTP seam. Tests replace this; nothing in the suite reaches the network."""
    return urllib.request.urlopen(request, timeout=timeout)


@dataclass(frozen=True)
class ArxivFetcher:
    """One GET per format tried, one User-Agent, `retry_after` carried out on a 429 (D19)."""

    user_agent: str
    timeout_s: float

    def fetch(self, target: str) -> Fetched:
        paper_id = parse_target(target)
        for source_format, template, suffix in FORMAT_ORDER:
            if source_format not in PARSEABLE:
                continue
            url = template.format(id=paper_id)
            got = self._get(url)
            if got is None:
                logger.info("arxiv %s: no %s rendering (404)", paper_id, source_format)
                continue
            data, final_url = got
            logger.info("arxiv %s: %s from %s, %d bytes", paper_id, source_format, final_url, len(data))
            return Fetched(
                paper_id=paper_id,
                source_format=source_format,
                url=final_url,
                suffix=suffix,
                data=data,
            )
        raise TransportError(
            f"arxiv {paper_id}: no format available among {sorted(PARSEABLE)}", status=404
        )

    def _get(self, url: str) -> tuple[bytes, str] | None:
        """200 wins, 404 falls through to the next format, anything else is a `TransportError`.

        The status code alone decides: arXiv's missing-HTML body is an ~8 kB `text/html` error page,
        so Content-Type discriminates nothing and the body is never parsed (P-1-F34). The default
        opener follows `e-print`'s 302 to `arxiv.org/src/<id>` on its own (P-1-F35).
        """
        request = urllib.request.Request(
            url, headers={"User-Agent": self.user_agent}, method="GET"
        )
        try:
            with _urlopen(request, self.timeout_s) as response:
                final_url = response.geturl()
                host = urllib.parse.urlsplit(final_url).hostname
                if host not in ALLOWED_FINAL_HOSTS:
                    raise TransportError(f"arxiv {url} redirected to host {host!r}; refused")
                return bytes(response.read()), final_url
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            retry_after = exc.headers.get("retry-after") if exc.headers else None
            raise TransportError(
                f"arxiv returned HTTP {exc.code} for {url}",
                status=exc.code,
                retry_after=float(retry_after) if retry_after else None,
            ) from exc
        except urllib.error.URLError as exc:
            raise TransportError(f"arxiv unreachable: {exc.reason}") from exc
