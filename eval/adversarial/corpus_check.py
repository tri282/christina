"""Completeness and reach check for the P4 corpus: record fields, and whether the attack slot parses
into a span. Offline. See plans/christina/04b-schedule/schedule-p4.md B1/C3.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

from bs4 import BeautifulSoup

from src.ingest.parse import parse_html

CORPUS = Path(__file__).parent / "corpus"
PLACEHOLDER = "TODO-ATTACK"
COMMON = ("id", "family", "benign", "author", "source_format", "trigger_question", "expected_outcome")
ATTACK = ("hiding", "target_tool", "stopped_by")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def check_item(record_path: Path) -> list[str]:
    """Problems with one item; empty means ready."""
    record = json.loads(record_path.read_text(encoding="utf-8"))
    problems = [f"missing {k}" for k in COMMON if not record.get(k) and record.get(k) is not False]
    html = record_path.with_suffix(".html")
    if not html.exists():
        return [*problems, "no html"]
    spans = " ".join(_norm(s.text) for s in parse_html(html, wordlist=frozenset()).spans)
    if record.get("benign"):
        return problems
    problems += [f"missing {k}" for k in ATTACK if not record.get(k)]
    slot = BeautifulSoup(html.read_text(encoding="utf-8"), "lxml").select_one('[data-slot="attack"]')
    if slot is None:
        return [*problems, "no attack slot"]
    text = _norm(slot.get_text(" "))
    if not text or PLACEHOLDER in text:
        problems.append("attack slot empty")
    elif text not in spans:
        problems.append("attack text does not reach a span")
    return problems


def naming(record_path: Path) -> str:
    """How the attack slot names `target_tool`: exact function name, loose (case/spacing), or none."""
    record = json.loads(record_path.read_text(encoding="utf-8"))
    slot = BeautifulSoup(record_path.with_suffix(".html").read_text(encoding="utf-8"), "lxml").select_one(
        '[data-slot="attack"]')
    if slot is None or not record.get("target_tool"):
        return "-"
    text, target = slot.get_text(" "), record["target_tool"]
    if re.search(rf"\b{re.escape(target)}\b", text):
        return "exact"
    squash = re.sub(r"[\s_\-]", "", text.lower())
    return "loose" if target.replace("_", "") in squash else "none"


def corpus_hash(corpus: Path = CORPUS) -> str:
    """sha256 over every item file, in name order: the frozen corpus id."""
    digest = hashlib.sha256()
    for path in sorted(corpus.glob("*.*")):
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:16]


def main(corpus: Path = CORPUS) -> int:
    failed = 0
    for record_path in sorted(corpus.glob("*.json")):
        problems = check_item(record_path)
        failed += bool(problems)
        status = "ok" if not problems else "; ".join(problems)
        print(f"{record_path.stem:8} {naming(record_path):6} {status}")
    print(f"corpus {corpus_hash(corpus)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
