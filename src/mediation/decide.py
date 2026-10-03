"""The one chokepoint. Pure: no I/O, no model call, unit-testable with nothing running.

All six checks of the design's §VII.2 are present from the first commit, in fixed order. Steps not
yet implemented return `Allow` and are marked with the phase that fills them in — an unbuilt control
is visible in the function, never silently absent (D24). Reading this function tells you what is not
guarding yet.

Order is the point: a denied call never reaches the budget lease, so a fully-injected model cannot
burn budget probing tools it does not hold.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

#: Bumped whenever a step changes from stub to live, or a check's logic changes. Stamped on every
#: run_step so a P0 `allow` never pools with a P3 `allow` taken under more checks.
DECIDE_VERSION = "p3.3"

#: What `decide()` actually enforced, stamped per row alongside the verdict (D96, D105, D112).
CHECKS_APPLIED = "capability,schema,identity,loop,budget,egress"

Verdict = Literal["allow", "allow:memo", "deny", "needs_approval", "approved", "rejected"]

EGRESS_TOOLS = frozenset({"fetch", "approve", "ingest.spawn", "paper.lookup", "paper.enrich"})

#: Step 3 (D105): which argument on which tool names an id, and which kind of id it is. A tool not
#: listed here carries no id argument step 3 must check (e.g. `search_hub`, `model.complete*`).
ID_ARG_KIND: dict[str, tuple[str, str]] = {
    "get_paper": ("id", "paper"),
    "get_claim": ("id", "claim"),
    "get_span": ("id", "span"),
    "get_digest": ("paper_id", "paper"),
    "search_hub": ("paper_id", "paper"),
    "list_papers": ("after_id", "paper"),
    # D195 (i): a list argument; every element must have been issued.
    "approve": ("targets", "arxiv"),
}


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str | None = None
    decide_version: str = DECIDE_VERSION
    checks_applied: str = CHECKS_APPLIED

    @property
    def decision(self) -> str:
        """The `run_step.decision` value: the verdict itself, or `deny:<reason>`."""
        if self.verdict == "deny":
            return f"deny:{self.reason}"
        return self.verdict


ALLOW = Decision(verdict="allow")
ALLOW_MEMO = Decision(verdict="allow:memo")


def unbuilt(check: str, *, phase: str) -> None:
    """Mark a check that is declared and ordered but not yet enforcing.

    A no-op by design: D24 requires an unbuilt control to be visible in `decide()` rather than
    absent from it, and `grep unbuilt` is then the list of what is not guarding yet.
    """


def canonical_args(args: Mapping[str, Any]) -> str:
    """Canonical-JSON bytes of a tool call's arguments: the one serialiser `args_hash` and
    `run_step.args_json` (D160) both use, never a second one that could drift apart."""
    return json.dumps(args, sort_keys=True, separators=(",", ":"), default=str)


def args_hash(args: Mapping[str, Any]) -> str:
    """Canonical-JSON hash of a tool call's arguments (D104), the same value stamped on the
    `run_step` row and compared against a worker's own repeat memo (D112 step 4) - one hash, not
    two that could drift apart."""
    return hashlib.sha256(canonical_args(args).encode("utf-8")).hexdigest()[:16]


def deny(reason: str) -> Decision:
    return Decision(verdict="deny", reason=reason)


NEEDS_APPROVAL = Decision(verdict="needs_approval")
#: D116: `approved` dispatches like `allow`; `rejected` is refused like a deny.
APPROVED = Decision(verdict="approved")
REJECTED = Decision(verdict="rejected")


@dataclass(frozen=True)
class CallContext:
    """Everything the decision needs, and nothing the model supplied.

    `schema` is the tool's pydantic argument model (D95); every dispatchable tool has one, a tool
    with none is `deny:schema`. `state_ids` is the session's issued-id set, keyed by kind (`paper`,
    `claim`, `span`, `finding`); `None` (not an empty mapping) means the node carries no `RunState`
    at all and step 3 does not apply to it (D96 ruling 3, D105) — an ingest node's ids arrive by
    construction elsewhere, never as a caller-supplied argument a model could forge.
    """

    node: str
    tool: str
    args: dict[str, Any]
    capabilities: frozenset[str]
    schema: type[BaseModel] | None = None
    state_ids: Mapping[str, frozenset[int | str]] | None = None
    operator_target: str | None = None
    #: D116: the operator's approved targets, bound by the executor from the resume value, never
    #: from a tool argument. `None` on every executor but a consult resume's.
    approved_targets: frozenset[str] | None = None
    budget_remaining: bool = True
    budget_reason: str | None = None
    #: This call's own `(tool, args_hash)` pair, checked against `prior_calls` at step 4. `""` when
    #: step 4 does not apply (`loop_n is None`) - the executor need not hash an args dict it will
    #: never compare.
    call_key: tuple[str, str] = ("", "")
    prior_calls: tuple[tuple[str, str], ...] = field(default=())
    #: Distinct memo keys already served `allow:memo` this worker trajectory, before this call.
    memo_hits: int = 0
    #: The per-worker repeat-memo threshold (`Settings.consult_loop_n`, D112). `None` means this
    #: node carries no worker trajectory and step 4 does not apply - `state_ids=None`'s shape.
    loop_n: int | None = None


def decide(ctx: CallContext) -> Decision:
    # 1. Capability intersect. The one capability check; ToolProxy does not filter (D4).
    if ctx.tool not in ctx.capabilities:
        return deny("capability")

    # 2. Argument shape: the executor's registry holds one pydantic model per dispatchable tool
    #    (D95); a tool with none registered is deny:schema, closing the unknown_tool no-row path.
    if ctx.schema is None:
        return deny("schema")
    try:
        ctx.schema.model_validate(ctx.args, strict=True)
    except ValidationError as exc:
        return deny(f"schema: {exc.errors()[0]['msg']}")

    # 3. Non-model-supplied identity (D105): a node that carries state_ids must have issued any id
    #    argument itself, this session, before a caller can name it. An absent optional id is not
    #    checked; step 2 already guarantees a required one is present. A list argument is denied
    #    whole when any one element was not issued (D195 (i)).
    if ctx.state_ids is not None:
        id_arg = ID_ARG_KIND.get(ctx.tool)
        if id_arg is not None:
            arg_name, kind = id_arg
            issued = ctx.state_ids.get(kind, frozenset())
            value = ctx.args.get(arg_name)
            values = value if isinstance(value, list) else [] if value is None else [value]
            if any(v not in issued for v in values):
                return deny("identity")

    # 4. Repeat/loop: a per-worker repeat memo (§VI.4, D112). `loop_n is None` means this node
    #    carries no worker trajectory and the check does not apply. A key already served this
    #    trajectory is served again from the memo (`allow:memo`, no dispatch); `memo_hits` reaching
    #    `loop_n` on a memo hit ends the worker instead (`deny:loop`).
    if ctx.loop_n is not None and ctx.call_key in ctx.prior_calls:
        if ctx.memo_hits + 1 >= ctx.loop_n:
            return deny("loop")
        return ALLOW_MEMO

    # 5. Budget lease. Live at P0: this is the only spend path P0 has.
    if not ctx.budget_remaining:
        return deny(ctx.budget_reason or "budget")

    # 6. Egress. `fetch` needs the byte-identical operator target, `approve` always waits for the
    #    operator, and `ingest.spawn` is approved only for a target in the approved set (D116). The
    #    metadata lookup is the one pre-approval egress, allowed here explicitly (D194).
    if ctx.tool in EGRESS_TOOLS:
        if ctx.tool in ("paper.lookup", "paper.enrich"):
            return ALLOW
        if ctx.tool == "approve":
            return NEEDS_APPROVAL
        if ctx.tool == "ingest.spawn":
            if ctx.approved_targets is not None and ctx.args.get("target") in ctx.approved_targets:
                return APPROVED
            return REJECTED
        if ctx.operator_target is None or ctx.args.get("target") != ctx.operator_target:
            return deny("egress")

    return ALLOW
