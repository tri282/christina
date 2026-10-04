"""P2 B1 offline tests: the granular hub reads, the executor's granular dispatch, decide() step 2/3
end to end, canonical args_hash, and the static shape of every `src/mcp/` tool body."""

from __future__ import annotations

import ast
import asyncio
import dataclasses
import inspect
import json
from pathlib import Path

import pytest

from src.hub.db import open_hub
from src.hub.models import FindingInput
from src.hub.read import get_claim_detail, get_digest, get_paper_detail, get_span_detail
from src.hub.runs import append_steps, start_run
from src.hub.write import persist, replace_findings
from src.mcp import server as mcp_server
from src.mcp.models import GRANULAR_SCHEMAS
from src.mediation.budget import BudgetLedger, SpendCeiling, TrajectoryBudget
from src.mediation.executor import (
    CAPABILITIES,
    DEFAULT_SCHEMAS,
    CallFailed,
    Denied,
    Executor,
)
from test.test_write import hold, ingest_run, record

BUSY_TIMEOUT_MS = 5_000
BUDGET = TrajectoryBudget(max_steps=0, max_wall_s=0.0, max_tokens=0, max_usd=0.0)


@pytest.fixture
def hub(tmp_path):
    conn = open_hub(tmp_path / "hub.db", busy_timeout_ms=BUSY_TIMEOUT_MS, role="dev")
    paper_id = persist(conn, record(), run_id=ingest_run(conn))
    start_run(
        conn, run_id="r1", kind="ingest", target="x.pdf",
        config_version="c1", prompt_set_version="p1", code_rev="abc",
    )
    claim_id = conn.execute("SELECT id FROM claim WHERE paper_id = ?", (paper_id,)).fetchone()["id"]
    span_id = conn.execute("SELECT span_id FROM claim WHERE id = ?", (claim_id,)).fetchone()["span_id"]
    replace_findings(
        conn, paper_id, "r1", [claim_id],
        [FindingInput(
            text="Attention suffices.", kind="verbatim", role="result", rules_version="cr5",
            claim_indices=[0], canonical_claim_index=0, title="Finding",
        )],
    )
    conn.execute(
        "INSERT INTO suspect_span (span_id, run_id, rule, matched_text, severity, created_at) "
        "VALUES (?, 'r1', 'exfiltration', 'x', 'low', '2026-09-24T00:00:00Z')", (span_id,),
    )
    conn.commit()
    yield conn, paper_id, claim_id, span_id
    conn.close()


def executor(conn) -> Executor:
    return Executor(
        run_id="s1", providers={}, ledger=BudgetLedger(BUDGET, process=SpendCeiling(100.0)),
        schemas=dict(DEFAULT_SCHEMAS) | dict(GRANULAR_SCHEMAS), hub_conn=conn,
    )


def call(ex, tool, **args):
    return asyncio.run(ex.call("mcp.granular", tool, args))


# --- hub read functions ------------------------------------------------------

def test_get_span_detail_carries_suspect(hub):
    conn, _, _, span_id = hub
    detail = get_span_detail(conn, span_id)
    assert detail is not None and detail.suspect is True


def test_get_claim_detail_carries_its_finding_id(hub):
    conn, _, claim_id, _ = hub
    detail = get_claim_detail(conn, claim_id)
    assert detail is not None and detail.finding_id is not None


def test_get_paper_detail_carries_its_methods(hub):
    conn, paper_id, _, _ = hub
    detail = get_paper_detail(conn, paper_id)
    assert detail is not None
    assert detail.method_count == 1
    assert len(detail.methods) == 1


def test_get_digest_returns_the_finding_with_its_support(hub):
    conn, paper_id, claim_id, _ = hub
    findings = get_digest(conn, paper_id)
    assert len(findings) == 1
    assert findings[0].canonical_claim_id == claim_id
    assert [s.claim_id for s in findings[0].support] == [claim_id]
    row = conn.execute("SELECT text, kind FROM claim WHERE id = ?", (claim_id,)).fetchone()
    assert (findings[0].support[0].text, findings[0].support[0].kind) == (row["text"], row["kind"])  # R4 (D202)


# --- executor: step 1/2/3 end to end, through the real dispatch --------------

def test_search_hub_returns_at_most_retriever_limit_hits(hub):
    conn, _, _, _ = hub
    assert len(call(executor(conn), "search_hub", query="attention")["hits"]) > 1
    limited = executor(conn)
    limited.retriever_limit = 1
    assert len(call(limited, "search_hub", query="attention")["hits"]) == 1


def test_step_1_denies_a_tool_outside_the_node(hub):
    conn, _, _, _ = hub
    ex = executor(conn)
    with pytest.raises(Denied) as excinfo:
        call(ex, "model.complete:deep", messages=[], max_output_tokens=1, temperature=0.0)
    assert excinfo.value.decision.decision == "deny:capability"


def test_step_2_denies_a_malformed_argument_as_a_row_not_an_exception_crash(hub):
    conn, *_ = hub
    ex = executor(conn)
    with pytest.raises(Denied) as excinfo:
        call(ex, "get_span", id="not an int")
    assert excinfo.value.decision.decision.startswith("deny:schema")
    assert ex.steps[-1].decision.startswith("deny:schema")


def test_step_3_denies_an_unissued_id_then_allows_it_once_search_issues_it(hub):
    conn, _, _, span_id = hub
    ex = executor(conn)
    with pytest.raises(Denied) as excinfo:
        call(ex, "get_span", id=span_id)
    assert excinfo.value.decision.decision == "deny:identity"

    call(ex, "search_hub", query="Attention")
    assert span_id in ex.issued_ids.get("span", set())
    result = call(ex, "get_span", id=span_id)
    assert result["id"] == span_id


def test_an_unknown_id_is_not_found_with_a_row_not_a_crash(hub):
    conn, *_ = hub
    ex = executor(conn)
    call(ex, "search_hub", query="Attention")  # issues nothing for id 9999
    ex.issued_ids.setdefault("span", set()).add(9999)  # simulate a stale issued id
    with pytest.raises(CallFailed, match="not_found"):
        call(ex, "get_span", id=9999)
    assert ex.steps[-1].error == "not_found"


def test_every_granular_exit_writes_exactly_one_row(hub):
    conn, paper_id, claim_id, span_id = hub
    ex = executor(conn)
    call(ex, "search_hub", query="Attention")
    call(ex, "get_paper", id=paper_id)
    call(ex, "get_digest", paper_id=paper_id)
    call(ex, "get_claim", id=claim_id)
    call(ex, "get_span", id=span_id)
    assert len(ex.steps) == 5
    assert all(s.node == "mcp.granular" for s in ex.steps)


def test_args_hash_is_canonical_and_distinguishes_ids(hub):
    conn, paper_id, *_ = hub
    ex = executor(conn)
    ex.issued_ids["paper"] = {paper_id, 9999}  # seed a second (nonexistent) id past step 3
    call(ex, "search_hub", query="x")
    call(ex, "get_paper", id=paper_id)
    with pytest.raises(CallFailed):
        call(ex, "get_paper", id=9999)
    hashes = {s.args_hash for s in ex.steps}
    assert len(hashes) == 3  # every distinct call hashes distinctly


def test_capabilities_only_hold_read(hub):
    """D4: no MODEL:* capability on mcp.granular."""
    assert not any(t.startswith("model.complete") for t in CAPABILITIES["mcp.granular"])


# --- static shape of every src/mcp/ tool body (schedule C2) -------------------

def test_every_granular_tool_has_a_registered_schema():
    for tool in CAPABILITIES["mcp.granular"]:
        assert tool in GRANULAR_SCHEMAS


def test_on_call_tool_body_is_one_executor_call_plus_error_mapping():
    """A tool body is argument validation plus one executor call and error mapping (§II.2); grep
    for control flow beyond the two except branches already read into `server.py`."""
    source = inspect.getsource(mcp_server.build_server)
    tree = ast.parse(source)
    for_and_while = [n for n in ast.walk(tree) if isinstance(n, ast.For | ast.While)]
    assert for_and_while == []
    executor_calls = source.count(".call(")
    assert executor_calls == 1


def test_import_boundary_mcp_reaches_the_spine_only_through_the_executor():
    """Granular reads and every model/tool call still route only through the executor. `ask_hub`'s
    handler (`src/mcp/consult.py`, bound to `Executor.consult_handler`, D106) is the one exception:
    it opens and closes its own `kind='consult'` run, so `src/mcp/` gains a narrow, explicit
    trace-write path (`src.hub.runs`, `src.hub.models`) - the same functions `src/cli.py` already
    calls directly for `ingest`/`serve`. `src.hub.write` (the spine) stays forbidden here, and
    `test_import_boundaries.py` asserts that globally. The one read is the hub's own arXiv id set,
    read once before a consult's graph is built (D195, 9l step 4)."""
    allowed_hub_imports = {"src.hub.runs", "src.hub.models"}
    allowed_reads = {"AliasError", "hub_arxiv_ids"}
    for path in Path("src/mcp").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("src.hub"):
                if node.module == "src.hub.read" and path.name == "consult.py":
                    assert {a.name for a in node.names} <= allowed_reads, f"{path} imports {node.module}"
                    continue
                assert node.module in allowed_hub_imports, f"{path} imports {node.module}"


def test_every_result_row_carrying_a_span_carries_suspect():
    """§V.3: arm B sees the label arm A does, on every row that references a span."""
    import src.hub.models as hub_models

    for cls in vars(hub_models).values():
        if dataclasses.is_dataclass(cls) and cls.__name__.endswith(("Detail", "Claim")) and cls is not hub_models.Claim:
            names = {f.name for f in dataclasses.fields(cls)}
            if "span_id" in names or cls.__name__ == "SpanDetail":
                assert "suspect" in names, cls.__name__


def test_import_boundary_mediation_does_not_import_mcp():
    for path in Path("src/mediation").rglob("*.py"):
        assert "src.mcp" not in path.read_text(encoding="utf-8"), f"{path} imports src.mcp"


def _more_papers(conn, n: int) -> list[int]:
    return [persist(conn, record(sha256=f"{i:064x}", claim_text=f"Beam search on attention, run {i}."), run_id=ingest_run(conn)) for i in range(n)]


def test_list_papers_pages_to_exhaustion_and_issues_what_it_returns(hub):
    conn, paper_id, _, _ = hub
    ids = [paper_id, *_more_papers(conn, 4)]
    ex = executor(conn)
    ex.retriever_limit = 2
    seen: list[int] = []
    result = call(ex, "list_papers")
    while True:
        seen += [p["paper"]["id"] for p in result["papers"]]
        assert ex.issued_ids["paper"] == set(seen)
        if result["next_after_id"] is None:
            break
        result = call(ex, "list_papers", after_id=result["next_after_id"])
    assert seen == sorted(ids)


def test_list_papers_carries_problems_and_filters_by_query(hub):
    conn, paper_id, _, _ = hub
    other = _more_papers(conn, 1)[0]
    conn.execute("UPDATE finding SET role = 'problem', title = 'Recurrence is slow' WHERE paper_id = ?", (paper_id,))
    ex = executor(conn)
    everything = call(ex, "list_papers")["papers"]
    assert everything[0]["problems"] == ["Recurrence is slow"]
    beam = call(ex, "list_papers", query="beam")["papers"]
    assert [p["paper"]["id"] for p in beam] == [other] and beam[0]["matches"]
    assert len(everything) == 2 and all(p["matches"] is None for p in everything)
    assert all(isinstance(p["problems"], list) for p in everything)
    assert call(ex, "list_papers", query="zzzunmatched")["papers"] == []


def test_list_papers_denies_an_unissued_cursor(hub):
    conn, *_ = hub
    with pytest.raises(Denied) as excinfo:
        call(executor(conn), "list_papers", after_id=12345)
    assert excinfo.value.decision.decision == "deny:identity"


def test_search_hub_filters_to_one_issued_paper(hub):
    conn, paper_id, _, _ = hub
    other = _more_papers(conn, 1)[0]
    ex = executor(conn)
    unfiltered = {h["paper_id"] for h in call(ex, "search_hub", query="attention")["hits"]}
    assert unfiltered == {paper_id, other}
    hits = call(ex, "search_hub", query="attention", paper_id=other)["hits"]
    assert hits and {h["paper_id"] for h in hits} == {other}


def test_hub_status_writes_no_row_allowed_or_denied(hub):
    conn, *_ = hub
    ex = executor(conn)
    ex.status_probe = lambda: {"hub_readable": True}
    assert call(ex, "hub_status") == {"hub_readable": True}
    with pytest.raises(Denied):
        call(ex, "hub_status", extra=1)
    assert ex.steps == []


# --- D160: args_json / result_refs on granular rows --------------------------

def test_search_hub_allow_row_carries_args_json_and_result_refs(hub):
    conn, *_ = hub
    ex = executor(conn)
    call(ex, "search_hub", query="attention")
    row = ex.steps[-1]
    assert row.decision == "allow"
    assert row.args_json == '{"query":"attention"}'
    refs = json.loads(row.result_refs)
    assert refs and all(":" in r for r in refs)


def test_get_span_deny_row_has_no_args_json(hub):
    conn, *_ = hub
    ex = executor(conn)
    with pytest.raises(Denied):
        call(ex, "get_span", id="not an int")
    row = ex.steps[-1]
    assert row.decision.startswith("deny:schema")
    assert row.args_json is None
    assert row.result_refs is None


def test_get_span_allow_row_has_args_json_but_no_result_refs(hub):
    conn, _, _, span_id = hub
    ex = executor(conn)
    call(ex, "search_hub", query="attention")  # issues the span id
    call(ex, "get_span", id=span_id)
    row = ex.steps[-1]
    assert row.tool == "get_span"
    assert row.args_json == f'{{"id":{span_id}}}'
    assert row.result_refs is None


def test_search_hub_query_over_1000_chars_is_deny_schema(hub):
    conn, *_ = hub
    ex = executor(conn)
    with pytest.raises(Denied) as excinfo:
        call(ex, "search_hub", query="x" * 1001)
    assert excinfo.value.decision.decision.startswith("deny:schema")
    assert ex.steps[-1].args_json is None


def test_search_hub_query_at_1000_chars_is_allowed(hub):
    conn, *_ = hub
    ex = executor(conn)
    call(ex, "search_hub", query="x" * 1000)
    assert ex.steps[-1].decision == "allow"


def test_an_allow_memo_row_carries_args_json(hub):
    """R10 / D160: `allow:memo` rows of a granular tool carry `args_json` like `allow` rows."""
    conn, *_ = hub
    ex = executor(conn)
    ex.loop_n = 3
    for _ in range(2):
        asyncio.run(ex.call("worker", "search_hub", {"query": "attention"}, worker_idx=0))
    assert [s.decision for s in ex.steps] == ["allow", "allow:memo"]
    assert ex.steps[1].args_json == '{"query":"attention"}'


def test_args_hash_is_the_sha256_prefix_of_args_json_on_every_persisted_row(hub):
    """V1 / D160: `sha256(args_json)[:16] == args_hash` on every non-null row, read back from the hub."""
    import hashlib

    conn, paper_id, claim_id, span_id = hub
    start_run(conn, run_id="s1", kind="session", target="mcp.stdio", config_version="c",
              prompt_set_version="n/a", code_rev="abc")
    ex = executor(conn)
    ex.loop_n = 3
    ex.on_step = lambda row: append_steps(conn, [row])
    call(ex, "search_hub", query="attention", kind="claim")
    call(ex, "search_hub", query="attention é \u2014 \"quoted\"")
    call(ex, "list_papers", query="attention")
    call(ex, "get_paper", id=paper_id)
    call(ex, "get_claim", id=claim_id)
    call(ex, "get_span", id=span_id)
    call(ex, "get_digest", paper_id=paper_id)
    for _ in range(2):
        asyncio.run(ex.call("worker", "get_span", {"id": span_id}, worker_idx=0))
    with pytest.raises(Denied):
        call(ex, "get_span", id=10**9)
    rows = conn.execute("SELECT args_json, args_hash, decision FROM run_step WHERE run_id = 's1'").fetchall()
    with_json = [r for r in rows if r["args_json"] is not None]
    assert {r["decision"] for r in with_json} == {"allow", "allow:memo"}
    assert len(with_json) == 9
    for r in with_json:
        assert hashlib.sha256(r["args_json"].encode("utf-8")).hexdigest()[:16] == r["args_hash"]
    assert all(r["args_json"] is None for r in rows if r["decision"].startswith("deny"))


@pytest.mark.parametrize(("decision", "visible"), [(None, False), ("release", True), ("drop", False)])
def test_a_held_paper_is_absent_from_search_and_list_and_its_ids_are_never_issued(hub, decision, visible):
    """D187/F12: search and list exclude the paper, so no id of it is issued and decide() step 3
    refuses a direct read."""
    conn, *_ = hub
    held = _more_papers(conn, 1)[0]
    hold(conn, held, decision)
    ex = executor(conn)
    searched = {h["paper_id"] for h in call(ex, "search_hub", query="beam")["hits"]}
    listed = {p["paper"]["id"] for p in call(ex, "list_papers")["papers"]}
    assert (held in searched) is visible and (held in listed) is visible
    if not visible:
        assert held not in ex.issued_ids.get("paper", set())
        with pytest.raises(Denied) as excinfo:
            call(ex, "get_paper", id=held)
        assert excinfo.value.decision.decision == "deny:identity"
