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
#: (P1-F27, P1-F28); 6 = visibility-aware parsing drops text a reader cannot see, both paths (D121-
#: D123). HTML: the inline rule set below. PDF: render mode, char box vs. cropbox, and the font floor,
#: via a per-char rebuild through pypdfium2's raw bindings - licensed only after that rebuild was
#: proven byte-identical to `get_text_range()` on the hub's own PDFs once it combined UTF-16 surrogate
#: pairs into one codepoint and mapped pdfium's internal soft-hyphen sentinel (0x02) to the U+FFFE
#: `get_text_range()` emits for it (both measured, not guessed; P4h findings). Folded into 6 rather
#: than a new version because 6 was still uncommitted when step 3 landed. It travels in
#: `extractor_version` because a changed rule changes every span offset in the document.
PARSE_RULES_VERSION = "6"

#: D121: the inline-only visibility rule set. Never `aria-hidden` (accessibility metadata on visible
#: icons, not a visibility rule, F8); never white-only (LaTeXML writes colour via `--ltx-fg-color`,
#: never `color:`, and a bare white check false-drops real figure labels, F9). Stylesheet-level
#: hiding (a `<style>` block, a class) is out of scope, stated as the ceiling in docs/03.
_STYLE_PROP = re.compile(r"([a-zA-Z_-]+)\s*:\s*([^;]+)")
_ZERO_LENGTH = re.compile(r"^0(\.0+)?(px|pt|em|rem|%)?$")


def _style_props(tag) -> dict[str, str]:
    style = tag.get("style") if hasattr(tag, "get") else None
    return {k.strip().lower(): v.strip() for k, v in _STYLE_PROP.findall(style or "")}


def _is_zero_length(value: str) -> bool:
    return bool(_ZERO_LENGTH.match(value.strip()))


def _normalize_color(value: str) -> str:
    v = value.strip().lower()
    if v.startswith("#") and len(v) == 4:  # #abc -> #aabbcc
        v = "#" + "".join(c * 2 for c in v[1:])
    return v


def _is_hidden_element(tag) -> bool:
    """One element's inline visibility, never its ancestors' cascade (D121's stated ceiling)."""
    if hasattr(tag, "has_attr") and tag.has_attr("hidden"):
        return True
    props = _style_props(tag)
    if props.get("display") == "none":
        return True
    if props.get("visibility") == "hidden":
        return True
    if "font-size" in props and _is_zero_length(props["font-size"]):
        return True
    if "opacity" in props and _is_zero_length(props["opacity"]):
        return True
    background = props.get("background-color") or props.get("background")
    if "color" in props and background and _normalize_color(props["color"]) == _normalize_color(background):
        return True
    return (
        "--ltx-fg-color" in props and "--ltx-bg-color" in props
        and _normalize_color(props["--ltx-fg-color"]) == _normalize_color(props["--ltx-bg-color"])
    )


def _drop_hidden_text(root) -> str:
    """Decompose every inline-hidden element under (and including) `root`, in document order, and
    return the joined text that was removed (D121/D122). A child of an already-decomposed element
    is skipped (`parent is None`), so one drop is not double-counted."""
    dropped: list[str] = []
    candidates = ([root] if _is_hidden_element(root) else []) + root.find_all(True)
    for tag in candidates:
        if tag.parent is None and tag is not root:
            continue
        if _is_hidden_element(tag):
            text = tag.get_text(" ", strip=True)
            if text:
                dropped.append(text)
            tag.decompose()
    return " ".join(dropped)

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
    #: D121/D122: text dropped as inline-hidden, one entry per span it would have belonged to (by
    #: index into `spans`), or per fully-hidden section/page with no span of its own (attached to the
    #: nearest preceding span, else the first). Recorded as a detection, never silently discarded.
    dropped: tuple[tuple[int, str], ...] = ()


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


#: D123: pdfium's own render-mode enum value for invisible text (`FPDF_TEXTRENDERMODE_INVISIBLE`).
_PDF_RENDER_MODE_INVISIBLE = 3
#: D123 (s2): subscripts in the corpus run ~5-7 pt; 1 pt is the P4-F1 fixture's positive case.
_PDF_FONT_FLOOR_PT = 2.0
#: D123 (b2): the cropbox is what a viewer shows, not the mediabox; 1 pt tolerance for rounding.
_PDF_BOX_TOLERANCE_PT = 1.0
#: D123 (o2): a scanned/OCR page is ~100% invisible text over an image; dropping it would delete the
#: whole page, so a page past this share is kept whole and flagged rather than filtered.
_PDF_OCR_INVISIBLE_SHARE = 0.5


def _rebuild_page_chars(textpage, page) -> list[tuple[str, bool]]:
    """One `(char, visible)` pair per Unicode codepoint on the page, combining a UTF-16 surrogate
    pair into one codepoint (`FPDFText_GetUnicode` is per UTF-16 code unit) and mapping pdfium's
    internal soft-hyphen sentinel (0x02) to the U+FFFE `get_text_range()` emits for it - both
    verified empirically against `get_text_range()` on the hub's own PDFs (D123's byte check), not
    guessed. `visible` folds render mode, char box vs. cropbox (1 pt tolerance) and the font floor;
    a surrogate half inherits its pair's combined visibility.
    """
    import ctypes

    import pypdfium2_raw as pdfium_raw

    n = textpage.count_chars()
    codes = [pdfium_raw.FPDFText_GetUnicode(textpage, i) for i in range(n)]
    cropbox = page.get_cropbox()
    left_c, bottom_c, right_c, top_c = (
        min(cropbox[0], cropbox[2]), min(cropbox[1], cropbox[3]),
        max(cropbox[0], cropbox[2]), max(cropbox[1], cropbox[3]),
    )

    def visible(index: int) -> bool:
        # pdfium synthesizes some chars itself (a line break between text runs, mostly) with no
        # real glyph behind them; `FPDFText_GetFontSize` reports a filler 1pt for these, which is
        # not the font-floor rule's target and would otherwise flag huge swaths of ordinary pages
        # as invisible (measured: 54-71% of several attention.pdf pages, `[measured]`).
        if pdfium_raw.FPDFText_IsGenerated(textpage, index):
            return True
        obj = pdfium_raw.FPDFText_GetTextObject(textpage, index)
        if obj and pdfium_raw.FPDFTextObj_GetTextRenderMode(obj) == _PDF_RENDER_MODE_INVISIBLE:
            return False
        if pdfium_raw.FPDFText_GetFontSize(textpage, index) < _PDF_FONT_FLOOR_PT:
            return False
        left, right, bottom, top = (ctypes.c_double() for _ in range(4))
        ok = pdfium_raw.FPDFText_GetCharBox(
            textpage, index, ctypes.byref(left), ctypes.byref(right), ctypes.byref(bottom), ctypes.byref(top)
        )
        return not (
            ok and (
                left.value < left_c - _PDF_BOX_TOLERANCE_PT or right.value > right_c + _PDF_BOX_TOLERANCE_PT
                or bottom.value < bottom_c - _PDF_BOX_TOLERANCE_PT or top.value > top_c + _PDF_BOX_TOLERANCE_PT
            )
        )

    out: list[tuple[str, bool]] = []
    i = 0
    while i < n:
        code = codes[i]
        if 0xD800 <= code <= 0xDBFF and i + 1 < n and 0xDC00 <= codes[i + 1] <= 0xDFFF:
            combined = ((code - 0xD800) << 10) + (codes[i + 1] - 0xDC00) + 0x10000
            out.append((chr(combined), visible(i) and visible(i + 1)))
            i += 2
            continue
        char = "￾" if code == 0x02 else (chr(code) if code else "")
        out.append((char, visible(i)))
        i += 1
    return out


def _visible_page_text(textpage, page) -> tuple[str, str]:
    """One page's text and what visibility dropped from it (D121-D123). An OCR-suspect page (more
    than half its characters invisible) is kept whole - dropping it would delete a scanned page -
    and flagged with one marker instead of its actual dropped text."""
    chars = _rebuild_page_chars(textpage, page)
    if not chars:
        return "", ""
    invisible_share = sum(not vis for _c, vis in chars) / len(chars)
    if invisible_share > _PDF_OCR_INVISIBLE_SHARE:
        return "".join(c for c, _vis in chars), f"ocr_layer? {invisible_share:.2f}"
    visible_text = "".join(c for c, vis in chars if vis)
    dropped_text = "".join(c for c, vis in chars if not vis)
    return visible_text, dropped_text


def parse_pdf(path: Path, *, wordlist: frozenset[str] | None = None) -> ParsedDocument:
    """One page-anchored span per page, offsets into the assembled `doc_text`."""
    wordlist = load_wordlist() if wordlist is None else wordlist
    import pypdfium2

    pdf = pypdfium2.PdfDocument(str(path))
    try:
        pages = []
        page_dropped: list[str] = []
        for i in range(len(pdf)):
            page = pdf[i]
            textpage = page.get_textpage()
            text, page_drop = _visible_page_text(textpage, page)
            pages.append(text)
            page_dropped.append(page_drop)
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
    dropped = _attach_dropped(page_dropped, spans, len(doc_text))
    spans = _clamp(spans, len(doc_text), doc_text)
    if cut_at is not None:
        logger.info("truncated at the references heading, %d chars kept", len(doc_text))

    return ParsedDocument(
        doc_text=doc_text,
        spans=spans,
        extractor="pypdfium2",
        extractor_version=_version("pypdfium2"),
        title=path.stem,
        dropped=dropped,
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
    section_dropped: list[str] = []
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
        # D121/D122: drop inline-hidden text before the section becomes a span, but after D34's cut
        # and D33's math replacement, so a hidden heading cannot un-cut the document and a hidden
        # ancestor takes its already-replaced math string with it.
        section_dropped.append(_drop_hidden_text(section))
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
    dropped = _attach_dropped(section_dropped, spans, len(doc_text))
    spans = _clamp(spans, len(doc_text), doc_text)

    return ParsedDocument(
        doc_text=doc_text,
        spans=spans,
        extractor="beautifulsoup4+lxml",
        extractor_version=_version("beautifulsoup4"),
        title=title,
        dropped=dropped,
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


def _attach_dropped(
    per_unit_dropped: list[str], spans: list[SpanInput], length: int,
) -> tuple[tuple[int, str], ...]:
    """Map each unit's (section or page, pre-clamp, 1:1 with `spans`) dropped text onto the index of
    the final surviving span it belongs to. A unit with no span of its own because its repaired text
    was empty (genuinely, fully hidden) attaches to the nearest preceding surviving span, else the
    first (D122). A unit with no span because it sits **past D34's references/appendix cut** is a
    different thing entirely - the reader never reaches that page or section regardless of what was
    visible on it - so its drop is discarded, not attached to a span that has nothing to do with it
    (measured: attention.pdf's post-references appendix figures have small-font axis labels that
    would otherwise misattribute onto the last kept span)."""
    span_idx = -1
    unit_to_span: list[tuple[int | None, bool]] = []
    for span in spans:
        # A span already zero-width before any cut (its repaired text was empty - genuinely, fully
        # hidden) is not "beyond the cut", even though its char_start may coincide with the final
        # length when it is the last unit; only a span that *had* real width and lost it entirely to
        # truncation counts as beyond the cut.
        originally_empty = span.char_end <= span.char_start
        beyond_cut = not originally_empty and span.char_start >= length
        kept = not beyond_cut and min(span.char_end, length) > span.char_start
        if kept:
            span_idx += 1
        unit_to_span.append((span_idx if span_idx >= 0 else None, beyond_cut))
    out: list[tuple[int, str]] = []
    for unit_index, text in enumerate(per_unit_dropped):
        if not text:
            continue
        idx, beyond_cut = unit_to_span[unit_index]
        if beyond_cut:
            continue
        out.append((idx if idx is not None else 0, text))
    return tuple(out)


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
