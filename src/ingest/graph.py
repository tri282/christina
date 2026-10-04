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

#: The fan-out node. Named once because the resume decision below tests for it by name.
FANOUT_NODE = "extract_section"
#: The post-persist embed node (D217). A run checkpointed before it resumes into it alone.
EMBED_NODE = "embed"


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
    consolidate_max_output_tokens: int,
    look_at: float,
    hold_at: float,
    reasoning_effort: str | None = None,
    embed_model: str | None = None,
    embed_mode: str = "off",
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

    async def screen_node(state: RunState) -> RunState:
        with scope(node="screen"):
            await nodes.screen(state, executor, look_at=look_at, hold_at=hold_at, fanout=fanout)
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
                state, temperature=temperature, max_output_tokens=max_output_tokens,
                reasoning_effort=reasoning_effort,
            )
            if job["idx"] not in done
        ]
        if not jobs:
            return "reduce"
        return [Send(FANOUT_NODE, job) for job in jobs]

    async def consolidate_node(state: RunState) -> RunState:
        with scope(node="consolidate"):
            if state.skip_consolidate:
                executor.note("consolidate", "consolidate:skipped-by-flag")
                return state
            await nodes.consolidate(
                state, executor,
                max_output_tokens=consolidate_max_output_tokens, temperature=temperature,
                reasoning_effort=reasoning_effort,
            )
        return state

    async def embed_node(state: RunState) -> RunState:
        with scope(node="ingest.embed"):
            await nodes.embed(state, conn, executor, model=embed_model, mode=embed_mode)
        return state

    def dispatch_entry(state: RunState) -> str:
        # D47 option B: a consolidate-entry run skips fetch..validate entirely; RunState already
        # carries the persisted spine's claims (`nodes.load_consolidate_entry`).
        return "consolidate" if state.entry == "consolidate" else "fetch"

    graph = StateGraph(RunState)
    graph.add_node("fetch", fetch_node)
    graph.add_node("dedupe", node("dedupe", lambda s: nodes.dedupe(s, conn)))
    graph.add_node("parse", node("parse", lambda s: nodes.parse(s, path=Path(s.local_path), wordlist=wordlist)))
    graph.add_node("screen", screen_node)
    graph.add_node("split", node("split", lambda s: nodes.split(s, char_floor=char_floor, char_ceiling=char_ceiling)))
    # ignore: the worker's input is the Send payload, not the graph state add_node is typed against.
    graph.add_node(FANOUT_NODE, extract_section_node)  # type: ignore[arg-type]
    graph.add_node("reduce", node("reduce", nodes.reduce))
    graph.add_node("entity_link", node("entity_link", nodes.entity_link))
    graph.add_node("scan", node("scan", nodes.scan))
    graph.add_node("validate", node("validate", nodes.validate))
    graph.add_node("consolidate", consolidate_node)
    graph.add_node("persist", node("persist", lambda s: nodes.persist(s, conn, replace=replace)))

    graph.add_conditional_edges(
        START, dispatch_entry, {"consolidate": "consolidate", "fetch": "fetch"}
    )
    graph.add_edge("fetch", "dedupe")
    graph.add_conditional_edges(
        "dedupe",
        lambda s: END if (s.already_committed and not replace) else "parse",
        {END: END, "parse": "parse"},
    )
    graph.add_conditional_edges(
        "split",
        dispatch_sections,
        {FANOUT_NODE: FANOUT_NODE, "reduce": "reduce"},
    )
    for source, target in (
        ("parse", "screen"),
        ("screen", "split"),
        (FANOUT_NODE, "reduce"),
        ("reduce", "entity_link"),
        ("entity_link", "scan"),
        ("scan", "validate"),
        ("validate", "consolidate"),
        ("consolidate", "persist"),
    ):
        graph.add_edge(source, target)
    graph.add_node(EMBED_NODE, embed_node)
    graph.add_edge("persist", EMBED_NODE)
    graph.add_edge(EMBED_NODE, END)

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
    consolidate_max_output_tokens: int,
    look_at: float,
    hold_at: float,
    replace: bool = False,
    wordlist: frozenset[str] | None = None,
    reasoning_effort: str | None = None,
    embed_model: str | None = None,
    embed_mode: str = "off",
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
            consolidate_max_output_tokens=consolidate_max_output_tokens,
            look_at=look_at,
            hold_at=hold_at,
            reasoning_effort=reasoning_effort,
            embed_model=embed_model,
            embed_mode=embed_mode,
        )
        config = {"configurable": {"thread_id": state.thread_id}}
        # An **interrupted fan-out** is continued (`None`); every other thread is re-entered with the
        # input state; so is a thread checkpointed after `persist`, which re-entry from START would
        # end at `dedupe` without embedding (D217). A fan-out's completed workers live in the superstep's pending writes until it
        # finishes, and a re-entry starts a fresh superstep from START and throws them away, re-paying
        # for every section (`P1-F16`, measured live at a cost). Once the fan-out is past, re-entry is
        # the right move: it is what re-dispatches a held section (§VIII.4). The test is which node is
        # pending, not whether results exist — `aget_state` already applies the pending writes, so a
        # results check cannot tell a finished fan-out from an interrupted one.
        snapshot = await app.aget_state(config)
        # D149: the fresh `RunState` has no `sha256`; the resumed run's value lives in the snapshot.
        checkpointed_sha256 = snapshot.values.get("sha256") if snapshot.values else None
        if checkpointed_sha256:
            state.expected_sha256 = checkpointed_sha256
        result = await app.ainvoke(
            None if {FANOUT_NODE, EMBED_NODE} & set(snapshot.next or ()) else state, config=config
        )
    final = RunState(**result) if isinstance(result, dict) else result
    # Read off the ledger rather than threaded through the nodes: the ceiling belongs to the run, and
    # the pure nodes stay pure (D12).
    final.tripped_ceiling = executor.ledger.tripped
    if final.tripped_ceiling is not None:
        final.status = "partial"
    return final
