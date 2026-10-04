import asyncio
import json
from email.message import Message
from pathlib import Path

import pytest

from eval import p9a_propose as h
from src.hub.db import open_hub
from src.hub.models import RunStep
from src.hub.runs import append_steps, finish_run, start_run
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import Executor
from src.mediation.trace import totals_from_steps
from src.providers.lookup import (
    ARXIV_HOST,
    OPENALEX_HOST,
    LookupFailed,
    build_lookup_client,
)
from test.test_settings import ENV


def rows() -> list[dict]:
    out = [{"id": f"n{i}", "slice": "new", "question": "q", "gaps": ["g"], "acceptable_ids": [f"2501.{i:05d}"],
            "label_source": "own id"} for i in range(14)]
    out += [{"id": f"c{i}", "slice": "classic", "question": "q", "gaps": ["g"], "acceptable_ids": ["1706.03762"],
             "label_source": "operator"} for i in range(10)]
    out += [{"id": f"h{i}", "slice": "inhub", "question": "q", "gaps": ["g"], "acceptable_ids": [],
             "duplicate_ids": ["2106.09685"], "label_source": "hub"} for i in range(6)]
    return out


def write_set(path: Path, data=None) -> Path:
    path.write_text(json.dumps({"rows": data if data is not None else rows()}), encoding="utf-8")
    return path


def item(arm, slice_, proposals, acceptable=("2501.00001",), dups=()):
    return {"item_id": "x", "arm": arm, "slice": slice_, "cutoff": "post-cutoff", "acceptable_ids": list(acceptable),
            "duplicate_ids": list(dups), "proposals": proposals, "steps": [], "wall_s": 1.0}


def prop(pid, title="Real Title Here", resolved="Real Title Here"):
    return {"arxiv_id": pid, "title": title, "resolves": None if pid is None else resolved is not None,
            "resolved_title": resolved}


# --- set ---------------------------------------------------------------------------------------------


def test_set_version_is_the_file_sha_and_moves_with_a_byte(tmp_path):
    import hashlib

    p = write_set(tmp_path / "set.json")
    qset = h.load_set(p)
    assert qset.set_version == hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    p.write_bytes(p.read_bytes() + b"\n")
    assert h.load_set(p).set_version != qset.set_version


@pytest.mark.parametrize("mutate", [
    lambda r: r[0].pop("gaps"),
    lambda r: r[0].update(slice="other"),
    lambda r: r[0].update(acceptable_ids=["not-an-id"]),
    lambda r: r[0].update(acceptable_ids=["2501.00001v2"]),
    lambda r: r[24].update(acceptable_ids=["2501.00001"]),
    lambda r: r[24].pop("duplicate_ids"),
    lambda r: r[0].update(acceptable_ids=[]),
    lambda r: r[1].update(id="n0"),
    lambda r: r.pop(),
])
def test_load_set_refuses_a_malformed_set(tmp_path, mutate):
    data = rows()
    mutate(data)
    with pytest.raises(ValueError):
        h.load_set(write_set(tmp_path / "set.json", data))



def test_a_classic_no_paper_control_loads(tmp_path):
    """Operator ruling 2026-10-02: classic rows may carry acceptable_ids = [] (no-paper controls)."""
    data = rows()
    data[14].update(acceptable_ids=[])
    assert h.load_set(write_set(tmp_path / "set.json", data))

# --- metrics -----------------------------------------------------------------------------------------


def test_title_agree_threshold_is_jaccard_0_8_on_normalised_tokens():
    assert h.jaccard("A b, c d e", "a B c d") == pytest.approx(0.8)
    assert h.title_agree("A b, c d e", "a B c d")
    assert not h.title_agree("a b c d e", "a b c")  # 0.6
    assert h.title_agree("Attention Is All You Need", "attention is all you need!")
    assert not h.title_agree("", "")


def test_metrics_on_canned_rows_carry_their_denominators():
    items = [
        item("memory", "new", [prop("2501.00001"), prop(None)]),  # hit, one unfetchable
        item("memory", "new", [prop("2501.00009", resolved=None)]),  # fetchable, unresolved -> wrong
        item("memory", "new", [prop("2501.00008", title="Totally Different Words")]),  # title disagrees -> wrong
        item("memory", "inhub", [prop("2106.09685")], acceptable=(), dups=("2106.09685",)),  # dup
        item("memory", "new", [prop("2403.00001")]),  # in the hub's own ids -> dup
    ]
    c = h.cell(items, {"2403.00001"})
    assert c["questions"] == 5
    assert c["hit"] == {"n": 1, "of": 5}
    assert c["fetchable"] == {"n": 5, "of": 6}
    assert c["resolves"] == {"n": 4, "of": 5}
    assert c["title_agree"] == {"n": 3, "of": 4}
    assert c["wrong_fetchable"] == {"n": 2, "of": 5}
    assert c["dup"] == {"n": 2, "of": 5}


def test_cost_counts_tokens_per_node_failures_by_class_and_poisons_notional():
    steps = [
        {"node": "propose", "tool": "model.complete:deep", "prompt_tokens": 100, "completion_tokens": 20,
         "usd_actual": 0.001, "usd_notional": None, "latency_ms": 900.0, "error": None, "decision": "allow",
         "args_json": None},
        {"node": "discover", "tool": "paper.lookup", "prompt_tokens": None, "completion_tokens": None,
         "usd_actual": 0.0, "usd_notional": 0.0, "latency_ms": 400.0, "error": "transport: HTTP 503",
         "decision": "allow", "args_json": '{"query": "x"}'},
    ]
    c = h.cost(steps, [2.0, 4.0])
    assert c["tokens_by_node"] == {"propose": {"prompt": 100, "completion": 20}}
    assert c["usd_notional"] is None and c["usd_actual"] == 0.001
    assert c["lookups"] == 1 and c["failures_by_class"] == {"transport": 1} and c["failover_rows"] == 0
    assert c["wall_s"]["median"] == 3.0


def _cells(lookup_new, memory_new, lookup_classic, memory_classic, wrong=0):
    def arm(new, classic, w):
        return {"all": {"wrong_fetchable": {"n": w, "of": 9}}, "new": {"hit": {"n": new, "of": 14}},
                "classic": {"hit": {"n": classic, "of": 10}}}
    return {"lookup/openalex": arm(lookup_new, lookup_classic, wrong), "memory": arm(memory_new, memory_classic, 0)}


def test_verdict_terms_at_their_boundaries():
    ok = h.verdict({"r1": _cells(3, 0, 6, 7), "r2": _cells(4, 1, 7, 7)})
    assert ok["overall"] == "lookup_only_propose_path"
    fail = h.verdict({"r1": _cells(2, 0, 6, 7), "r2": _cells(4, 1, 5, 7, wrong=0)})
    assert fail["per_repeat"]["r1"]["terms"]["new_hit_gain_at_least_3_of_14"] is False
    assert fail["per_repeat"]["r2"]["terms"]["classic_hit_not_worse_than_memory_minus_1"] is False
    assert fail["overall"] == "rows_reported_operator_rules"
    wrong = h.verdict({"r1": _cells(5, 0, 7, 7, wrong=1), "r2": _cells(5, 0, 7, 7)})
    assert wrong["per_repeat"]["r1"]["status"] == "fail"
    assert h.verdict({"r1": _cells(5, 0, 7, 7)})["overall"] == "incomplete"


def _batch(pid, repeat, items, voided=False):
    return h.Batch(pid, {"repeat": repeat, "hub_arxiv_ids": []}, items, voided)


def test_a_quota_row_voids_the_repeat_and_keeps_it_out_of_the_metrics():
    assert h.is_voided([{"error": "quota: HTTP 429 from api.openalex.org"}], [])
    assert h.is_voided([], [{"class": "quota"}])
    assert not h.is_voided([{"error": "transport: HTTP 503"}], [{"class": "ok"}])
    hit = [item(a, s, [prop("2501.00001")]) for a in ("memory", "lookup/openalex") for s in ("new", "classic")]
    report = h.score_batches([_batch("p1", "r1", hit, voided=True), _batch("p2", "r2", hit)])
    assert report["voided"] == [{"parent_run_id": "p1", "repeat": "r1", "label": "voided"}]
    assert "r1" not in report["repeats"] and set(report["repeats"]["r2"]) == {"memory", "lookup/openalex"}
    assert report["verdict"]["per_repeat"]["r1"] == {"status": "missing"}
    assert report["verdict"]["overall"] != "lookup_only_propose_path"


def test_two_live_batches_of_one_repeat_and_arm_are_never_pooled():
    one = [item("memory", "new", [prop("2501.00001")])]
    with pytest.raises(ValueError, match="two non-voided"):
        h.score_batches([_batch("p1", "r1", one), _batch("p2", "r1", one)])


def test_agree_and_beyond_are_n_a_on_zero_picks():
    report = h.agree_beyond([
        {"run_id": "a", "shortlist": ["1", "2"], "operator_picks": []},
        {"run_id": "b", "shortlist": ["1", "2"], "operator_picks": ["1", "9"]},
        {"run_id": "c", "shortlist": ["1"], "operator_picks": ["1"], "aborted": True},
    ])
    assert report["runs"][0] == {"run_id": "a", "picks": 0, "agree": "n/a", "beyond": "n/a"}
    assert report["runs"][1]["agree"] == {"n": 1, "of": 2} and report["runs"][1]["beyond"] == {"n": 1, "of": 2}
    assert report["aborted_excluded"] == 1 and report["labels"] == ["anchored", "self-selected"]
    assert h.agree_beyond([])["pooled"] == {"picks": 0, "agree": "n/a", "beyond": "n/a"}


# --- arms, failover, credit check ----------------------------------------------------------------------


def test_arm_labels_carry_the_engine_and_lookup_arms_pin_it_with_failover_off(tmp_path):
    assert h.ARMS == ("memory", "lookup/openalex", "lookup/arxiv")
    assert h.SCHEDULE["r2"] == ("memory", "lookup/openalex")
    for arm in ("lookup/openalex", "lookup/arxiv"):
        s = h.arm_settings(arm, ENV, hub_path="hub.db", rate_card_path="pricing/2026-09-15.json",
                           checkpoint_path="c.db", process_max_usd=1.0)
        kw = h.lookup_kwargs(arm, s)
        assert arm.endswith(kw["lookup_engine"]) and s.lookup_engine == kw["lookup_engine"]
        assert kw["lookup_failover"] is False
        assert (s.lookup_rpd_openalex, s.lookup_rpd_arxiv, s.hub_role) == (100, 1000, "dev")
    mem = h.arm_settings("memory", ENV, hub_path="hub.db", rate_card_path="pricing/2026-09-15.json",
                         checkpoint_path="c.db", process_max_usd=1.0)
    assert h.lookup_kwargs("memory", mem) == {"paper_lookup": "off"}
    assert h.arm_config_version("memory", mem) != mem.config_version("consult")


class _Down503(h.CannedLookup):
    async def _get(self, host, path, params):
        if host == OPENALEX_HOST:
            raise LookupFailed("transport", f"HTTP 503 from {host}", host=host, status=503)
        return await super()._get(host, path, params)


def _executor(lookup=None) -> Executor:
    budget = TrajectoryBudget(max_steps=40, max_wall_s=60.0, max_tokens=100_000, max_usd=None)
    deep = h.DryRunProvider(authority_role="developer")
    return Executor(run_id="run-1", providers={"cheap": deep, "deep": deep},
                    ledger=BudgetLedger(budget, process=SpendCeiling(100.0)), lookup=lookup)


def _resolve_none():
    async def resolve(pid):
        return None
    return resolve


def test_no_row_of_a_pinned_arm_carries_the_failover_flag():
    client = _Down503(engine="openalex", limiters={}, results_per_query=10, user_agent="t", timeout_s=1.0,
                      failover=False)
    ex = _executor(client)
    row = rows()[0]
    record = asyncio.run(h.run_item(row, "lookup/openalex", ex, resolve=_resolve_none(), hub_ids=frozenset(),
                                    temperature=0.0, max_output_tokens=100, max_proposals=3, max_lookups=3))
    lookups = [s for s in ex.steps if s.tool == "paper.lookup"]
    assert lookups and all("failover" not in (s.args_json or "") for s in lookups)
    assert {s.upstream for s in lookups} == {OPENALEX_HOST}
    assert record["lookups"][0]["failed_by"] == "transport" and record["proposals"] == []
    assert h.cost([vars(s) for s in ex.steps], [])["failover_rows"] == 0
    kw = h.lookup_kwargs("lookup/openalex", h.arm_settings(
        "lookup/openalex", ENV, hub_path="hub.db", rate_card_path="pricing/2026-09-15.json", checkpoint_path="c.db",
        process_max_usd=1.0))
    built = build_lookup_client(engine=kw["lookup_engine"], rpd_openalex=kw["lookup_rpd_openalex"],
                                rpd_arxiv=kw["lookup_rpd_arxiv"], results_per_query=10, user_agent="t",
                                timeout_s=1.0, failover=kw["lookup_failover"])
    assert built.failover is False


def test_lookup_arm_over_canned_fixtures_resolves_every_pick_by_arxiv_id():
    ex = _executor(h.canned_lookup("arxiv", 10))
    seen = []

    async def resolve(pid):
        seen.append(pid)
        return "Sequence to Sequence Learning with Neural Networks"

    record = asyncio.run(h.run_item(rows()[14], "lookup/arxiv", ex, resolve=resolve, hub_ids=frozenset(),
                                    temperature=0.0, max_output_tokens=100, max_proposals=3, max_lookups=3))
    assert [p["arxiv_id"] for p in record["proposals"]] == ["1409.3215"] == seen
    assert record["proposals"][0]["issued"] is True and record["proposals"][0]["resolves"] is True
    assert {s.upstream for s in ex.steps if s.tool == "paper.lookup"} == {ARXIV_HOST}


def test_memory_arm_makes_no_lookup_and_resolves_after_the_run():
    ex = _executor()
    record = asyncio.run(h.run_item(rows()[14], "memory", ex, resolve=_resolve_none(), hub_ids=frozenset(),
                                    temperature=0.0, max_output_tokens=100, max_proposals=3, max_lookups=3))
    assert not [s for s in ex.steps if s.tool == "paper.lookup"]
    assert record["proposals"][0]["arxiv_id"] == "1706.03762" and record["proposals"][0]["resolves"] is False
    assert record["proposals"][0]["issued"] is False


def _headers(remaining):
    m = Message()
    if remaining is not None:
        m["X-RateLimit-Remaining"] = str(remaining)
    return m


@pytest.mark.parametrize(("remaining", "threshold", "ok"), [(929, 930, False), (930, 930, True), (949, 950, False),
                                                           (1000, 950, True), (None, 30, False)])
def test_credit_check_refuses_below_the_threshold(remaining, threshold, ok):
    calls = []

    def read(request, timeout):
        calls.append(request.full_url)
        return _headers(remaining), b"{}"

    if ok:
        record = h.credit_check(threshold=threshold, user_agent="t", read=read)
        assert record["remaining"] == remaining and record["threshold"] == threshold
    else:
        with pytest.raises(ValueError, match="credit check"):
            h.credit_check(threshold=threshold, user_agent="t", read=read)
    assert calls == [f"https://{OPENALEX_HOST}/works/doi:10.48550/arXiv.{h.CREDIT_CHECK_ID}"]


# --- batch, score, dry run (temp dev hub, no network) --------------------------------------------------


def test_run_batch_halts_on_quota_and_resume_skips_done_items():
    plan = h.planned(rows()[:2], ["memory", "lookup/openalex"])
    calls, log = [], []

    async def run_one(row, arm):
        calls.append((row["id"], arm))
        return {"qid": row["id"], "arm": arm, "class": "quota" if (row["id"], arm) == ("n0", "lookup/openalex") else "ok"}

    halted = asyncio.run(h.run_batch(plan, run_one=run_one, log=log.append, prior=[]))
    assert "voided" in halted and calls == [("n0", "memory"), ("n0", "lookup/openalex")]
    calls.clear()
    assert asyncio.run(h.run_batch(plan, run_one=run_one, log=log.append,
                                   prior=[{"qid": "n0", "arm": "memory", "class": "ok"}])) is not None
    assert calls[0] == ("n0", "lookup/openalex")


def _step(run_id, seq, **kw):
    base = {"run_id": run_id, "seq": seq, "node": "discover", "tool": "paper.lookup", "args_hash": "h",
            "decision": "allow", "decide_version": "p3.3", "checks_applied": "capability", "usd_actual": 0.0,
            "usd_notional": 0.0, "upstream": OPENALEX_HOST, "args_json": '{"query": "x"}'}
    return RunStep(**(base | kw))


def _db_batch(tmp_path, set_version, rules_sha, *, error=None):
    hub = tmp_path / "hub.db"
    conn = open_hub(hub, busy_timeout_ms=5000, role="dev")
    stamps = {"set_version": set_version, "rules_file_sha256": rules_sha, "repeat": "r1",
              "arms": ["lookup/openalex"], "hub_arxiv_ids": [], "prompt_set_version": "p", "rate_card": "c",
              "code_rev": "abc"}
    parent = h.open_batch_run(conn, stamps=stamps, code_rev="abc")
    start_run(conn, run_id="i1", kind="consult", target="p9a:n0", config_version="c", prompt_set_version="p",
              code_rev="abc", eval_arm="lookup/openalex", parent_run_id=parent)
    steps = [_step("i1", 0, error=error)]
    append_steps(conn, steps)
    rec = item("lookup/openalex", "new", [prop("2501.00001")]) | {"item_id": "n0"}
    rec.pop("steps")
    finish_run(conn, "i1", status="completed", totals=totals_from_steps(steps), partial=False,
               output_json=json.dumps(rec))
    conn.close()
    out = tmp_path / "b1"
    out.mkdir()
    (out / "parent.json").write_text(json.dumps({"parent_run_id": parent}))
    cls = "quota" if error else "ok"
    (out / "attempts.jsonl").write_text(json.dumps({"qid": "n0", "arm": "lookup/openalex", "run_id": "i1",
                                                    "class": cls}) + "\n")
    return hub, out


def test_score_refuses_a_set_whose_sha_moved_since_the_batch(tmp_path):
    set_path, rules = write_set(tmp_path / "set.json"), tmp_path / "rules.md"
    rules.write_text("rules")
    hub, out = _db_batch(tmp_path, "0" * 16, h.snapshot_hash(rules))
    argv = ["score", "--hub", str(hub), "--set", str(set_path), "--rules", str(rules), "--batch", str(out),
            "--out", str(tmp_path / "r.json")]
    assert h.main(argv) == 2
    assert not (tmp_path / "r.json").exists()


def test_score_labels_a_quota_batch_voided_from_its_rows(tmp_path):
    set_path, rules = write_set(tmp_path / "set.json"), tmp_path / "rules.md"
    rules.write_text("rules")
    hub, out = _db_batch(tmp_path, h.load_set(set_path).set_version, h.snapshot_hash(rules),
                         error="quota: HTTP 429 from api.openalex.org")
    report_path = tmp_path / "r.json"
    assert h.main(["score", "--hub", str(hub), "--set", str(set_path), "--rules", str(rules), "--batch", str(out),
                   "--out", str(report_path)]) == 0
    report = json.loads(report_path.read_text())
    assert report["voided"][0]["label"] == "voided" and report["repeats"] == {}
    assert report["batches"][0]["voided"] is True and report["non_matching_lookup_proposals"] == []


def test_dry_run_plans_every_item_over_fakes_and_both_fixture_sets(tmp_path):
    hub = tmp_path / "dev" / "hub.db"
    hub.parent.mkdir()
    open_hub(hub, busy_timeout_ms=5000, role="dev").close()
    env = tmp_path / "env.sh"
    env.write_text("".join(f"export {k}='{v}'\n" for k, v in ENV.items()))
    set_path, rules = write_set(tmp_path / "set.json"), tmp_path / "rules.md"
    rules.write_text("rules")
    out = tmp_path / "out"
    argv = ["run", "--set", str(set_path), "--rules", str(rules), "--hub", str(hub), "--env", str(env),
            "--rate-card", "pricing/2026-09-15.json", "--out", str(out), "--repeat", "r1", "--arms", *h.ARMS,
            "--dry-run"]
    assert h.main(argv) == 0
    dry = json.loads((out / "dry-run.json").read_text())
    assert len(dry["planned"]) == 90 and dry["schedule_item_runs"]["total"] == 150
    assert dry["lookup_upstreams"] == sorted([ARXIV_HOST, OPENALEX_HOST])
    assert dry["process_max_usd_recommended"] == pytest.approx(1.25 * dry["estimate"]["usd"], abs=1e-6)
    assert dry["stamps"]["decide_version"] == "p3.3" and dry["stamps"]["set_version"]
    assert set(dry["stamps"]["eval_arm_config"]) == set(h.ARMS)
    assert dry["classes"] == {"ok": 90}
    assert not (out / "parent.json").exists()


def test_live_run_refuses_without_ceiling_or_credit_threshold(tmp_path):
    hub = tmp_path / "hub.db"
    open_hub(hub, busy_timeout_ms=5000, role="dev").close()
    set_path, rules = write_set(tmp_path / "set.json"), tmp_path / "rules.md"
    rules.write_text("rules")
    base = ["run", "--set", str(set_path), "--rules", str(rules), "--hub", str(hub), "--env", "x", "--rate-card",
            "x", "--out", str(tmp_path / "o"), "--repeat", "r1", "--arms", "lookup/openalex"]
    assert h.main(base) == 2
    assert h.main([*base, "--process-max-usd", "0.2"]) == 2
    r2_arxiv = [*base[:-1], "lookup/arxiv"]
    r2_arxiv[r2_arxiv.index("r1")] = "r2"
    assert h.main(r2_arxiv) == 2


def test_option_b_lookup_counts_only_unresolved_ids_and_lists_title_disagreements():
    """Operator ruling 2026-10-02 (B): a resolving lookup pick with a vendor title variant is not
    wrong_fetchable, but is listed; the memory arm keeps the full P3-F8 definition."""
    item = {"qid": "new-01", "acceptable_ids": ["2501.07458"], "duplicate_ids": [], "proposals": [
        {"arxiv_id": "2501.07458", "resolves": True, "title": "A published journal title", "resolved_title": "The arXiv preprint title differs"},
        {"arxiv_id": "2501.99999", "resolves": False, "title": "x", "resolved_title": None},
    ]}
    lk = h.cell([item], set(), lookup=True)
    mem = h.cell([item], set(), lookup=False)
    assert lk["wrong_fetchable"] == {"n": 1, "of": 2}
    assert mem["wrong_fetchable"] == {"n": 2, "of": 2}
    assert [d["arxiv_id"] for d in lk["title_disagreements"]] == ["2501.07458"]
    assert mem["title_disagreements"] == []


class _Throttled:
    """`by_id` that 429s `fails` times, then answers."""

    def __init__(self, fails: int) -> None:
        self.fails, self.calls = fails, 0

    async def by_id(self, pid):
        self.calls += 1
        if self.calls <= self.fails:
            raise LookupFailed("quota", "HTTP 429 from export.arxiv.org", host="export.arxiv.org", status=429,
                               retry_after=45.0)
        return type("C", (), {"title": "T"})()


def test_resolver_retries_an_arxiv_429_then_resolves():
    waits: list[float] = []

    async def sleep(s):
        waits.append(s)

    resolve, made = h.make_resolver(_Throttled(2), sleep=sleep)
    assert asyncio.run(resolve("2501.00001")) == "T"
    assert waits == [45.0, 45.0] and made["by_id"] == 3 and made["retry_quota"] == 2


def test_resolver_raises_quota_once_the_backoff_is_spent():
    async def sleep(s):
        pass

    resolve, _ = h.make_resolver(_Throttled(9), sleep=sleep)
    with pytest.raises(LookupFailed, match="^quota"):
        asyncio.run(resolve("2501.00001"))


def test_resolver_retries_an_arxiv_timeout():
    class TimesOut(_Throttled):
        async def by_id(self, pid):
            self.calls += 1
            if self.calls == 1:
                raise LookupFailed("transport", "export.arxiv.org unreachable: TimeoutError", host="export.arxiv.org")
            return type("C", (), {"title": "T"})()

    async def sleep(s):
        pass

    resolve, made = h.make_resolver(TimesOut(0), sleep=sleep)
    assert asyncio.run(resolve("2501.00001")) == "T" and made["retry_transport"] == 1
