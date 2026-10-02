"""The stdio MCP server: the granular tools, `hub_status`, and `ask_hub`, one executor call each,
error mapping only (§II.2).

SDK surface per `P2-F1`/`D94`: the low-level `mcp.server.lowlevel.Server`, handlers receive raw
arguments (no SDK-side validation), so `decide()` step 2 is the one validator (D95).
"""

from __future__ import annotations

import json
import logging

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from src.mcp.models import GRANULAR_SCHEMAS
from src.mediation.executor import CAPABILITIES, CallFailed, Denied, Executor
from src.settings import MODES

logger = logging.getLogger(__name__)

#: Known-limits text (PT 3, D98): a page-sized span, not the raw PDF; a digest never shows span text.
_LIMITS = "Text is page-anchored, not the raw source; a digest cites claims, never raw span text."

_TOOLS = [
    types.Tool(
        name="search_hub",
        description=(
            "Full-text search over claims, methods and prose, optionally within one paper. Every term "
            "must appear in the same row, so use 1-3 keywords and run several searches for a longer "
            f"problem statement; an empty result means no row has all terms, not that the hub lacks "
            f"the topic. {_LIMITS}"
        ),
        input_schema=GRANULAR_SCHEMAS["search_hub"].model_json_schema(),
    ),
    types.Tool(
        name="list_papers",
        description=(
            "The papers in the hub, a page at a time (pass next_after_id back as after_id): metadata, "
            "counts, and the problems each paper addresses. With query, only papers matching every "
            "term, with match counts by kind."
        ),
        input_schema=GRANULAR_SCHEMAS["list_papers"].model_json_schema(),
    ),
    types.Tool(
        name="hub_status",
        description=(
            "Readiness of each dependency separately: settings, the hub file and its schema version, "
            "the search index, and the model configured per tier. Call it when a tool reports "
            "hub_unavailable."
        ),
        input_schema=GRANULAR_SCHEMAS["hub_status"].model_json_schema(),
    ),
    types.Tool(
        name="get_paper",
        description="A paper's metadata, counts and methods, by id.",
        input_schema=GRANULAR_SCHEMAS["get_paper"].model_json_schema(),
    ),
    types.Tool(
        name="get_claim",
        description="One claim by id, with its span, extent and finding (if any).",
        input_schema=GRANULAR_SCHEMAS["get_claim"].model_json_schema(),
    ),
    types.Tool(
        name="get_span",
        description="One page-anchored span's text by id.",
        input_schema=GRANULAR_SCHEMAS["get_span"].model_json_schema(),
    ),
    types.Tool(
        name="get_digest",
        description=f"A paper's findings, in reading order, with their support claims. {_LIMITS}",
        input_schema=GRANULAR_SCHEMAS["get_digest"].model_json_schema(),
    ),
    types.Tool(
        name="ask_hub",
        description=(
            "Answer a question from the hub, with citations, through the consult graph "
            "(plan/worker/judge/synthesize). Returns the answer, assertions tagged hub-grounded or "
            "model-knowledge, citations, and a trace. The answer and assertions are model prose over "
            "paper text (answer_untrusted: true), same as proposals. A GAP result means the hub cannot "
            "answer, not an error. Refused with is_error model_unavailable when a required setting is "
            "missing. mode: 'medium' (tool loop over full-text search) or 'low' (a planned pass over "
            "dense search, about 1/5 of medium's tokens, answers GAP more often); omitted, the "
            "server's configured default. hub_status lists the modes this server can run."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "question": {"type": "string"},
                "mode": {"type": "string", "enum": list(MODES)},
            },
            "required": ["question"],
            "additionalProperties": False,
        },
    ),
]

_TOOL_NAMES = frozenset(t.name for t in _TOOLS)


def build_server(executor: Executor) -> Server:
    """One server per session; `executor` already carries the open hub (`hub_conn`), the granular
    capability set, and `ask_hub`'s handler (`consult_handler`, D106), when one is bound."""

    async def on_list_tools(ctx: object, params: object) -> types.ListToolsResult:
        return types.ListToolsResult(tools=_TOOLS)

    async def on_call_tool(ctx: object, params: types.CallToolRequestParams) -> types.CallToolResult:
        args = dict(params.arguments or {})
        node = "mcp.consult" if params.name == "ask_hub" else "mcp.granular"
        try:
            result = await executor.proxy(node).call(params.name, **args)
        except (Denied, CallFailed) as exc:
            return _error(str(exc))

        return types.CallToolResult(content=[types.TextContent(type="text", text=_to_text(result))])

    return Server(
        "christina",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


def _to_text(result: object) -> str:
    return json.dumps(result, default=str)


def _error(text: str) -> types.CallToolResult:
    """`text` already leads with its reason (`deny:identity`, `not_found: ...`, `hub_unavailable: ...`)."""
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        is_error=True,
    )


async def serve(executor: Executor) -> None:
    """Run the server over stdio until the client closes the connection (stdin EOF)."""
    assert (CAPABILITIES["mcp.granular"] | CAPABILITIES["mcp.consult"]) >= _TOOL_NAMES, (
        "a tool is advertised without a capability"
    )
    server = build_server(executor)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())
