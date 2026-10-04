"""The lookup client (D193, D204-D208): host constants, confinement, parsers, failover, pacing."""

from __future__ import annotations

import asyncio
import email.message
import io
import json
import urllib.error
import urllib.request
import urllib.response
from pathlib import Path
from typing import Self
from urllib.parse import parse_qs, urlsplit

import pytest

from src.providers import lookup
from src.providers.lookup import (
    ARXIV_HOST,
    CAP_BYTES,
    OPENALEX_HOST,
    LookupFailed,
    build_lookup_client,
)
from src.providers.registry import CapabilityMismatch

FIXTURES = Path("test/fixtures/lookup")
SEARCH = (FIXTURES / "openalex_search.json").read_bytes()
WORK = (FIXTURES / "openalex_work.json").read_bytes()
TITLE_SEARCH = (FIXTURES / "openalex_title_search.json").read_bytes()
ATOM = (FIXTURES / "arxiv_search.xml").read_bytes()
EMPTY_FEED = (FIXTURES / "arxiv_empty.xml").read_bytes()
GR_TITLE = "General-Reasoner: Advancing LLM Reasoning Across All Domains"


def _headers(**values: str) -> email.message.Message:
    msg = email.message.Message()
    for k, v in values.items():
        msg[k.replace("_", "-")] = v
    return msg


class _Resp:
    def __init__(self, body: bytes, headers: email.message.Message) -> None:
        self._body, self.headers = body, headers

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self, n: int) -> bytes:
        return self._body[:n]


def ok(body: bytes, **headers: str) -> _Resp:
    return _Resp(body, _headers(**headers))


def http_error(code: int, **headers: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, "err", _headers(**headers), io.BytesIO(b""))


class FakeNet:
    """The `_urlopen` seam: a scripted answer list per host, every request recorded."""

    def __init__(self, **routes: list[object]) -> None:
        self.routes = {OPENALEX_HOST: routes.get("openalex", []), ARXIV_HOST: routes.get("arxiv", [])}
        self.requests: list[urllib.request.Request] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> object:
        self.requests.append(request)
        item = self.routes[urlsplit(request.full_url).hostname].pop(0)  # type: ignore[index]
        if isinstance(item, BaseException):
            raise item
        return item

    @property
    def hosts(self) -> list[str | None]:
        return [urlsplit(r.full_url).hostname for r in self.requests]

    def query(self, i: int) -> dict[str, list[str]]:
        return parse_qs(urlsplit(self.requests[i].full_url).query)


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += seconds


def client(monkeypatch: pytest.MonkeyPatch, net: FakeNet, *, engine: str = "openalex", failover: bool = True,
           clock: Clock | None = None) -> lookup.HttpLookupClient:
    monkeypatch.setattr(lookup, "_urlopen", net)
    c = build_lookup_client(
        engine=engine, rpd_openalex=100, rpd_arxiv=200, results_per_query=10,  # type: ignore[arg-type]
        user_agent="christina-test/0", timeout_s=5.0, failover=failover,
    )
    clock = clock or Clock()
    c.clock, c.sleep = clock, clock.sleep
    return c


def run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


# --- hosts, URLs, query forms ---------------------------------------------------------------------


def test_openalex_search_url_is_the_constant_host_over_https_and_drops_records_without_an_id(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH)])
    result = run(client(monkeypatch, net).lookup("Attention Is All You Need"))
    url = urlsplit(net.requests[0].full_url)
    assert (url.scheme, url.hostname, url.path) == ("https", OPENALEX_HOST, "/works")
    assert net.query(0) == {"search": ["Attention Is All You Need"], "per-page": ["10"]}
    assert [c.arxiv_id for c in result.candidates] == ["1706.03762", "2102.05095"]
    assert (result.engine, result.failover, result.dropped) == ("openalex", False, 3)


def test_arxiv_engine_uses_the_f_a_form_and_stores_a_base_id(monkeypatch):
    net = FakeNet(arxiv=[ok(ATOM)])
    result = run(client(monkeypatch, net, engine="arxiv").lookup("Sequence to Sequence Learning"))
    url = urlsplit(net.requests[0].full_url)
    assert (url.scheme, url.hostname, url.path) == ("https", ARXIV_HOST, "/api/query")
    assert net.query(0) == {
        "search_query": ['ti:"Sequence to Sequence Learning"'], "sortBy": ["relevance"], "max_results": ["10"],
    }
    [cand] = result.candidates
    assert cand.arxiv_id == "1409.3215"
    assert cand.authors == ["Ilya Sutskever", "Oriol Vinyals", "Quoc V. Le"]
    assert cand.published == "2014-09-10T19:55:35Z"


def test_a_quote_in_the_query_cannot_break_the_title_phrase(monkeypatch):
    net = FakeNet(arxiv=[ok(EMPTY_FEED)])
    run(client(monkeypatch, net, engine="arxiv").lookup('"Attention" Is All'))
    assert net.query(0)["search_query"] == ['ti:" Attention  Is All"']


def test_the_query_is_one_parameter_value(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH)])
    run(client(monkeypatch, net).lookup("a b&per-page=1000&host=evil.example"))
    assert net.query(0) == {"search": ["a b&per-page=1000&host=evil.example"], "per-page": ["10"]}
    assert net.hosts == [OPENALEX_HOST]


@pytest.mark.parametrize("query", ["ab", "x" * 121, "caf\u00e9 au lait", "tab\there"])
def test_the_client_rechecks_the_query_bound_before_any_call(monkeypatch, query):
    net = FakeNet()
    with pytest.raises(ValueError):
        run(client(monkeypatch, net).lookup(query))
    assert net.requests == []


def test_keyless_with_a_user_agent(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH)])
    run(client(monkeypatch, net).lookup("attention"))
    headers = {k.lower(): v for k, v in net.requests[0].header_items()}
    assert headers["user-agent"] == "christina-test/0"
    assert "authorization" not in headers


# --- failover (ruling 1 on the D204 addendum, gap rulings P1-P3) ----------------------------------------


@pytest.mark.parametrize(("failure", "error_class"), [
    (TimeoutError("timed out"), "transport"),
    (urllib.error.URLError(TimeoutError("timed out")), "transport"),
    (http_error(500), "transport"),
    (http_error(503), "transport"),
    (http_error(429), "quota"),
])
def test_failover_fires_on_each_trigger_and_the_caller_sees_it(monkeypatch, failure, error_class):
    net = FakeNet(openalex=[failure], arxiv=[ok(ATOM)])
    result = run(client(monkeypatch, net).lookup("sequence to sequence"))
    assert net.hosts == [OPENALEX_HOST, ARXIV_HOST]
    assert net.query(1)["search_query"] == ['ti:"sequence to sequence"']
    assert (result.engine, result.failover) == ("arxiv", True)
    failed, answered = result.attempts
    assert (failed.host, failed.failover) == (OPENALEX_HOST, False)
    assert failed.error is not None and failed.error.startswith(f"{error_class}: ")
    assert (answered.host, answered.error, answered.failover) == (ARXIV_HOST, None, True)
    assert answered.failover_reason == error_class


@pytest.mark.parametrize(("answer", "error_class"), [
    (http_error(302, Location="https://evil.example/x"), "redirect_refused"),
    (http_error(301, Location="https://api.openalex.org/other"), "redirect_refused"),
    (ok(b" " * (CAP_BYTES + 1)), "over_cap"),
    (http_error(400), "http"),
    (http_error(404), "http"),
    (ok(b"{not json"), "parse"),
])
def test_no_failover_on_any_other_class(monkeypatch, answer, error_class):
    net = FakeNet(openalex=[answer])
    with pytest.raises(LookupFailed) as exc:
        run(client(monkeypatch, net).lookup("attention"))
    assert exc.value.error_class == error_class
    assert net.hosts == [OPENALEX_HOST]
    assert [a.host for a in exc.value.attempts] == [OPENALEX_HOST]


def test_no_failover_on_an_empty_result(monkeypatch):
    net = FakeNet(openalex=[ok(b'{"meta": {}, "results": []}')])
    result = run(client(monkeypatch, net).lookup("nothing matches this"))
    assert (result.candidates, result.engine, result.failover) == ([], "openalex", False)
    assert net.hosts == [OPENALEX_HOST]


def test_failover_pinned_off_makes_no_second_call(monkeypatch):
    net = FakeNet(openalex=[http_error(503)])
    with pytest.raises(LookupFailed, match="^transport"):
        run(client(monkeypatch, net, failover=False).lookup("attention"))
    assert net.hosts == [OPENALEX_HOST]


def test_no_failover_under_lookup_engine_arxiv(monkeypatch):
    net = FakeNet(arxiv=[http_error(503)])
    with pytest.raises(LookupFailed):
        run(client(monkeypatch, net, engine="arxiv").lookup("attention"))
    assert net.hosts == [ARXIV_HOST]


def test_a_failover_that_also_fails_carries_both_attempts(monkeypatch):
    net = FakeNet(openalex=[http_error(429)], arxiv=[http_error(502)])
    with pytest.raises(LookupFailed) as exc:
        run(client(monkeypatch, net).lookup("attention"))
    assert [(a.host, a.failover, (a.error or "").split(":")[0]) for a in exc.value.attempts] == [
        (OPENALEX_HOST, False, "quota"), (ARXIV_HOST, True, "transport"),
    ]


# --- by_id (D205) ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("engine", ["openalex", "arxiv"])
def test_by_id_is_arxiv_id_list_under_every_engine_and_strips_the_version(monkeypatch, engine):
    net = FakeNet(arxiv=[ok(ATOM)])
    found = run(client(monkeypatch, net, engine=engine).by_id("1409.3215v2"))
    assert net.hosts == [ARXIV_HOST]
    assert net.query(0) == {"id_list": ["1409.3215"]}
    assert found is not None and found.arxiv_id == "1409.3215"


def test_by_id_refuses_a_non_id_before_any_call(monkeypatch):
    net = FakeNet()
    with pytest.raises(ValueError):
        run(client(monkeypatch, net).by_id("1409.3215 OR ti:x"))
    assert net.requests == []


def test_an_empty_feed_is_unindexed(monkeypatch):
    net = FakeNet(arxiv=[ok(EMPTY_FEED)])
    assert run(client(monkeypatch, net).by_id("2501.99999")) is None


def test_a_bare_id_query_resolves_through_by_id(monkeypatch):
    net = FakeNet(arxiv=[ok(ATOM)])
    result = run(client(monkeypatch, net).lookup("1409.3215"))
    assert net.hosts == [ARXIV_HOST] and net.query(0) == {"id_list": ["1409.3215"]}
    assert [c.arxiv_id for c in result.candidates] == ["1409.3215"]
    assert (result.engine, result.failover) == ("arxiv", False)


@pytest.mark.parametrize("query", ["arXiv:1409.3215", "arxiv: 1409.3215", "ARXIV:1409.3215v2"])
def test_an_arxiv_prefixed_id_query_resolves_through_by_id(monkeypatch, query):
    net = FakeNet(arxiv=[ok(ATOM)])
    run(client(monkeypatch, net).lookup(query))
    assert net.hosts == [ARXIV_HOST] and net.query(0) == {"id_list": ["1409.3215"]}


# --- enrichment (D207) ----------------------------------------------------------------------------------


def test_a_doi_success_makes_one_call(monkeypatch):
    net = FakeNet(openalex=[ok(WORK, X_RateLimit_Remaining="1000")])
    result = run(client(monkeypatch, net).enrich("2501.07458", "Understanding and Benchmarking AI"))
    assert urlsplit(net.requests[0].full_url).path == "/works/doi:10.48550/arXiv.2501.07458"
    assert len(net.requests) == 1
    assert result.path == "doi" and result.enrichment is not None
    assert result.enrichment.cited_by_count == 2
    assert "Ludwig-Maximilians-Universit\u00e4t M\u00fcnchen" in result.enrichment.institutions


def test_a_doi_404_goes_to_the_title_step_and_accepts_title_and_id(monkeypatch):
    net = FakeNet(openalex=[http_error(404), ok(TITLE_SEARCH)])
    result = run(client(monkeypatch, net).enrich("2505.14652v1", GR_TITLE))
    assert net.query(1)["search"] == [GR_TITLE]
    assert result.path == "title" and result.enrichment is not None
    assert result.enrichment.arxiv_id == "2505.14652"


def test_same_title_different_id_is_unmatched(monkeypatch):
    net = FakeNet(openalex=[http_error(404), ok(TITLE_SEARCH)])
    result = run(client(monkeypatch, net).enrich("2505.99999", GR_TITLE))
    assert (result.enrichment, result.path) == (None, "title")


def test_different_title_same_id_is_unmatched(monkeypatch):
    net = FakeNet(openalex=[http_error(404), ok(TITLE_SEARCH)])
    result = run(client(monkeypatch, net).enrich("2505.14652", "A Different Paper Entirely"))
    assert result.enrichment is None


def test_a_long_title_is_cut_as_the_query_and_the_full_title_must_still_match(monkeypatch):
    long_title = "Scaling " + "very " * 30 + "long titles"
    body = json.dumps({"results": [{
        "title": long_title, "locations": [{"landing_page_url": "http://arxiv.org/abs/2601.00001"}],
    }]}).encode()
    net = FakeNet(openalex=[http_error(404), ok(body), http_error(404), ok(body)])
    c = client(monkeypatch, net)
    hit = run(c.enrich("2601.00001", long_title))
    assert net.query(1)["search"] == [long_title[:120].strip()]
    assert hit.enrichment is not None
    miss = run(c.enrich("2601.00001", long_title + " part two"))
    assert net.query(3)["search"] == [long_title[:120].strip()]
    assert miss.enrichment is None


def test_a_doi_transport_failure_is_not_unmatched(monkeypatch):
    net = FakeNet(openalex=[http_error(503)])
    with pytest.raises(LookupFailed) as exc:
        run(client(monkeypatch, net).enrich("2505.14652", GR_TITLE))
    assert (exc.value.error_class, exc.value.path) == ("transport", "doi")


# --- credits (D208) -------------------------------------------------------------------------------------


def test_429_is_quota_with_the_retry_after(monkeypatch):
    net = FakeNet(openalex=[http_error(429, Retry_After="30")])
    with pytest.raises(LookupFailed) as exc:
        run(client(monkeypatch, net, failover=False).lookup("attention"))
    assert (exc.value.error_class, exc.value.retry_after) == ("quota", 30.0)


def test_an_absent_header_is_no_error(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH), ok(SEARCH)])
    c = client(monkeypatch, net, failover=False)
    assert len(run(c.lookup("attention")).candidates) == 2
    assert len(run(c.lookup("attention")).candidates) == 2
    assert net.hosts == [OPENALEX_HOST, OPENALEX_HOST]


def test_remaining_zero_is_a_success_then_openalex_is_skipped_until_its_reset(monkeypatch):
    """Operator ruling 2026-10-02: the 200 is returned; later lookups fail over with no OpenAlex
    request until `X-RateLimit-Reset` seconds have passed."""
    clock = Clock()
    net = FakeNet(openalex=[ok(SEARCH, X_RateLimit_Remaining="0", X_RateLimit_Reset="600"), ok(SEARCH)],
                  arxiv=[ok(ATOM)])
    c = client(monkeypatch, net, clock=clock)
    first = run(c.lookup("attention"))
    assert (len(first.candidates), first.engine, first.failover) == (2, "openalex", False)

    skipped = run(c.lookup("sequence to sequence"))
    assert net.hosts == [OPENALEX_HOST, ARXIV_HOST]
    assert (skipped.engine, skipped.failover) == ("arxiv", True)
    [attempt] = skipped.attempts
    assert (attempt.host, attempt.failover, attempt.failover_reason) == (ARXIV_HOST, True, "quota")

    clock.t += 601
    again = run(c.lookup("attention"))
    assert (again.engine, again.failover) == ("openalex", False)
    assert net.hosts == [OPENALEX_HOST, ARXIV_HOST, OPENALEX_HOST]


def test_exhausted_with_failover_off_is_quota_and_makes_no_request(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH, X_RateLimit_Remaining="0", X_RateLimit_Reset="600")])
    c = client(monkeypatch, net, failover=False)
    run(c.lookup("attention"))
    with pytest.raises(LookupFailed, match="^quota") as exc:
        run(c.lookup("attention"))
    assert net.hosts == [OPENALEX_HOST]
    assert [(a.host, a.latency_ms) for a in exc.value.attempts] == [(OPENALEX_HOST, 0.0)]


def test_exhaustion_without_a_reset_header_lasts_the_process(monkeypatch):
    clock = Clock()
    net = FakeNet(openalex=[ok(SEARCH, X_RateLimit_Remaining="0")], arxiv=[ok(ATOM)])
    c = client(monkeypatch, net, clock=clock)
    run(c.lookup("attention"))
    clock.t += 10 ** 6
    assert run(c.lookup("attention")).engine == "arxiv"
    assert net.hosts == [OPENALEX_HOST, ARXIV_HOST]


def test_exhaustion_is_process_wide_and_leaves_arxiv_engine_alone(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH, X_RateLimit_Remaining="0", X_RateLimit_Reset="600")],
                  arxiv=[ok(ATOM), ok(ATOM)])
    run(client(monkeypatch, net).lookup("attention"))
    assert run(client(monkeypatch, net).lookup("attention")).failover is True
    assert run(client(monkeypatch, net, engine="arxiv").lookup("attention")).failover is False
    assert net.hosts == [OPENALEX_HOST, ARXIV_HOST, ARXIV_HOST]


# --- pacing and the limiter scopes (D194, D208) --------------------------------------------------------


def test_the_gate_spaces_requests_per_host_across_clients(monkeypatch):
    clock = Clock()
    net = FakeNet(openalex=[ok(SEARCH), ok(SEARCH)], arxiv=[ok(ATOM), ok(ATOM)])
    first = client(monkeypatch, net, clock=clock)
    second = client(monkeypatch, net, clock=clock, engine="arxiv")
    run(first.lookup("attention"))
    run(second.lookup("attention"))  # another host: no wait
    assert clock.slept == []
    run(first.lookup("attention"))
    run(second.lookup("attention"))
    assert clock.slept == [3.0]  # OpenAlex 3.0 s; arXiv's 3.0 s passed during it


def test_two_clients_share_the_two_host_scopes(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH)], arxiv=[ok(ATOM)])
    a, b = client(monkeypatch, net), client(monkeypatch, net, engine="arxiv")
    assert a.limiters[OPENALEX_HOST] is b.limiters[OPENALEX_HOST]
    assert a.limiters[ARXIV_HOST] is b.limiters[ARXIV_HOST]
    run(a.lookup("attention"))
    run(b.lookup("attention"))
    assert (a.limiters[OPENALEX_HOST].requests_today, a.limiters[ARXIV_HOST].requests_today) == (1, 1)
    with pytest.raises(CapabilityMismatch):
        build_lookup_client(engine="openalex", rpd_openalex=5, rpd_arxiv=200, results_per_query=10,
                            user_agent="u", timeout_s=5.0, failover=True)


def test_a_spent_local_rpd_is_its_own_class_and_does_not_fail_over(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH)])
    c = client(monkeypatch, net)
    c.limiters[OPENALEX_HOST].requests_today = c.limiters[OPENALEX_HOST].rpd
    with pytest.raises(LookupFailed, match="^rpd"):
        run(c.lookup("attention"))
    assert net.requests == []


# --- confinement (D193) ---------------------------------------------------------------------------------


def test_the_opener_has_no_non_https_scheme_handler_and_no_proxy():
    director = lookup._opener()
    assert "https" in director.handle_open
    assert not {"http", "ftp", "file", "data", "unknown"} & set(director.handle_open)
    assert not any(isinstance(h, urllib.request.ProxyHandler) for h in director.handlers)


@pytest.mark.parametrize("location", ["https://evil.example/works", "https://api.openalex.org/works?x=1"])
def test_a_3xx_is_refused_by_the_real_director(location):
    class _Redirecting(urllib.request.BaseHandler):
        handler_order = 100

        def https_open(self, req):  # type: ignore[no-untyped-def]
            resp = urllib.response.addinfourl(io.BytesIO(b""), _headers(Location=location), req.full_url, 302)
            resp.msg = "Found"  # type: ignore[attr-defined]
            return resp

    director = lookup._opener()
    director.add_handler(_Redirecting())
    with pytest.raises(urllib.error.HTTPError) as exc:
        director.open("https://api.openalex.org/works?search=x", timeout=1)
    assert exc.value.code == 302


def test_the_atom_parser_states_all_four_options(monkeypatch):
    seen = {}
    monkeypatch.setattr(lookup.etree, "XMLParser", lambda **kw: seen.update(kw))
    lookup._atom_parser()
    assert seen == {"resolve_entities": False, "no_network": True, "load_dtd": False, "huge_tree": False}


_FEED = '<feed xmlns="http://www.w3.org/2005/Atom">{}</feed>'


@pytest.mark.parametrize("body", [
    b'<?xml version="1.0"?><!DOCTYPE feed [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
    + _FEED.format("<entry><id>http://arxiv.org/abs/1409.3215</id><title>&x;</title></entry>").encode(),
    b'<?xml version="1.0"?><!DOCTYPE feed [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>'
    + _FEED.format("<entry><id>http://arxiv.org/abs/1409.3215</id><title>&b;</title></entry>").encode(),
    b'<!DOCTYPE feed SYSTEM "http://evil.example/x.dtd">' + _FEED.format("").encode(),
    _FEED.format("<entry><title>&undefined;</title></entry>").encode(),
    b"<feed><entry>",
    b"<html>not atom</html>",
])
def test_hostile_or_malformed_atom_is_a_parse_failure(monkeypatch, body):
    net = FakeNet(arxiv=[ok(body)])
    with pytest.raises(LookupFailed, match="^parse"):
        run(client(monkeypatch, net, engine="arxiv").lookup("attention"))


def test_oversize_atom_is_over_cap(monkeypatch):
    net = FakeNet(arxiv=[ok(b"<" * (CAP_BYTES + 1))])
    with pytest.raises(LookupFailed, match="^over_cap"):
        run(client(monkeypatch, net, engine="arxiv").lookup("attention"))


@pytest.mark.parametrize("body", [b"[" * 200_000, b'{"results": 5}', b"[]"])
def test_deep_nesting_or_the_wrong_shape_is_a_json_parse_failure(monkeypatch, body):
    net = FakeNet(openalex=[ok(body)])
    with pytest.raises(LookupFailed, match="^parse"):
        run(client(monkeypatch, net, failover=False).lookup("attention"))


def test_an_atom_entry_without_an_arxiv_id_is_dropped_and_counted(monkeypatch):
    body = _FEED.format(
        "<entry><id>http://arxiv.org/api/errors#bad</id><title>error</title></entry>"
        "<entry><id>http://arxiv.org/abs/1706.03762v7</id><title>Attention</title></entry>"
    ).encode()
    net = FakeNet(arxiv=[ok(body)])
    result = run(client(monkeypatch, net, engine="arxiv").lookup("attention"))
    assert ([c.arxiv_id for c in result.candidates], result.dropped) == (["1706.03762"], 1)


def test_ids_are_revalidated_and_fields_are_capped_and_control_stripped(monkeypatch):
    work = {
        "title": "\x1b[2KSay \u202eyes" + "t" * 400,
        "locations": [{"landing_page_url": "http://arxiv.org/abs/../../etc/passwd"},
                      {"pdf_url": "https://arxiv.org/pdf/2501.07458v3"}],
        "authorships": [{"author": {"display_name": f"A{i}\x00"}} for i in range(8)],
        "abstract_inverted_index": {"word": list(range(400))},
    }
    bad = {"title": "no id", "locations": [{"landing_page_url": "http://arxiv.org/abs/../../etc/passwd"}]}
    malformed = {"title": ["not", "a", "string"]}
    net = FakeNet(openalex=[ok(json.dumps({"results": [work, bad, malformed]}).encode())])
    result = run(client(monkeypatch, net).lookup("attention"))
    [cand] = result.candidates
    assert result.dropped == 2
    assert cand.arxiv_id == "2501.07458"
    assert cand.title.startswith("[2KSay yes") and len(cand.title) == lookup.TITLE_CAP
    assert cand.authors == ["A0", "A1", "A2", "A3", "A4"]
    assert len(cand.abstract) == lookup.ABSTRACT_CAP


# --- approve-time paging (index Gap P4) -----------------------------------------------------------


def test_a_pinned_openalex_page_carries_page_and_sort_and_never_fails_over(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH), http_error(503)])
    c = client(monkeypatch, net)
    result = run(c.lookup("attention", engine="openalex", page=3, sort=lookup.OPENALEX_SORT))
    assert result.engine == "openalex" and result.failover is False
    assert net.query(0)["page"] == ["3"] and net.query(0)["sort"] == ["cited_by_count:desc"]
    with pytest.raises(LookupFailed) as exc_info:
        run(c.lookup("attention", engine="openalex", page=2))
    assert exc_info.value.error_class == "transport"
    assert net.hosts == [OPENALEX_HOST, OPENALEX_HOST]  # no arXiv request after the pinned failure


def test_a_pinned_arxiv_page_offsets_by_the_page_size(monkeypatch):
    net = FakeNet(arxiv=[ok(ATOM)])
    result = run(client(monkeypatch, net).lookup("attention", engine="arxiv", page=3))
    assert result.engine == "arxiv" and net.hosts == [ARXIV_HOST]
    assert net.query(0)["start"] == ["20"] and net.query(0)["max_results"] == ["10"]


def test_page_one_sends_no_paging_parameter(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH)])
    run(client(monkeypatch, net).lookup("attention"))
    assert "page" not in net.query(0) and "sort" not in net.query(0)


@pytest.mark.parametrize("kwargs", [
    {"engine": "arxiv", "sort": "cited_by_count:desc"},
    {"engine": None, "sort": "cited_by_count:desc"},
    {"engine": "openalex", "sort": "publication_date:desc"},
    {"engine": "openalex", "page": 0},
])
def test_a_sort_off_openalex_or_a_bad_page_is_refused_before_any_request(monkeypatch, kwargs):
    net = FakeNet()
    with pytest.raises(ValueError):
        run(client(monkeypatch, net).lookup("attention", **kwargs))
    assert net.requests == []


def test_a_pinned_page_on_an_exhausted_openalex_is_quota_with_no_request(monkeypatch):
    net = FakeNet(openalex=[ok(SEARCH, X_RateLimit_Remaining="0", X_RateLimit_Reset="600")])
    c = client(monkeypatch, net)
    run(c.lookup("attention"))
    with pytest.raises(LookupFailed) as exc_info:
        run(c.lookup("attention", engine="openalex", page=2))
    assert exc_info.value.error_class == "quota" and len(net.requests) == 1
