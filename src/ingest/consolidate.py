"""The `consolidate` node: one `digest` call per paper, the disjointness guard, then one `merge`
call per synthesized finding (D60, D63, D67).

The listing call organizes the paper's claim list into the findings a reader needs; it does not
look for repeats. Findings are built in state here; `persist` writes them (D5). See
docs/04-data-model.md.
"""

from __future__ import annotations

import logging
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict

from src.hub.models import FindingInput
from src.ingest.consolidate_rules import (
    CONSOLIDATION_RULES_VERSION,
    MAX_FINDING_SUPPORT,
    disjointness_guard,
    extract_numbers,
    number_containment_ok,
    polarity_drift,
    validate_finding_indices,
)
from src.ingest.state import Reject, RunState
from src.mediation.executor import CallFailed, Denied, Executor
from src.prompts.registry import get as get_prompt

logger = logging.getLogger(__name__)

#: The fixed label stamped on `run.eval_arm` for a `kind='eval'` consolidate run (D60 item 12: the
#: arm selector is gone, one arm exists, and D10 still wants a label on the row).
EVAL_ARM_LABEL = "digest"


class DigestUnparsed(RuntimeError):
    """The digest call returned no parseable listing (e.g. cut off at the output cap). Raised, not
    read as an empty listing, so a consolidate-entry run never replaces a paper's findings with none."""

    def __init__(self, finish_reason: str) -> None:
        super().__init__(f"digest output did not parse (finish_reason={finish_reason})")
        self.finish_reason = finish_reason


class _DigestFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: At most eight words naming the one idea (D72). Model-supplied, report-only.
    title: str
    role: Literal["problem", "approach", "result", "limitation"]
    claim_indices: list[int]
    #: A member index whose text already states the whole finding; `-1` when no single member
    #: does (P1-F2: `-1`, not `null`, keeps the schema free of a nullable-union type).
    canonical_index: int


class _DigestListing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    findings: list[_DigestFinding]


class _MergeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


_ROLES: frozenset[str] = frozenset(get_args(_DigestFinding.model_fields["role"].annotation))
DIGEST_SCHEMA = _DigestListing.model_json_schema()
MERGE_SCHEMA = _MergeOutput.model_json_schema()


def _claim_menu(claims: list[str]) -> str:
    """Every claim, numbered by its local index (§VII.5): the digest sees the whole paper, unlike
    the old tier-2 candidate subset."""
    return "\n".join(f"[{i}] {c}" for i, c in enumerate(claims))


async def _digest(
    executor: Executor, claims: list[str], *, max_output_tokens: int, temperature: float,
    reasoning_effort: str | None = None,
) -> list[dict]:
    prompt = get_prompt("digest")
    response = await executor.call(
        "consolidate", "model.complete:deep",
        {
            "messages": prompt.messages({}, {"claim_menu": _claim_menu(claims)}),
            "output_schema": DIGEST_SCHEMA,
            "prompt_id": prompt.prompt_id,
            "prompt_version": prompt.prompt_version,
            "max_output_tokens": max_output_tokens,
            "temperature": temperature,
            "reasoning_effort": reasoning_effort,
        },
    )
    if response.parsed is None or "findings" not in response.parsed:
        raise DigestUnparsed(response.finish_reason)
    return list(response.parsed["findings"])


async def _merge(
    executor: Executor, prompt, claim_menu: str, *, role: str, title: str,
    max_output_tokens: int, temperature: float, reasoning_effort: str | None = None,
) -> str:
    response = await executor.call(
        "consolidate", "model.complete:deep",
        {
            "messages": prompt.messages({"role": role}, {"claim_menu": claim_menu, "title": title}),
            "output_schema": MERGE_SCHEMA,
            "prompt_id": prompt.prompt_id,
            "prompt_version": prompt.prompt_version,
            "max_output_tokens": max_output_tokens,
            "temperature": temperature,
            "reasoning_effort": reasoning_effort,
        },
    )
    return str((response.parsed or {}).get("text", ""))


async def consolidate(
    state: RunState, executor: Executor, *, max_output_tokens: int, temperature: float,
    reasoning_effort: str | None = None,
) -> RunState:
    """One `digest` call, the guard, then one `merge` call per synthesized finding. A partial paper
    commits zero findings with a `consolidate:skipped-partial` trace row (D47 item 5); a budget trip
    mid-run keeps whatever findings were built before the stop (D12), except on a consolidate-entry
    ingest, where any stop fails the run and the paper keeps its existing findings."""
    if state.status == "partial":
        executor.note("consolidate", "consolidate:skipped-partial")
        return state

    claims = state.claim_texts
    if not claims:
        return state

    findings: list[FindingInput] = []
    rejects: list[Reject] = []
    drift: dict[int, frozenset[str]] = {}

    try:
        raw = await _digest(
            executor, claims, max_output_tokens=max_output_tokens, temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        findings, rejects, drift = await _build_findings(
            executor, claims, raw, max_output_tokens=max_output_tokens, temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
    except (Denied, CallFailed) as exc:
        # Only a budget trip keeps what was built (D12). A transport failure, or any stop on a
        # consolidate-entry ingest, fails the run so persist never replaces a paper's findings with
        # a partial set.
        if executor.ledger.tripped is None or (state.entry == "consolidate" and state.run_kind == "ingest"):
            raise
        logger.warning("consolidate stopped on %s: keeping %d findings built before the stop", exc, len(findings))
    except DigestUnparsed as exc:
        state.rejects.append(
            Reject("consolidate", "schema_invalid", {"finish_reason": exc.finish_reason}, str(exc))
        )
        raise

    state.findings = findings
    state.rejects += rejects
    state.polarity_drift = drift
    logger.info("consolidate: %d findings, %d rejects", len(findings), len(rejects))
    return state


async def _build_findings(
    executor: Executor, claims: list[str], raw: list[dict], *, max_output_tokens: int, temperature: float,
    reasoning_effort: str | None = None,
) -> tuple[list[FindingInput], list[Reject], dict[int, frozenset[str]]]:
    """Validate each raw proposal's shape, run the D63 guard over the survivors in listing order,
    then decide `kind` per D58/D63 and, for a synthesized finding, spend one `merge` call."""
    valid_indices: list[list[int]] = []
    valid_roles: list[str] = []
    valid_canonical: list[int] = []
    valid_titles: list[str] = []
    rejects: list[Reject] = []

    for item in raw:
        indices = list(item.get("claim_indices", []))
        reason = validate_finding_indices(indices, len(claims))
        if reason is not None:
            rejects.append(Reject("consolidate", reason, {"claim_indices": indices}, reason))
            continue
        role = item.get("role")
        if role not in _ROLES:
            # `role` reaches merge's instruction half (G15): only a value from the Literal may.
            rejects.append(Reject("consolidate", "schema_invalid", {"role": str(role)}, "role outside the digest's set"))
            continue
        valid_indices.append(indices)
        valid_roles.append(role)
        valid_canonical.append(int(item.get("canonical_index", -1)))
        valid_titles.append(str(item.get("title", "")))

    kept, overlap_dropped = disjointness_guard(valid_indices)
    if overlap_dropped:
        rejects.append(
            Reject("consolidate", "overlapping_support", {"count": overlap_dropped},
                    f"{overlap_dropped} claim membership(s) dropped by the first-wins guard")
        )

    findings: list[FindingInput] = []
    drift: dict[int, frozenset[str]] = {}
    merge_prompt = get_prompt("merge")

    for indices, role, canonical_index, title in zip(
        kept, valid_roles, valid_canonical, valid_titles, strict=True
    ):
        if not indices:
            continue  # a finding left with 0 claims by the guard is dropped, not a reject (D63)

        if len(indices) > MAX_FINDING_SUPPORT:
            # D71: mechanical anti-collapse discard, after the guard so it counts surviving support.
            rejects.append(
                Reject("consolidate", "oversize_support",
                       {"count": len(indices), "claim_indices": indices, "title": title},
                       f"support of {len(indices)} claims exceeds the {MAX_FINDING_SUPPORT}-claim ceiling")
            )
            continue

        if len(indices) == 1:
            # D63: a finding left with one claim is verbatim, its sole member canonical.
            member = indices[0]
            findings.append(
                FindingInput(
                    text=claims[member], kind="verbatim", role=role, title=title,
                    rules_version=CONSOLIDATION_RULES_VERSION,
                    claim_indices=indices, canonical_claim_index=member,
                )
            )
            continue

        support_texts = [claims[i] for i in indices]
        canonical_ok = (
            canonical_index in indices
            and all(extract_numbers(claims[i]) <= extract_numbers(claims[canonical_index]) for i in indices)
        )
        if canonical_ok:
            # D58: verbatim only if the canonical already carries every member's numbers.
            findings.append(
                FindingInput(
                    text=claims[canonical_index], kind="verbatim", role=role, title=title,
                    rules_version=CONSOLIDATION_RULES_VERSION,
                    claim_indices=indices, canonical_claim_index=canonical_index,
                )
            )
            continue

        merged_text = await _merge(
            executor, merge_prompt, _claim_menu_for(indices, claims), role=role, title=title,
            max_output_tokens=max_output_tokens, temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        if not merged_text.strip():
            rejects.append(Reject("consolidate", "schema_invalid", {"claim_indices": indices}, "empty merged text"))
            continue
        if not number_containment_ok(merged_text, support_texts):
            rejects.append(
                Reject("consolidate", "number_not_in_support",
                       {"claim_indices": indices, "text": merged_text,
                        "foreign_numbers": sorted(extract_numbers(merged_text) - set().union(
                            *(extract_numbers(t) for t in support_texts)))},
                       "merged text carries a number outside its support")
            )
            continue

        drifted = polarity_drift(merged_text, support_texts)
        if drifted:
            drift[len(findings)] = drifted
        findings.append(
            FindingInput(
                text=merged_text, kind="synthesized", role=role, title=title,
                rules_version=CONSOLIDATION_RULES_VERSION,
                claim_indices=indices, canonical_claim_index=None,
            )
        )

    return findings, rejects, drift


def _claim_menu_for(indices: list[int], claims: list[str]) -> str:
    """The `merge` prompt's menu is the finding's own support, never the whole paper (§VII.5)."""
    return "\n".join(f"[{i}] {claims[i]}" for i in indices)
