"""Argument models for the granular tools: the single schema source (D17), handed to the SDK as
JSON schema and to the executor's registry (D95) so decide() step 2 validates against the same model.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.settings import ConsultMode


class SearchHubArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: D160: bounded so a query cannot become an unbounded egress payload to the embed provider.
    query: str = Field(max_length=1000)
    #: D103: no `limit`. `retriever_limit` (config, stamped on the run) governs the count.
    kind: Literal["claim", "method", "prose"] | None = None
    paper_id: int | None = None


class ListPapersArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str | None = Field(default=None, max_length=1000)
    #: Keyset cursor: the previous page's `next_after_id`. Page size is `retriever_limit` (D103).
    after_id: int | None = None


class GetPaperArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int


class GetClaimArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int


class GetSpanArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int


class GetDigestArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper_id: int


class HubStatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AskHubArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    #: D211: only shipped modes are in the `Literal`, so any other name is `deny:schema` at step 2.
    mode: ConsultMode | None = None


#: Registered onto `Executor.schemas` at wiring (D95); `src/mediation/` never imports this module.
GRANULAR_SCHEMAS: dict[str, type[BaseModel]] = {
    "search_hub": SearchHubArgs,
    "list_papers": ListPapersArgs,
    "get_paper": GetPaperArgs,
    "get_claim": GetClaimArgs,
    "get_span": GetSpanArgs,
    "get_digest": GetDigestArgs,
    "hub_status": HubStatusArgs,
}

#: D106, D115. Approval is operator-only on a TTY, so no approve schema is exposed over MCP.
CONSULT_SCHEMAS: dict[str, type[BaseModel]] = {
    "ask_hub": AskHubArgs,
}
