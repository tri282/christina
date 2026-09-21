"""The ingest graph: the eleven nodes of §V.1 as a LangGraph `StateGraph` with linear edges (D28).

Sequential is not not-a-graph. P1 replaces the edges with dynamic dispatch instead of rewriting
eleven node signatures, which is the whole reason the graph exists at P0.

Surface verified against langgraph 1.2.11 (P0-F17), not guessed: `StateGraph` takes a dataclass
state, async nodes require `ainvoke`, and **a node must return its state — mutating in place and
returning `None` silently discards the change.** Every node here returns `RunState`.

One conditional edge, not a fan-out: `dedupe` routes to `END` when the paper is already committed,
which §VIII.3 requires. D28 forbids dynamic dispatch at P0, not a static two-way branch.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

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
    replace: bool,
    wordlist: frozenset[str] | None,
) -> Any:
    """Compile the ingest graph. Node extras are closed over; a node takes state and returns state."""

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

    async def extract_node(state: RunState) -> RunState:
        await nodes.extract_and_summarize(
            state, executor, temperature=temperature, max_output_tokens=max_output_tokens
        )
        return state

    graph = StateGraph(RunState)
    graph.add_node("fetch", fetch_node)
    graph.add_node("dedupe", node("dedupe", lambda s: nodes.dedupe(s, conn)))
    graph.add_node("parse", node("parse", lambda s: nodes.parse(s, path=Path(s.local_path), wordlist=wordlist)))
    graph.add_node("split", node("split", lambda s: nodes.split(s, char_floor=char_floor, char_ceiling=char_ceiling)))
    graph.add_node("extract", extract_node)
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
    for source, target in (
        ("parse", "split"),
        ("split", "extract"),
        ("extract", "reduce"),
        ("reduce", "entity_link"),
        ("entity_link", "scan"),
        ("scan", "validate"),
        ("validate", "persist"),
    ):
        graph.add_edge(source, target)
    graph.add_edge("persist", END)

    return graph.compile()


async def run_ingest(
    state: RunState,
    conn: sqlite3.Connection,
    executor: Executor,
    *,
    path: Path | None = None,
    cache_dir: Path | None = None,
    char_floor: int,
    char_ceiling: int,
    temperature: float,
    max_output_tokens: int,
    replace: bool = False,
    wordlist: frozenset[str] | None = None,
) -> RunState:
    """Run the graph. `ainvoke` returns a dict of state fields, rebuilt into `RunState`."""
    app = build_graph(
        conn,
        executor,
        path=path,
        cache_dir=cache_dir,
        char_floor=char_floor,
        char_ceiling=char_ceiling,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        replace=replace,
        wordlist=wordlist,
    )
    result = await app.ainvoke(state)
    return RunState(**result) if isinstance(result, dict) else result
