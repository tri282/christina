"""Argument models for the granular tools: the single schema source (D17), handed to the SDK as
JSON schema and to the executor's registry (D95) so decide() step 2 validates against the same model.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class SearchHubArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    #: D103: no `limit`. `retriever_limit` (config, stamped on the run) governs the count.
    kind: Literal["claim", "method", "prose"] | None = None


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


#: Registered onto `Executor.schemas` at wiring (D95); `src/mediation/` never imports this module.
GRANULAR_SCHEMAS: dict[str, type[BaseModel]] = {
    "search_hub": SearchHubArgs,
    "get_paper": GetPaperArgs,
    "get_claim": GetClaimArgs,
    "get_span": GetSpanArgs,
    "get_digest": GetDigestArgs,
}
