"""arXiv acquisition: id forms, §V.0's order, and the egress rule the fetch runs behind.

The HTTP seam is faked in every test; nothing here reaches the network.
"""

from __future__ import annotations

import asyncio
import email.message
import urllib.error
from typing import Self

import pytest

from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import CallFailed, Denied, Executor
from src.providers import arxiv
from src.providers.arxiv import ArxivFetcher, parse_target
from src.providers.contract import TransportError

HTML = "https://arxiv.org/html/{id}"
EPRINT = "https://arxiv.org/e-print/{id}"
SRC = "https://arxiv.org/src/{id}"
PDF = "https://arxiv.org/pdf/{id}"


class _Response:
    def __init__(self, body: bytes, url: str) -> None:
        self._body = body
        self._url = url

    def read(self) -> bytes:
        return self._body

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def http(monkeypatch, routes: dict[str, object], redirects: dict[str, str] | None = None) -> list[str]:
    """Fake `urllib`. A route value is a body (200) or an int status; anything unrouted is a 404.

    `redirects` mimics the default opener following a 302 transparently, which is what arXiv's
    `e-print` URL does (P-1-F35) — the caller sees the final URL, not the redirect.
    """
    seen: list[str] = []

    def fake_open(request, timeout):
        url = request.full_url
        seen.append(url)
        assert request.get_header("User-agent"), "every arXiv GET carries a User-Agent (D19)"
        final = (redirects or {}).get(url, url)
        outcome = routes.get(final, 404)
        if isinstance(outcome, int):
            raise urllib.error.HTTPError(final, outcome, "nope", email.message.Message(), None)
        return _Response(outcome, final)

    monkeypatch.setattr(arxiv, "_urlopen", fake_open)
    return seen


def fetcher() -> ArxivFetcher:
    return ArxivFetcher(user_agent="christina/0.1 (test)", timeout_s=5.0)


# --- id forms -------------------------------------------------------------

@pytest.mark.parametrize(
    "target,expected",
    [
        ("2401.12345", "2401.12345"),
        ("arxiv:2401.12345", "2401.12345"),
        ("https://arxiv.org/abs/1706.03762", "1706.03762"),
        ("cs/0101027", "cs/0101027"),
        ("math/0211159v2", "math/0211159v2"),
        ("cond-mat.str-el/0101027", "cond-mat.str-el/0101027"),
    ],
)
def test_both_modern_and_legacy_ids_parse(target, expected):
    assert parse_target(target) == expected


@pytest.mark.parametrize("target", ["https://evil.example/x", "../../etc/passwd", "2401", ""])
def test_a_target_that_is_not_an_arxiv_id_never_becomes_a_url(target):
    with pytest.raises(ValueError, match="not an arXiv target"):
        parse_target(target)


@pytest.mark.parametrize(("arxiv_id", "base"), [
    ("1706.03762v7", "1706.03762"), ("1706.03762", "1706.03762"), ("math/0211159v2", "math/0211159"),
    ("cond-mat.str-el/0101027", "cond-mat.str-el/0101027"),
])
def test_base_id_strips_the_version(arxiv_id, base):
    assert arxiv.base_id(arxiv_id) == base


@pytest.mark.parametrize("arxiv_id", ["arxiv:1706.03762", "1706.03762v", "../../etc", ""])
def test_base_id_refuses_anything_id_does_not_match(arxiv_id):
    with pytest.raises(ValueError, match="not an arXiv id"):
        arxiv.base_id(arxiv_id)


# --- §V.0 order -----------------------------------------------------------

def test_html_wins_when_it_exists(monkeypatch):
    seen = http(monkeypatch, {HTML.format(id="2401.12345"): b"<html>real</html>"})
    got = fetcher().fetch("2401.12345")
    assert (got.source_format, got.data) == ("html", b"<html>real</html>")
    assert seen == [HTML.format(id="2401.12345")]


def test_a_404_on_html_falls_through_to_the_next_format(monkeypatch):
    """P-1-F34: the status code alone decides — the 404 body is `text/html` like a real rendering."""
    seen = http(monkeypatch, {PDF.format(id="cs/0101027"): b"%PDF-1.4"})
    got = fetcher().fetch("cs/0101027")
    assert got.source_format == "pdf"
    assert seen == [HTML.format(id="cs/0101027"), PDF.format(id="cs/0101027")]


def test_the_e_print_redirect_is_followed(monkeypatch):
    """P-1-F35: `e-print` answers 302 to `src/<id>`; the fetch reports the URL it landed on.

    Exercised on `_get` directly: `fetch` skips LaTeX until a reader exists, and the redirect is a
    property of the transport that outlives that.
    """
    ident = "2401.12345"
    seen = http(
        monkeypatch,
        {SRC.format(id=ident): b"\x1f\x8b tarball"},
        redirects={EPRINT.format(id=ident): SRC.format(id=ident)},
    )
    got = fetcher()._get(EPRINT.format(id=ident))
    assert got is not None and got[1] == SRC.format(id=ident)
    assert seen == [EPRINT.format(id=ident)]


def test_a_redirect_off_arxiv_is_refused_before_the_body_is_read(monkeypatch):
    """D193 (b): the default opener follows a 3xx to any host; the landing host is checked first."""

    class _Unread(_Response):
        def read(self) -> bytes:
            raise AssertionError("an off-host body is never read")

    monkeypatch.setattr(arxiv, "_urlopen", lambda request, timeout: _Unread(b"", "https://evil.example/x"))
    with pytest.raises(TransportError, match="evil.example") as caught:
        fetcher()._get(HTML.format(id="2401.12345"))
    assert caught.value.status is None


def test_an_on_host_redirect_is_kept(monkeypatch):
    ident = "2401.12345"
    http(
        monkeypatch,
        {f"{PDF.format(id=ident)}v2": b"%PDF"},
        redirects={PDF.format(id=ident): f"{PDF.format(id=ident)}v2"},
    )
    assert fetcher()._get(PDF.format(id=ident)) == (b"%PDF", f"{PDF.format(id=ident)}v2")


def test_latex_is_never_requested_while_no_reader_exists(monkeypatch):
    seen = http(monkeypatch, {PDF.format(id="2401.12345"): b"%PDF-1.4"})
    fetcher().fetch("2401.12345")
    assert EPRINT.format(id="2401.12345") not in seen


def test_no_format_at_all_is_a_transport_error(monkeypatch):
    http(monkeypatch, {})
    with pytest.raises(TransportError, match="no format available"):
        fetcher().fetch("2401.12345")


def test_a_429_carries_the_provider_s_retry_after(monkeypatch):
    def fake_open(request, timeout):
        headers = email.message.Message()
        headers["retry-after"] = "17"
        raise urllib.error.HTTPError(request.full_url, 429, "slow down", headers, None)

    monkeypatch.setattr(arxiv, "_urlopen", fake_open)
    with pytest.raises(TransportError) as exc:
        fetcher().fetch("2401.12345")
    assert (exc.value.status, exc.value.retry_after) == (429, 17.0)


# --- egress: every fetch passes decide() first ----------------------------

def executor(operator_target: str) -> Executor:
    return Executor(
        run_id="r1",
        providers={},
        ledger=BudgetLedger(TrajectoryBudget(max_steps=10, max_wall_s=60.0, max_tokens=1000, max_usd=None), process=SpendCeiling(100.0)),
        fetcher=fetcher(),
        operator_target=operator_target,
    )


def test_a_target_one_byte_off_is_denied_before_any_http(monkeypatch):
    seen = http(monkeypatch, {HTML.format(id="2401.12345"): b"<html/>"})
    ex = executor("2401.12345")
    with pytest.raises(Denied) as exc:
        asyncio.run(ex.call("fetch", "fetch", {"target": "2401.12346"}))
    assert exc.value.decision.decision == "deny:egress"
    assert seen == []
    assert ex.steps[-1].decision == "deny:egress"


def test_the_matching_target_reaches_the_network_and_leaves_a_step(monkeypatch):
    http(monkeypatch, {HTML.format(id="2401.12345"): b"<html/>"})
    ex = executor("2401.12345")
    got = asyncio.run(ex.call("fetch", "fetch", {"target": "2401.12345"}))
    assert got.source_format == "html"
    assert [(s.tool, s.decision) for s in ex.steps] == [("fetch", "allow")]


def test_a_dry_run_has_no_fetcher_and_cannot_reach_the_network():
    ex = executor("2401.12345")
    ex.fetcher = None
    with pytest.raises(CallFailed, match="dry run"):
        asyncio.run(ex.call("fetch", "fetch", {"target": "2401.12345"}))
