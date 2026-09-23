"""Turning a file into one `doc_text` plus spans that slice it exactly.

Three settled rules: dehyphenation by document evidence then wordlist (D32), HTML math keeps the
LaTeX and drops the rendered form (D33), and the document is truncated at the first references
heading (D34). All pure, all before any model call exists in the graph — deliberately not tool use.

Extractors are bound: pypdfium2 for PDF (D30), beautifulsoup4+lxml for HTML (D22).
"""

from __future__ import annotations

import gzip
import json
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from src.hub.models import SpanInput
from src.ingest.anchor import ANCHOR_RULES_VERSION

logger = logging.getLogger(__name__)

_DATA = Path(__file__).parent / "data"
WORDLIST_PATH = _DATA / "wordlist.txt.gz"
WORDLIST_META = json.loads((_DATA / "wordlist.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_wordlist() -> frozenset[str]:
    """The vendored wordlist behind D32 tiers 3-4.

    Vendored rather than read from /usr/share/dict: the same paper must dehyphenate identically on
    another machine, and a system dictionary is neither portable nor declared in requirements.txt.
    A hub-wide accumulated vocabulary was rejected for the same reason — it would make one paper
    resolve differently depending on when it was ingested.
    """
    with gzip.open(WORDLIST_PATH, "rt", encoding="utf-8") as fh:
        return frozenset(fh.read().split("\n"))

#: pypdfium2 emits U+FFFE at a line-break hyphen (P-1-F9); pymupdf emits "- ". Both are the same
#: ambiguity and both are repaired by D32.
HYPHEN_BREAK = re.compile(r"(\w+)(?:￾|-\s*\n\s*|-\s{1,2})(\w+)")

#: D34: first heading matching this ends the document. The number is optional (P-1-F31).
REFERENCES_HEADING = re.compile(r"^\s*(?:\d+\.?\s+)?(references|bibliography)\s*$", re.IGNORECASE | re.MULTILINE)

#: A LaTeXML heading that ends the body. The HTML path cannot use `REFERENCES_HEADING`: LaTeXML
#: emits the heading inline, never on a line of its own, so the text regex matched nothing and D34's
#: cut silently did not happen on HTML at all (P1-F27).
HTML_TERMINAL_HEADING = re.compile(r"^\s*(?:appendix|appendices|references|bibliography|acknowledge)",
                                   re.IGNORECASE)

#: Bumped when any rule in this module changes what `doc_text` contains: 1 = dehyphenation (D32) +
#: references truncation (D34); 2 = running headers and footers stripped (D40); 4 = front matter is a
#: section and NFKC folding (P0-D1, P0-D3); 5 = D34's cut and the abstract reach the HTML path too
#: (P1-F27, P1-F28). It travels in `extractor_version` because a changed rule changes every span
#: offset in the document.
PARSE_RULES_VERSION = "5"

#: A line is a running header/footer if it repeats at the top or bottom of at least this share of
#: pages. Measured on the corpus: a real sentence never recurs on half the pages, a venue line does.
_RUNNING_LINE_SHARE = 0.5

#: How many lines at each page edge are candidates. Journal layouts put the header on line 1 and the
#: footer on the last line; two gives room for a page number on its own line.
_EDGE_LINES = 2

#: D26: a numbered heading opens a section on the PDF path. Number and title share a line; a figure
#: tick label followed by an axis title (`7\nGeneration Budget`) is not a heading (P0-F51).
NUMBERED_HEADING = re.compile(r"^[ \t]*(\d{1,2})(?:\.\d+)*\.?[ \t]+([A-Z][^\n]{2,80})[ \t]*$", re.MULTILINE)


@dataclass(frozen=True)
class ParsedDocument:
    doc_text: str
    spans: list[SpanInput]
    extractor: str
    extractor_version: str
    title: str


def dehyphenate(text: str, wordlist: frozenset[str] | None = None) -> tuple[str, int]:
    """Repair line-break hyphens. Returns the repaired text and how many breaks were seen.

    First match wins (D32): joined form elsewhere in the document, hyphenated form elsewhere in the
    document, joined form in the wordlist, both halves in the wordlist, else concatenate. Document
    evidence resolves ~69% on its own and needs no wordlist, which is why it is asked first.
    """
    breaks = HYPHEN_BREAK.findall(text)
    if not breaks:
        return text, 0

    # Evidence is read from the text with the breaks still in it, so a repair never becomes its own
    # evidence for the next one.
    haystack = text.lower()

    def resolve(match: re.Match[str]) -> str:
        left, right = match.group(1), match.group(2)
        joined, dashed = f"{left}{right}", f"{left}-{right}"
        if joined.lower() in haystack:
            return joined
        if dashed.lower() in haystack:
            return dashed
        if wordlist is not None:
            if joined.lower() in wordlist:
                return joined
            if left.lower() in wordlist and right.lower() in wordlist:
                return dashed
        return joined

    return HYPHEN_BREAK.sub(resolve, text), len(breaks)


def truncate_at_references(text: str) -> tuple[str, int | None]:
    """Cut the document at the first references/bibliography heading (D34).

    Accepted cost: an appendix sitting after the references goes with it (attention's `Attention
    Visualizations`). Recorded as open in D34; revisit if a corpus paper puts method detail there.
    """
    match = REFERENCES_HEADING.search(text)
    if match is None:
        return text, None
    return text[: match.start()].rstrip(), match.start()


def strip_running_lines(pages: list[str]) -> tuple[list[str], list[str]]:
    """Remove repeating page headers and footers. Returns the cleaned pages and what was removed.

    pypdfium2 returns a page's running header as part of that page's text, so a sentence spanning a
    page break gets the venue line spliced into its middle — measured on palimpzest.pdf, where
    `This method's applicability...` became `...Amsterdam, The Netherlands method's applicability...`
    and a correctly quoted claim could not be found in `doc_text` (D40, P0-F36).

    A line counts as running when it appears at the top or bottom of at least half the pages, with
    digits masked so `12` and `13` are one footer rather than two.
    """
    if len(pages) < 3:
        return pages, []

    def norm(line: str) -> str:
        return " ".join(line.split()).strip().lower()

    def is_bare_number(line: str) -> bool:
        """A page number, alone or in brackets. Digit-masking anything longer would fold body text:
        `body of page 1` and `body of page 2` are not the same line."""
        return bool(re.fullmatch(r"[^\w]*\d+[^\w]*", line.strip()))

    def edge_indices(count: int) -> set[int]:
        # A set, not two slices: on a page with few lines the head and tail slices overlap, and a
        # line counted twice crosses the threshold on its own.
        return {i for i in range(min(_EDGE_LINES, count))} | {
            i for i in range(max(0, count - _EDGE_LINES), count)
        }

    exact: dict[str, int] = {}
    numeric_pages = 0
    for page in pages:
        lines = [ln for ln in page.splitlines() if ln.strip()]
        seen_here: set[str] = set()
        has_number = False
        for index in edge_indices(len(lines)):
            line = lines[index]
            if is_bare_number(line):
                has_number = True
                continue
            key = norm(line)
            if key and key not in seen_here:
                seen_here.add(key)
                exact[key] = exact.get(key, 0) + 1
        numeric_pages += has_number

    threshold = max(2, int(len(pages) * _RUNNING_LINE_SHARE))
    running = {k for k, n in exact.items() if n >= threshold}
    strip_numbers = numeric_pages >= threshold

    cleaned: list[str] = []
    removed: list[str] = []
    for page in pages:
        lines = page.splitlines()
        non_blank = [i for i, ln in enumerate(lines) if ln.strip()]
        edges = {non_blank[i] for i in edge_indices(len(non_blank))} if non_blank else set()
        keep: list[str] = []
        for index, line in enumerate(lines):
            at_edge = index in edges and bool(line.strip())
            if at_edge and (norm(line) in running or (strip_numbers and is_bare_number(line))):
                removed.append(line.strip())
                continue
            keep.append(line)
        cleaned.append("\n".join(keep))
    return cleaned, removed


def parse_pdf(path: Path, *, wordlist: frozenset[str] | None = None) -> ParsedDocument:
    """One page-anchored span per page, offsets into the assembled `doc_text`."""
    wordlist = load_wordlist() if wordlist is None else wordlist
    import pypdfium2

    pdf = pypdfium2.PdfDocument(str(path))
    try:
        pages = [pdf[i].get_textpage().get_text_range() for i in range(len(pdf))]
    finally:
        pdf.close()

    pages, removed = strip_running_lines(pages)
    if removed:
        logger.info("stripped %d running header/footer lines, e.g. %r", len(removed), removed[0][:60])

    spans: list[SpanInput] = []
    parts: list[str] = []
    cursor = 0
    for number, raw in enumerate(pages, start=1):
        repaired, _ = dehyphenate(raw, wordlist)
        parts.append(repaired)
        spans.append(
            SpanInput(
                locator_kind="page",
                locator=f"p. {number}",
                char_start=cursor,
                char_end=cursor + len(repaired),
                text=repaired,
            )
        )
        # A newline between pages: without it the last word of one page glues to the first of the
        # next, which corrupts both the text and every heading that lands on a page boundary.
        cursor += len(repaired) + 1

    doc_text = "\n".join(parts)
    doc_text, cut_at = truncate_at_references(doc_text)
    spans = _clamp(spans, len(doc_text), doc_text)
    if cut_at is not None:
        logger.info("truncated at the references heading, %d chars kept", len(doc_text))

    return ParsedDocument(
        doc_text=doc_text,
        spans=spans,
        extractor="pypdfium2",
        extractor_version=_version("pypdfium2"),
        title=path.stem,
    )


def parse_html(path: Path, *, wordlist: frozenset[str] | None = None) -> ParsedDocument:
    """One span per top-level section. Math keeps its LaTeX and drops the rendered form (D33)."""
    wordlist = load_wordlist() if wordlist is None else wordlist
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml")

    for math in soup.find_all("math"):
        latex = math.get("alttext")
        math.replace_with(f" {latex} " if latex else " ")

    title_tag = soup.find("title") or soup.find("h1")
    title = title_tag.get_text(strip=True) if title_tag else path.stem

    # LaTeXML nests subsections, so only top-level sections become spans (P-1-F11); a naive find_all
    # would make the fan-out 3x too wide and send the same span to two workers.
    sections = [s for s in soup.find_all("section") if not s.find_parent("section")]
    if not sections:
        sections = [soup.body or soup]

    # D34, on the structure rather than on the flattened text: everything from the first references,
    # appendix or acknowledgements heading onwards goes, as it does on the PDF path.
    sections = _html_body_sections(sections)

    # LaTeXML puts the abstract in a div, not a section, so the top-level filter above drops it. The
    # PDF path has carried front matter since pr4 (P0-D1) and the HTML path must too, or the two
    # formats are not comparable: the abstract is where the paper states its own claims.
    abstract = soup.find(class_="ltx_abstract")
    if abstract is not None:
        sections.insert(0, abstract)

    spans: list[SpanInput] = []
    parts: list[str] = []
    cursor = 0
    for index, section in enumerate(sections, start=1):
        heading = section.find(["h1", "h2", "h3"])
        if heading is not None:
            name = heading.get_text(strip=True)
        elif section is abstract:
            # Named to match the PDF path's row, so a per-section metric lines up across formats.
            name = "front matter"
        else:
            name = f"section {index}"
        raw = section.get_text(" ", strip=True)
        repaired, _ = dehyphenate(raw, wordlist)
        parts.append(repaired)
        spans.append(
            SpanInput(
                locator_kind="section",
                locator=f"§{name}",
                char_start=cursor,
                char_end=cursor + len(repaired),
                text=repaired,
            )
        )
        cursor += len(repaired)

    doc_text = "".join(parts)
    spans = _clamp(spans, len(doc_text), doc_text)

    return ParsedDocument(
        doc_text=doc_text,
        spans=spans,
        extractor="beautifulsoup4+lxml",
        extractor_version=_version("beautifulsoup4"),
        title=title,
    )


def _html_body_sections(sections: list) -> list:
    """Drop the first terminal-headed section and everything after it (D34, HTML path)."""
    for index, section in enumerate(sections):
        heading = section.find(["h1", "h2", "h3"])
        if heading is None:
            continue
        text = heading.get_text(" ", strip=True)
        # LaTeXML prefixes a section number tag; strip a leading marker before matching.
        if HTML_TERMINAL_HEADING.match(re.sub(r"^\W*\d*\.?\s*", "", text)):
            return sections[:index]
    return sections


def _clamp(spans: list[SpanInput], length: int, doc_text: str) -> list[SpanInput]:
    """Drop or shorten spans past the truncation point, keeping every span an exact slice."""
    kept: list[SpanInput] = []
    for span in spans:
        if span.char_start >= length:
            continue
        end = min(span.char_end, length)
        if end <= span.char_start:
            continue
        kept.append(
            SpanInput(
                locator_kind=span.locator_kind,
                locator=span.locator,
                char_start=span.char_start,
                char_end=end,
                text=doc_text[span.char_start : end],
            )
        )
    return kept


def _version(package: str) -> str:
    """Extractor id plus the wordlist id: both change `doc_text`, so both are answer-affecting."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        base = version(package)
    except PackageNotFoundError:
        base = "unknown"
    return (
        f"{package} {base}+wl{WORDLIST_META['wordlist_version']}+pr{PARSE_RULES_VERSION}"
        f"+{ANCHOR_RULES_VERSION}"
    )
