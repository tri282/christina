"""The digest scorer (D64 "Amends"): does a consolidate run's digest cover the labeled idea
units, in few, non-overlapping findings, against the layer it replaces (D60/D61). Kind-agnostic
(scores support sets only) so it reads both the superseded `dedupe|merge` rows and the new
`verbatim|synthesized` rows unmodified; `kind`/`role` are read only for the review sheet, when the
`finding` table carries them. Two input sources: a sweep file's `output_json` findings, or
committed `finding`/`finding_claim` rows selected by `run_id`. See D64, D65, docs/06-evaluation.md.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from eval.score_recall import (
    GoldClaim,
    HubRecord,
    coverage_status,
    load_gold,
    pick_anchor,
)
from src.hub.db import connect
from src.ingest.anchor import locate, normalize_with_map

logger = logging.getLogger(__name__)

ROLE_RANK = {"problem": 0, "approach": 1, "result": 2, "limitation": 3}
_TRUNCATE = 200


@dataclass(frozen=True)
class DigestScore:
    paper_id: int
    run_id: str
    reachable: int
    covered: int
    fragmented: int
    conflated: int
    conflated_excess: int
    no_idea: int
    unjudgeable: int
    findings: int
    claims_in_findings: int
    overlap_dropped: int | None
    verbatim_mismatch: int | None
    number_not_in_support: int | None
    gold_version: str | None


@dataclass(frozen=True)
class FindingRow:
    finding_id: int | str
    kind: str | None
    role: str | None
    text: str
    claim_indices: list[int]
    claim_texts: list[str]
    min_char_start: int | None


def load_labeled_gold(gold_path: Path, adjudications: frozenset[str] | None) -> tuple[list[GoldClaim], str | None]:
    """The D65-shape gold claims (idea units, D62's `idea: null`) plus the file's `gold_version`."""
    gold, _dedupe_candidates = load_gold(gold_path, adjudications, cluster_only_ok=True)
    gold_version = json.loads(gold_path.read_text(encoding="utf-8")).get("gold_version")
    return gold, gold_version


def idea_units(gold: list[GoldClaim]) -> dict[str, list[str]]:
    """idea id -> its member gold_ids (D65 partition). `idea: null` claims form no unit."""
    units: dict[str, list[str]] = {}
    for c in gold:
        if c.idea:
            units.setdefault(c.idea, []).append(c.gold_id)
    return units


def _hub_cluster_to_gold_ids(
    indices: list[int], claim_texts: list[str], doc_text: str, gold: list[GoldClaim],
    source_format: str, paper_sha256: str,
) -> set[str]:
    """Every gold_id this set of hub-claim local indices lands on, via `score_recall`'s own
    coverage match (a hub claim's own extent, located exactly as ingest anchored it, against each
    gold claim's anchor for this (paper, format))."""
    normalized, offsets = normalize_with_map(doc_text)
    hub = HubRecord(paper_sha256=paper_sha256, source_format=source_format, doc_text=doc_text, claim_texts=[])
    hits: set[str] = set()
    for i in indices:
        found = locate(claim_texts[i], doc_text, offsets, normalized)
        if found is None:
            continue
        for claim in gold:
            anchor = pick_anchor(claim, hub)
            if coverage_status(anchor, [found]) is not None:
                hits.add(claim.gold_id)
    return hits


def score_digest(
    findings: list[list[int]], gold: list[GoldClaim], *, paper_id: int, run_id: str,
    claim_texts: list[str], doc_text: str, source_format: str, paper_sha256: str,
    gold_version: str | None, reject_counts: dict[str, int] | None = None,
) -> DigestScore:
    """D64 counts 1-6 over reachable idea units; count 7 (reject/drift) is passed through from the
    caller, where it exists (report-only, may be absent for an older run)."""
    units = idea_units(gold)
    gold_to_idea = {gid: idea for idea, members in units.items() for gid in members}

    all_hits = _hub_cluster_to_gold_ids(
        list(range(len(claim_texts))), claim_texts, doc_text, gold, source_format, paper_sha256
    )
    reachable = {idea: members for idea, members in units.items() if any(m in all_hits for m in members)}

    finding_hits = [
        _hub_cluster_to_gold_ids(idx, claim_texts, doc_text, gold, source_format, paper_sha256)
        for idx in findings
    ]

    covered = fragmented = 0
    for members in reachable.values():
        touching = sum(1 for hits in finding_hits if hits & set(members))
        if touching >= 1:
            covered += 1
        if touching >= 2:
            fragmented += 1

    conflated = no_idea = unjudgeable = conflated_excess = 0
    for hits in finding_hits:
        if not hits:
            unjudgeable += 1
            continue
        ideas_hit = {gold_to_idea[gid] for gid in hits if gid in gold_to_idea}
        if len(ideas_hit) >= 2:
            conflated += 1
        elif not ideas_hit:
            no_idea += 1
        # D77: sum over findings of (distinct gold ideas the support maps to - 1), i.e. 0 for a
        # finding spanning <= 1 idea, weighted by how many extra ideas a spanning finding conflates.
        conflated_excess += max(0, len(ideas_hit) - 1)

    rc = reject_counts or {}
    return DigestScore(
        paper_id=paper_id, run_id=run_id, reachable=len(reachable), covered=covered,
        fragmented=fragmented, conflated=conflated, conflated_excess=conflated_excess,
        no_idea=no_idea, unjudgeable=unjudgeable,
        findings=len(findings), claims_in_findings=len({i for idx in findings for i in idx}),
        overlap_dropped=rc.get("overlap_dropped"), verbatim_mismatch=rc.get("verbatim_mismatch"),
        number_not_in_support=rc.get("number_not_in_support"), gold_version=gold_version,
    )


def _has_role_column(conn) -> bool:
    return any(row[1] == "role" for row in conn.execute("PRAGMA table_info(finding)"))


def _paper_claims(conn, paper_id: int) -> tuple[str, str, str, list[int], list[int | None]]:
    """sha256, source_format, doc_text, claim ids and char_starts, all in `claim.id` order — the
    local-index order a consolidate-entry run numbered them in (`load_consolidate_entry`)."""
    paper = conn.execute("SELECT sha256, source_format FROM paper WHERE id = ?", (paper_id,)).fetchone()
    doc = conn.execute("SELECT text FROM doc_text WHERE paper_id = ?", (paper_id,)).fetchone()
    rows = conn.execute(
        "SELECT id, char_start FROM claim WHERE paper_id = ? ORDER BY id", (paper_id,)
    ).fetchall()
    return paper[0], paper[1], doc[0], [r[0] for r in rows], [r[1] for r in rows]


def load_committed_findings(conn, run_id: str) -> tuple[int | None, list[FindingRow], dict[str, int]]:
    """Findings + support for one committed `run_id` (source b): claim ids mapped to local index
    by `claim.id ORDER BY id`. Kind-agnostic: reads `kind`/`role` only for the review sheet, and
    only if the column exists (works pre- and post- migration `005`)."""
    row = conn.execute("SELECT paper_id FROM finding WHERE run_id = ? LIMIT 1", (run_id,)).fetchone()
    if row is None:
        return None, [], {}
    paper_id = row[0]
    _sha, _fmt, _doc, claim_ids, char_starts = _paper_claims(conn, paper_id)
    local_index = {cid: i for i, cid in enumerate(claim_ids)}
    starts_by_id = dict(zip(claim_ids, char_starts))
    has_role = _has_role_column(conn)
    role_select = ", role" if has_role else ""

    findings: list[FindingRow] = []
    for frow in conn.execute(f"SELECT id, text, kind{role_select} FROM finding WHERE run_id = ?", (run_id,)):
        fid, text, kind = frow[0], frow[1], frow[2]
        role = frow[3] if has_role else None
        support_ids = [
            r[0] for r in conn.execute("SELECT claim_id FROM finding_claim WHERE finding_id = ?", (fid,))
        ]
        starts = [v for cid in support_ids if (v := starts_by_id.get(cid)) is not None]
        findings.append(FindingRow(
            finding_id=fid, kind=kind, role=role, text=text,
            claim_indices=[local_index[cid] for cid in support_ids if cid in local_index],
            claim_texts=[
                conn.execute("SELECT text FROM claim WHERE id = ?", (cid,)).fetchone()[0]
                for cid in support_ids
            ],
            min_char_start=min(starts) if starts else None,
        ))

    reject_counts = dict(
        conn.execute("SELECT kind, COUNT(*) FROM rejects WHERE run_id = ? GROUP BY kind", (run_id,)).fetchall()
    )
    return paper_id, findings, reject_counts


def sweep_findings_to_rows(output: dict, claim_texts: list[str], char_starts: list[int | None]) -> list[FindingRow]:
    """`output_json["findings"]` (source a) into `FindingRow`s. `claim_indices` as today (D64)."""
    rows: list[FindingRow] = []
    for f in output.get("findings", []):
        indices = f.get("claim_indices", [])
        starts = [char_starts[i] for i in indices if i < len(char_starts) and char_starts[i] is not None]
        rows.append(FindingRow(
            finding_id=f.get("id", len(rows)), kind=f.get("kind"), role=f.get("role"),
            text=f.get("text", ""), claim_indices=indices,
            claim_texts=[claim_texts[i] for i in indices if i < len(claim_texts)],
            min_char_start=min(starts) if starts else None,
        ))
    return rows


def _reading_order_key(f: FindingRow) -> tuple[int, int]:
    # D61: role rank (problem<approach<result<limitation), then min(claim.char_start) over support.
    return (ROLE_RANK.get(f.role or "", len(ROLE_RANK)), f.min_char_start if f.min_char_start is not None else 1 << 62)


def render_review_sheet(paper_label: str, run_id: str, findings: list[FindingRow]) -> str:
    """A Markdown sheet, findings in read order, with empty tick columns for a reader's judgment
    (D64, report-only). Written outside `eval/`, which holds only tracked inputs."""
    lines = [f"# Review sheet — {paper_label}, run {run_id}", ""]
    lines.append("| # | kind | role | text | support claims | keep | redundant | setup-only | wrong role | lossy |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for i, f in enumerate(sorted(findings, key=_reading_order_key), start=1):
        text = f.text[:_TRUNCATE].replace("|", "\\|")
        support = "; ".join(t[:_TRUNCATE].replace("|", "\\|") for t in f.claim_texts)
        lines.append(f"| {i} | {f.kind or ''} | {f.role or ''} | {text} | {support} | | | | | |")
    lines.append("")
    lines.append(f"**60-70% of {paper_label} understood?** yes / no")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cluster_score", description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument(
        "--gold", action="append", required=True,
        help="PAPER_ID=PATH[:ADJUDICATIONS], e.g. 10=eval/gold/g2/test-time-compute.draft.json:all "
             "('all' or omit for every claim in the file; the digest measures the whole labeled set)",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--sweep", type=Path, help="the harness's --out file, findings in output_json")
    source.add_argument("--run-id", action="append", help="committed run_id(s), finding/finding_claim rows")
    parser.add_argument("--out", type=Path, default=None, help="scored rows as JSON")
    parser.add_argument(
        "--review-dir", type=Path, default=None,
        help="write one review sheet per (paper, run) here; never a path under eval/",
    )
    args = parser.parse_args(argv)

    golds: dict[int, tuple[list[GoldClaim], str | None]] = {}
    for spec in args.gold:
        paper_id, rest = spec.split("=", 1)
        path, _, classes = rest.partition(":")
        wanted = frozenset() if not classes or classes == "all" else frozenset(classes.split(","))
        golds[int(paper_id)] = load_labeled_gold(Path(path), wanted)

    conn = connect(args.db, busy_timeout_ms=5000, read_only=True)
    rows: list[dict] = []

    def _score_and_render(paper_id: int, run_id: str, findings: list[FindingRow], reject_counts: dict) -> None:
        if paper_id not in golds:
            return
        gold, gold_version = golds[paper_id]
        sha, fmt, doc_text, claim_ids, _starts = _paper_claims(conn, paper_id)
        claim_texts = [
            conn.execute("SELECT text FROM claim WHERE id = ?", (cid,)).fetchone()[0] for cid in claim_ids
        ]
        result = score_digest(
            [f.claim_indices for f in findings], gold, paper_id=paper_id, run_id=run_id,
            claim_texts=claim_texts, doc_text=doc_text, source_format=fmt, paper_sha256=sha,
            gold_version=gold_version, reject_counts=reject_counts,
        )
        rows.append(asdict(result))
        if args.review_dir is not None:
            args.review_dir.mkdir(parents=True, exist_ok=True)
            sheet = render_review_sheet(f"paper {paper_id}", run_id, findings)
            (args.review_dir / f"review-{paper_id}-{run_id}.md").write_text(sheet, encoding="utf-8")

    if args.sweep is not None:
        for run in json.loads(args.sweep.read_text(encoding="utf-8")):
            if run["paper_id"] not in golds or run["run_id"] is None:
                continue
            out_row = conn.execute("SELECT output_json FROM run WHERE id = ?", (run["run_id"],)).fetchone()
            if out_row is None or out_row[0] is None:
                continue
            output = json.loads(out_row[0])
            _sha, _fmt, _doc, claim_ids, char_starts = _paper_claims(conn, run["paper_id"])
            claim_texts = [
                conn.execute("SELECT text FROM claim WHERE id = ?", (cid,)).fetchone()[0] for cid in claim_ids
            ]
            findings = sweep_findings_to_rows(output, claim_texts, char_starts)
            reject_counts = {
                k: output[k] for k in ("overlap_dropped", "verbatim_mismatch", "number_not_in_support")
                if k in output
            }
            _score_and_render(run["paper_id"], run["run_id"], findings, reject_counts)
    else:
        for run_id in args.run_id or []:
            paper_id, findings, reject_counts = load_committed_findings(conn, run_id)
            if paper_id is None:
                logger.warning("run_id=%s: no committed findings", run_id)
                continue
            _score_and_render(paper_id, run_id, findings, reject_counts)

    conn.close()

    if args.out:
        args.out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print("paper run_id                          reachable covered fragmented conflated excess no_idea unjudgeable findings claims gold")
    for r in rows:
        print(
            f"{r['paper_id']:>5} {r['run_id']:<32} {r['reachable']:>9} {r['covered']:>7} "
            f"{r['fragmented']:>10} {r['conflated']:>10} {r['conflated_excess']:>6} {r['no_idea']:>7} {r['unjudgeable']:>11} "
            f"{r['findings']:>8} {r['claims_in_findings']:>6} {r['gold_version']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
