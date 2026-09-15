"""The one chokepoint. Pure: no I/O, no model call, unit-testable with nothing running.

All six checks of the design's §VII.2 are present from the first commit, in fixed order. Steps not
yet implemented return `Allow` and are marked with the phase that fills them in — an unbuilt control
is visible in the function, never silently absent (D24). Reading this function tells you what is not
guarding yet.

Order is the point: a denied call never reaches the budget lease, so a fully-injected model cannot
burn budget probing tools it does not hold.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

#: Bumped whenever a step changes from stub to live, or a check's logic changes. Stamped on every
#: run_step so a P0 `allow` never pools with a P3 `allow` taken under more checks.
DECIDE_VERSION = "p0.1"

#: What `decide()` actually enforced, stamped per row alongside the verdict.
CHECKS_APPLIED = "capability,budget"

Verdict = Literal["allow", "deny", "needs_approval"]

EGRESS_TOOLS = frozenset({"fetch", "approve"})


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str | None = None
    decide_version: str = DECIDE_VERSION
    checks_applied: str = CHECKS_APPLIED

    @property
    def decision(self) -> str:
        """The `run_step.decision` value: `allow`, `needs_approval`, or `deny:<reason>`."""
        if self.verdict == "deny":
            return f"deny:{self.reason}"
        return self.verdict


ALLOW = Decision(verdict="allow")


def unbuilt(check: str, *, phase: str) -> None:
    """Mark a check that is declared and ordered but not yet enforcing.

    A no-op by design: D24 requires an unbuilt control to be visible in `decide()` rather than
    absent from it, and `grep unbuilt` is then the list of what is not guarding yet.
    """


def deny(reason: str) -> Decision:
    return Decision(verdict="deny", reason=reason)


NEEDS_APPROVAL = Decision(verdict="needs_approval")


@dataclass(frozen=True)
class CallContext:
    """Everything the decision needs, and nothing the model supplied.

    `state_ids` are the ids that originated in `RunState`; an id argument outside that set is how a
    model tries to name a row it was never shown.
    """

    node: str
    tool: str
    args: dict[str, Any]
    capabilities: frozenset[str]
    state_ids: frozenset[int] = frozenset()
    operator_target: str | None = None
    budget_remaining: bool = True
    budget_reason: str | None = None
    prior_calls: tuple[tuple[str, str], ...] = field(default=())


def decide(ctx: CallContext) -> Decision:
    # 1. Capability intersect. The one capability check; ToolProxy does not filter (D4).
    if ctx.tool not in ctx.capabilities:
        return deny("capability")

    # 2. Argument shape: validated against the tool's pydantic schema, returned to the model as a
    #    recoverable observation. No tools are model-callable at P0.
    unbuilt("schema", phase="P2")

    # 3. Non-model-supplied identity (§VII.5), with the granular hub tools that first take id args.
    unbuilt("identity", phase="P2")

    # 4. Repeat/loop (§VI.4), with the consult graph's plan/judge loop.
    unbuilt("loop", phase="P3")

    # 5. Budget lease. Live at P0: this is the only spend path P0 has.
    if not ctx.budget_remaining:
        return deny(ctx.budget_reason or "budget")

    # 6. Egress. P1 binds `fetch`; the verdicts are fixed now so the shape cannot drift.
    if ctx.tool in EGRESS_TOOLS:
        if ctx.tool == "approve":
            return NEEDS_APPROVAL
        if ctx.operator_target is None or ctx.args.get("target") != ctx.operator_target:
            return deny("egress")

    return ALLOW
