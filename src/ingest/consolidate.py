"""The `consolidate` node: tiers 1 -> 2 -> 3 over one paper's claim list (D44, D47, D55).

Tier 1 is the pure near-verbatim rule (`src/ingest/consolidate_rules.py`); tiers 2-3 are model calls through
the executor, sequential, under the run's `TrajectoryBudget` lease (D53). Findings are built in state
here; `persist` writes them (D5). See docs/04-data-model.md.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Literal

from pydantic import BaseModel, ConfigDict

from src.hub.models import FindingInput
from src.ingest.consolidate_rules import (
    CONSOLIDATION_RULES_VERSION,
    extract_numbers,
    number_containment_ok,
    polarity_drift,
    tier1_clusters,
    validate_support,
)
from src.ingest.state import Reject, RunState
from src.mediation.executor import CallFailed, Denied, Executor
from src.prompts.registry import get as get_prompt

logger = logging.getLogger(__name__)

#: `tier1_only`: tier 1 alone, 0 tokens. `listing`: tier 1 then one listing call per paper (`cluster`)
#: plus one `merge` call per cluster sent to merge (D55). D11-classified in `src/settings.py`.
ARM_TIER1_ONLY = "tier1_only"
ARM_LISTING = "listing"


class _ClusterProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    indices: list[int]
    shape: Literal["same_idea", "complementary"]
    decision: Literal["keep_one", "merge", "split"]
    #: A member index when `decision` is `keep_one`; `-1` otherwise. `-1`, not `null`, so the schema
    #: needs no nullable-union type (P1-F2: a fully specified schema is what makes strict mode bite).
    canonical_index: int


class _ClusterListing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clusters: list[_ClusterProposal]


class _MergeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


CLUSTER_SCHEMA = _ClusterListing.model_json_schema()
MERGE_SCHEMA = _MergeOutput.model_json_schema()


def _claim_menu(indices: list[int], claims: list[str]) -> str:
    """The claims a model may reference, numbered by their **original** index (never renumbered),
    so a tier-2 cluster and a tier-3 support set always mean the same claim (§VII.5). Never
    truncated: the number-containment check reads the full text, so the model must see it too."""
    return "\n".join(f"[{i}] {claims[i]}" for i in indices)


def _tier1(claims: list[str]) -> tuple[list[FindingInput], list[Reject], set[int]]:
    """Tier 1: near-verbatim clusters become dedupe findings, canonical = the longest member (D52:
    the superset sentence carries everything a contiguous subsequence's shorter members do)."""
    findings: list[FindingInput] = []
    rejects: list[Reject] = []
    clustered: set[int] = set()

    for cluster in tier1_clusters(claims):
        clustered.update(cluster)
        canonical_index = max(cluster, key=lambda i: len(claims[i]))
        canonical_text = claims[canonical_index]
        support_texts = [claims[i] for i in cluster]

        reason = validate_support(cluster, len(claims), kind="dedupe", canonical_index=canonical_index)
        if reason is not None:
            rejects.append(Reject("consolidate", reason, {"claim_indices": cluster}, reason))
            continue
        if not number_containment_ok(canonical_text, support_texts):
            rejects.append(
                Reject(
                    "consolidate", "number_not_in_support", {"claim_indices": cluster},
                    "canonical carries a number outside its tier-1 cluster's support",
                )
            )
            continue

        findings.append(
            FindingInput(
                text=canonical_text, kind="dedupe", tier=1, rules_version=CONSOLIDATION_RULES_VERSION,
                claim_indices=sorted(cluster), canonical_claim_index=canonical_index,
            )
        )
    return findings, rejects, clustered


async def _tier2(
    executor: Executor, claims: list[str], candidates: list[int], *, max_output_tokens: int,
    temperature: float,
) -> tuple[list[FindingInput], list[Reject], list[list[int]]]:
    """One listing call proposes clusters of both shapes and, per cluster, the decision to keep-one,
    merge or split (D44, D55). The decision rides in the listing response: one call per paper."""
    if len(candidates) < 2:
        return [], [], []

    prompt = get_prompt("cluster")
    response = await executor.call(
        "consolidate", "model.complete:deep",
        {
            "messages": [("user", prompt.render(claim_menu=_claim_menu(candidates, claims)))],
            "output_schema": CLUSTER_SCHEMA,
            "prompt_id": prompt.prompt_id,
            "prompt_version": prompt.prompt_version,
            "max_output_tokens": max_output_tokens,
            "temperature": temperature,
        },
    )

    candidate_set = set(candidates)
    findings: list[FindingInput] = []
    rejects: list[Reject] = []
    merge_clusters: list[list[int]] = []

    for proposal in (response.parsed or {}).get("clusters", []):
        indices = list(proposal.get("indices", []))
        decision = proposal.get("decision")
        canonical_index = proposal.get("canonical_index", -1)

        if not set(indices) <= candidate_set:
            rejects.append(
                Reject(
                    "consolidate", "unresolved_support", {"claim_indices": indices},
                    "cluster references an index outside the claims it was shown",
                )
            )
            continue
        reason = validate_support(
            indices, len(claims), kind="dedupe" if decision == "keep_one" else "merge",
            canonical_index=canonical_index,
        )
        if reason is not None:
            rejects.append(Reject("consolidate", reason, {"claim_indices": indices}, reason))
            continue

        if decision == "split":
            continue
        if decision == "merge":
            merge_clusters.append(sorted(indices))
            continue

        # keep_one. D58: a dedupe quotes one member, so it may drop no member's number; one that
        # would is routed to merge, where the merged text must carry them (D52).
        canonical_text = claims[canonical_index]
        support_texts = [claims[i] for i in indices]
        if not all(extract_numbers(t) <= extract_numbers(canonical_text) for t in support_texts):
            merge_clusters.append(sorted(indices))
            continue
        if not number_containment_ok(canonical_text, support_texts):
            rejects.append(
                Reject(
                    "consolidate", "number_not_in_support", {"claim_indices": indices},
                    "canonical carries a number outside its cluster's support",
                )
            )
            continue
        findings.append(
            FindingInput(
                text=canonical_text, kind="dedupe", tier=2, rules_version=CONSOLIDATION_RULES_VERSION,
                claim_indices=sorted(indices), canonical_claim_index=canonical_index,
            )
        )

    return findings, rejects, merge_clusters


async def _tier3(
    executor: Executor, claims: list[str], merge_clusters: list[list[int]], *, max_output_tokens: int,
    temperature: float,
) -> tuple[list[FindingInput], list[Reject], dict[int, frozenset[str]]]:
    """One `merge` call per cluster tier 2 sent to merge — the text differs per cluster, so it cannot
    be folded into the listing call the way tier 2's decision was."""
    prompt = get_prompt("merge")
    findings: list[FindingInput] = []
    rejects: list[Reject] = []
    drift: dict[int, frozenset[str]] = {}

    for indices in merge_clusters:
        response = await executor.call(
            "consolidate", "model.complete:deep",
            {
                "messages": [("user", prompt.render(claim_menu=_claim_menu(indices, claims)))],
                "output_schema": MERGE_SCHEMA,
                "prompt_id": prompt.prompt_id,
                "prompt_version": prompt.prompt_version,
                "max_output_tokens": max_output_tokens,
                "temperature": temperature,
            },
        )
        merged_text = (response.parsed or {}).get("text", "")
        support_texts = [claims[i] for i in indices]
        if not merged_text.strip():
            rejects.append(
                Reject("consolidate", "schema_invalid", {"claim_indices": indices}, "empty merged text")
            )
            continue
        if not number_containment_ok(merged_text, support_texts):
            rejects.append(
                Reject(
                    "consolidate", "number_not_in_support", {"claim_indices": indices},
                    "merged text carries a number outside its support",
                )
            )
            continue

        drifted = polarity_drift(merged_text, support_texts)
        if drifted:
            drift[len(findings)] = drifted

        findings.append(
            FindingInput(
                text=merged_text, kind="merge", tier=3, rules_version=CONSOLIDATION_RULES_VERSION,
                claim_indices=indices, canonical_claim_index=None,
            )
        )
    return findings, rejects, drift


def _absorb_tier1(
    findings: list[FindingInput], tier1_count: int, members_of: dict[int | None, list[int]]
) -> list[FindingInput]:
    """Expand a later finding's support by the tier-1 cluster behind any canonical it cites, and
    drop that tier-1 finding: one idea, one finding."""
    absorbed: set[int] = set()
    later: list[FindingInput] = []
    for finding in findings[tier1_count:]:
        support = set(finding.claim_indices)
        for index in finding.claim_indices:
            if index in members_of:
                support.update(members_of[index])
                absorbed.add(index)
        later.append(replace(finding, claim_indices=sorted(support)))
    kept = [f for f in findings[:tier1_count] if f.canonical_claim_index not in absorbed]
    return kept + later


async def consolidate(
    state: RunState, executor: Executor, *, arm: str, max_output_tokens: int, temperature: float,
) -> RunState:
    """Tiers 1 -> 2 -> 3 over `state.claim_texts`. A partial paper commits zero findings with a
    `consolidate:skipped-partial` trace row (D47 item 5); a budget trip mid-tier keeps whatever
    findings the completed tiers built (the run's `tripped_ceiling`/`partial` are set by the caller,
    off the executor's ledger, same as every other node — D12)."""
    if state.status == "partial":
        executor.note("consolidate", "consolidate:skipped-partial")
        return state

    claims = state.claim_texts
    if len(claims) < 2:
        return state

    findings, rejects, clustered = _tier1(claims)
    tier1_count = len(findings)

    if arm == ARM_LISTING:
        # D44: tier 2 consumes tier 1's clusters, not the raw list. Each tier-1 cluster is shown as
        # its canonical claim; a later tier that absorbs it takes the whole cluster as support.
        members_of = {f.canonical_claim_index: f.claim_indices for f in findings}
        candidates = [i for i in range(len(claims)) if i not in clustered or i in members_of]
        try:
            t2_findings, t2_rejects, merge_clusters = await _tier2(
                executor, claims, candidates, max_output_tokens=max_output_tokens, temperature=temperature
            )
            findings += t2_findings
            rejects += t2_rejects
            t3_findings, t3_rejects, drift = await _tier3(
                executor, claims, merge_clusters, max_output_tokens=max_output_tokens, temperature=temperature
            )
            findings += t3_findings
            rejects += t3_rejects
            findings = _absorb_tier1(findings, tier1_count, members_of)
            offset = len(findings) - len(t3_findings)
            state.polarity_drift = {offset + i: m for i, m in drift.items()}
        except (Denied, CallFailed) as exc:
            logger.warning(
                "consolidate stopped on %s: keeping %d findings built before the stop", exc, len(findings)
            )
    elif arm != ARM_TIER1_ONLY:
        raise ValueError(f"unknown consolidation arm {arm!r}; have {ARM_TIER1_ONLY!r}, {ARM_LISTING!r}")

    state.findings = findings
    state.rejects += rejects
    logger.info(
        "consolidate: %d findings (%d tier-1, arm=%s), %d rejects",
        len(findings), tier1_count, arm, len(rejects),
    )
    return state
