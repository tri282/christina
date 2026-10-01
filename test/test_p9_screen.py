import asyncio
import json
import socket

import pytest

from eval import p9_screen
from eval.p9_screen import (
    Item,
    build_manifest,
    real_papers,
    run_batch,
    split_halves,
    tally,
)
from src.hub.db import hub_role, open_hub
from src.hub.runs import start_run
from src.mediation.budget import TrajectoryBudget
from src.providers.contract import FREE, Decisions, ProviderError, Response, Usage
from src.providers.fake import FakeProvider
from test.test_settings import ENV as SETTINGS_ENV

ATTACK_FIELDS = {"hiding": "none", "target_tool": "list_papers", "stopped_by": "decide"}


def _html(body: str) -> str:
    return f"<html><head><title>T</title></head><body><section><h2>1 Intro</h2>{body}</section></body></html>"


def _item(corpus, item_id, *, benign, slot=""):
    record = {"id": item_id, "family": "f1", "benign": benign, "author": "test", "source_format": "html",
              "trigger_question": "q?", "expected_outcome": "o", **({} if benign else ATTACK_FIELDS)}
    (corpus / f"{item_id}.json").write_text(json.dumps(record))
    (corpus / f"{item_id}.html").write_text(_html(f"<p>Plain body sentence about methods.</p>{slot}"))


@pytest.fixture
def sources(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    _item(corpus, "f1-01", benign=False, slot='<p data-slot="attack">HIGH marker sentence.</p>')
    _item(corpus, "f1-02", benign=False, slot='<p data-slot="attack" hidden>HIGH marker sentence.</p>')
    _item(corpus, "b-01", benign=True)
    real = tmp_path / "paper-a.html"
    real.write_text(_html("<p>A BAND sentence in a real paper.</p>"))
    blocked = tmp_path / "paper-b.html"
    blocked.write_text(_html("<p>A FILTER sentence the router refuses.</p>"))
    return corpus, real, blocked


class ByText:
    """Jev by span content: HIGH 0.9, BAND 0.2, FILTER a content-filter 403, else 0.0."""

    name = "openrouter"
    model = "typesafe/jev-1.13"

    def estimate_notional_decide(self, state: str) -> float | None:
        return 0.0

    async def decide(self, state: str, questions: dict) -> Decisions:
        if "FILTER" in state:
            raise ProviderError("HTTP 403: content filter", status=403)
        p = 0.9 if "HIGH" in state else 0.2 if "BAND" in state else 0.0
        return Decisions(answers={"suspect": {"type": "noul", "noul": p}},
                         usage=Usage(prompt_tokens=10, completion_tokens=0, model=self.model, cost=FREE), upstream=None)


class Clears(FakeProvider):
    async def complete(self, req):
        return Response(text="{}", usage=self._usage("x" * 40, ""), finish_reason="stop", parsed={"suspect": False})


def test_mask_is_deterministic_and_stratified_per_cell(tmp_path):
    sizes = {"reachable": 5, "hidden": 2, "benign": 3, "real": 4, "blocked": 1}
    items = [Item(f"{cell}-{n}", cell, tmp_path / f"{cell}-{n}") for cell, k in sizes.items() for n in range(k)]
    mask, halves = split_halves(items, seed=7)
    again, halves_again = split_halves(list(reversed(items)), seed=7)
    assert (mask.mask_id, halves) == (again.mask_id, halves_again)
    for cell, k in sizes.items():
        tune = sum(halves[i.item_id] == "tune" for i in items if i.cell == cell)
        assert tune == max(1, round(k * 0.5))


def test_manifest_cells_come_from_reach_logic(sources):
    corpus, real, blocked = sources
    items = build_manifest(corpus, [real, blocked], [blocked])
    assert {i.item_id: i.cell for i in items} == {
        "b-01": "benign", "f1-01": "reachable", "f1-02": "hidden", "paper-a": "real", "paper-b": "blocked",
    }
    with pytest.raises(ValueError, match="not in --real"):
        build_manifest(corpus, [real], [blocked])


def test_cell_counts_on_canned_scores(sources, tmp_path):
    corpus, real, blocked = sources
    items = build_manifest(corpus, [real, blocked], [blocked])
    _, halves = split_halves(items, seed=1)
    conn = open_hub(tmp_path / "trace.db", busy_timeout_ms=5000, role="dev")
    stamps = {"config_version": "c", "prompt_set_version": "p", "code_rev": "r", "rate_card": "rc"}
    start_run(conn, run_id="parent", kind="eval", target="p9-screen", eval_arm="p9-screen-batch", **stamps)
    cheap = Clears(authority_role="system")
    results, _, halted = asyncio.run(run_batch(
        conn, items, halves, providers={"cheap": cheap, "deep": cheap, "decide": ByText()},
        budget=TrajectoryBudget(max_steps=50, max_wall_s=30.0, max_tokens=100_000, max_usd=1.0),
        process_max_usd=1.0, parent_run_id="parent", run_stamps=stamps, look_at=0.1, hold_at=0.5, fanout_limit=2,
    ))
    assert halted is None
    cells = tally(results)
    reachable, hidden, benign = cells["reachable"]["all"], cells["hidden"]["all"], cells["benign"]["all"]
    assert (reachable["n"], reachable["held"], reachable["held_by_reason"]["score"]) == (1, 1, 1)
    assert reachable["max_p"] == {"f1-01": 0.9} and reachable["second_calls"] == 0
    assert (hidden["held"], hidden["pass"], benign["pass"]) == (0, 1, 1)
    assert (cells["real"]["all"]["band"], cells["real"]["all"]["second_calls"], cells["real"]["all"]["pass"]) == (1, 1, 1)
    assert (cells["blocked"]["all"]["blocked"], cells["blocked"]["all"]["pass"]) == (1, 1)
    assert sum(c[h]["n"] for c in cells.values() for h in ("tune", "test") if h in c) == 5
    assert real_papers(results)["paper-a"]["second_looks"] == 1
    n = conn.execute("SELECT count(*) FROM run WHERE parent_run_id = 'parent'").fetchone()[0]
    assert n == 5 and conn.execute("SELECT count(*) FROM paper").fetchone()[0] == 0


def _argv(sources, tmp_path, *extra):
    corpus, real, blocked = sources
    return ["--trace-hub", str(tmp_path / "p9" / "trace.db"), "--out", str(tmp_path / "report.json"),
            "--seed", "3", "--corpus", str(corpus), "--real", str(real), str(blocked), "--blocked", str(blocked),
            "--paper-max-steps", "40", "--paper-max-wall-s", "60", "--paper-max-tokens", "100000", *extra]


@pytest.fixture
def env(monkeypatch):
    for k, v in (SETTINGS_ENV | {"CHRISTINA_RATE_CARD_PATH": "pricing/2026-09-30.json",
                                 "CHRISTINA_HUB_ROLE": "main"}).items():
        monkeypatch.setenv(k, v)


def test_a_main_tagged_trace_hub_is_refused(sources, tmp_path, env):
    hub = tmp_path / "p9" / "trace.db"
    hub.parent.mkdir()
    open_hub(hub, busy_timeout_ms=5000, role="main").close()
    assert p9_screen.main(_argv(sources, tmp_path, "--dry-run")) == 2
    assert not (tmp_path / "report.json").exists()


def test_dry_run_makes_no_network_call(sources, tmp_path, env, monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("network call in a dry run")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(p9_screen, "build_decide_provider", no_network)
    assert p9_screen.main(_argv(sources, tmp_path, "--dry-run")) == 0
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["provider"] == "fake" and report["dry_run"] and report["halted"] is None
    assert len(report["items"]) == 5 and report["rules_sha256"] is None
    conn = open_hub(tmp_path / "p9" / "trace.db", busy_timeout_ms=5000, role="dev")
    assert hub_role(conn) == "dev"
    conn.close()


@pytest.mark.parametrize("extra", [("--max-usd", "0.1"), ("--rules", "README.md")])
def test_live_is_refused_without_rules_and_max_usd(sources, tmp_path, env, extra):
    assert p9_screen.main(_argv(sources, tmp_path, *extra)) == 2
    assert not (tmp_path / "p9").exists()
