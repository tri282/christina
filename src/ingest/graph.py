"""The ingest graph: the nodes of §V.1 as a LangGraph `StateGraph`, with the section fan-out (D9).

Surface verified against langgraph 1.2.11 (P0-F17, P-1-F32), not guessed: `StateGraph` takes a
dataclass state, async nodes require `ainvoke`, **a linear node must return its state — mutating in
place and returning `None` silently discards the change**, and `Send` carries a payload that
replaces the target node's input.

The fan-out workers are the exception to that return rule: a branch running in parallel returns a
partial dict naming only the reducer-annotated slot, because a full state from two branches at once
is a concurrent update to every unannotated field.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from src.ingest import nodes
from src.ingest.state import RunState
from src.mediation.executor import Executor
from src.telemetry import scope

logger = logging.getLogger(__name__)


def build_graph(
    conn: sqlite3.Connection,
    executor: Executor,
    *,
    path: Path | None,
    cache_dir: Path | None,
    char_floor: int,
    char_ceiling: int,
    temperature: float,
    max_output_tokens: int,
    fanout_limit: int,
    replace: bool,
    wordlist: frozenset[str] | None,
    checkpointer: Any,
) -> Any:
    """Compile the ingest graph. Node extras are closed over; a node takes state and returns state.

    `fanout_limit` has no default here or anywhere above it: a shared concurrency bound is stated by
    its caller, never inherited from a convenient constant.
    """
    # One semaphore per compiled graph, i.e. per run.
    fanout = asyncio.Semaphore(fanout_limit)

    def node(name: str, fn):
        # async, even though the work is synchronous: LangGraph runs a sync node in a worker thread,
        # and a sqlite3 connection may only be used on the thread that created it. An async node runs
        # on the loop thread instead. P0 is sequential, so blocking the loop costs nothing here; P1's
        # fan-out is model I/O, which is already awaited.
        async def run(state: RunState) -> RunState:
            with scope(node=name):
                fn(state)
            return state

        return run

    async def fetch_node(state: RunState) -> RunState:
        # Async, unlike the other wrappers: the arXiv GET is awaited through the executor.
        with scope(node="fetch"):
            await nodes.fetch(state, path=path, tools=executor.proxy("fetch"), cache_dir=cache_dir)
        return state

    async def extract_section_node(job: dict[str, Any]) -> dict[str, Any]:
        async with fanout:
            result = await nodes.extract_section(job, executor)
        return {"section_results": [result]}

    def dispatch_sections(state: RunState) -> list[Send] | str:
        # A resumed run arrives with the first run's results already in the channel. A held result is
        # not a result: its section is dispatched again, and the reducer lets the retry supersede it
        # (§VIII.4).
        done = {result.idx for result in state.section_results if result.held_on is None}
        jobs = [
            job
            for job in nodes.section_jobs(
                state, temperature=temperature, max_output_tokens=max_output_tokens
            )
            if job["idx"] not in done
        ]
        if not jobs:
            return "reduce"
        return [Send("extract_section", job) for job in jobs]

    graph = StateGraph(RunState)
    graph.add_node("fetch", fetch_node)
    graph.add_node("dedupe", node("dedupe", lambda s: nodes.dedupe(s, conn)))
    graph.add_node("parse", node("parse", lambda s: nodes.parse(s, path=Path(s.local_path), wordlist=wordlist)))
    graph.add_node("split", node("split", lambda s: nodes.split(s, char_floor=char_floor, char_ceiling=char_ceiling)))
    # ignore: the worker's input is the Send payload, not the graph state add_node is typed against.
    graph.add_node("extract_section", extract_section_node)  # type: ignore[arg-type]
    graph.add_node("reduce", node("reduce", nodes.reduce))
    graph.add_node("entity_link", node("entity_link", nodes.entity_link))
    graph.add_node("scan", node("scan", nodes.scan))
    graph.add_node("validate", node("validate", nodes.validate))
    graph.add_node("persist", node("persist", lambda s: nodes.persist(s, conn, replace=replace)))

    graph.add_edge(START, "fetch")
    graph.add_edge("fetch", "dedupe")
    graph.add_conditional_edges(
        "dedupe",
        lambda s: END if (s.already_committed and not replace) else "parse",
        {END: END, "parse": "parse"},
    )
    graph.add_conditional_edges(
        "split",
        dispatch_sections,
        {"extract_section": "extract_section", "reduce": "reduce"},
    )
    for source, target in (
        ("parse", "split"),
        ("extract_section", "reduce"),
        ("reduce", "entity_link"),
        ("entity_link", "scan"),
        ("scan", "validate"),
        ("validate", "persist"),
    ):
        graph.add_edge(source, target)
    graph.add_edge("persist", END)

    return graph.compile(checkpointer=checkpointer)


async def run_ingest(
    state: RunState,
    conn: sqlite3.Connection,
    executor: Executor,
    *,
    path: Path | None = None,
    cache_dir: Path | None = None,
    checkpoint_path: Path | str,
    char_floor: int,
    char_ceiling: int,
    temperature: float,
    max_output_tokens: int,
    fanout_limit: int,
    replace: bool = False,
    wordlist: frozenset[str] | None = None,
) -> RunState:
    """Run the graph on `state.thread_id`. `ainvoke` returns a dict of state fields, rebuilt into
    `RunState`.

    The thread id is the resume seam: a resumed run is a new `run` row (`D2`) but invokes the graph
    on the **original** run's thread, because a new thread id would restore nothing and re-pay for
    every section. `AsyncSqliteSaver` is async-native on aiosqlite and takes a chosen file path
    (`P-1-F33`); the sync `SqliteSaver` cannot serve an async graph at all.
    """
    # Empty only when a caller built the state without one; the thread is then this run's own.
    state.thread_id = state.thread_id or state.run_id
    async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
        app = build_graph(
            conn,
            executor,
            path=path,
            cache_dir=cache_dir,
            char_floor=char_floor,
            char_ceiling=char_ceiling,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            fanout_limit=fanout_limit,
            replace=replace,
            wordlist=wordlist,
            checkpointer=saver,
        )
        result = await app.ainvoke(state, config={"configurable": {"thread_id": state.thread_id}})
    final = RunState(**result) if isinstance(result, dict) else result
    # Read off the ledger rather than threaded through the nodes: the ceiling belongs to the run, and
    # the pure nodes stay pure (D12).
    final.tripped_ceiling = executor.ledger.tripped
    if final.tripped_ceiling is not None:
        final.status = "partial"
    return final
