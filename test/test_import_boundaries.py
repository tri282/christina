"""Step 10's grep tests, as tests rather than as convention.

Import boundaries are the invariants the security model rests on, and a convention nobody checks is
how mitya got a control with nine green tests and no reachable code path (guard.py:175-182).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path("src")


def modules_importing(target: str) -> set[str]:
    """Every module under src/ whose imports reach `target`."""
    found: set[str] = set()
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(target):
                found.add(str(path))
            elif isinstance(node, ast.Import):
                found |= {str(path) for alias in node.names if alias.name.startswith(target)}
    return found


def package_of(path: str) -> str:
    return Path(path).parts[1] if len(Path(path).parts) > 1 else ""


def test_only_mediation_imports_providers():
    """Invariant 1. True from the first commit, independent of how many decide() steps are live."""
    importers = {package_of(p) for p in modules_importing("src.providers")}
    assert importers <= {"providers", "mediation"}


def test_only_mediation_imports_the_lookup_client():
    """Gap ruling 7, D205: `approve` reaches the lookup client through the executor on node
    `approve.lookup`, never by import."""
    importers = {p for p in modules_importing("src.providers.lookup") if package_of(p) != "providers"}
    assert importers and {package_of(p) for p in importers} == {"mediation"}


def test_only_lookup_names_the_lookup_hosts():
    """P9-F15: both host constants live in one module; the fetcher's `arxiv.py` uses `arxiv.org`."""
    holders = {
        str(path) for path in SRC.rglob("*.py")
        if any(host in path.read_text(encoding="utf-8") for host in ("api.openalex.org", "export.arxiv.org"))
    }
    assert holders == {"src/providers/lookup.py"}


def test_the_egress_modules_are_the_provider_the_fetcher_and_the_lookup_client():
    """P9a-X3 as R5 reads it: three egress modules, counted by module, not by call site."""
    holders = {
        str(path) for path in SRC.rglob("*.py")
        if any(token in path.read_text(encoding="utf-8") for token in ("urlopen", "OpenerDirector", "build_opener"))
    }
    assert holders == {"src/providers/openai_compat.py", "src/providers/arxiv.py", "src/providers/lookup.py"}


def test_only_mediation_and_hub_import_a_hub_write_function():
    importers = {package_of(p) for p in modules_importing("src.hub.write")}
    assert importers <= {"hub", "mediation", "ingest"}


def test_hub_imports_neither_providers_nor_consult():
    for path in (SRC / "hub").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "src.providers" not in source, f"{path} imports src.providers"
        assert "src.consult" not in source, f"{path} imports src.consult"


def test_only_providers_constructs_an_http_client():
    offenders = {
        str(path)
        for path in SRC.rglob("*.py")
        if path.parts[1] != "providers"
        and any(token in path.read_text(encoding="utf-8") for token in ("urllib.request", "http.client", "httpx", "requests."))
    }
    assert offenders == set()


@pytest.mark.parametrize("package", ["hub", "providers", "prompts"])
def test_no_package_imports_mediation(package):
    """The chokepoint depends on its parts; a part depending back would let it be bypassed."""
    for path in (SRC / package).rglob("*.py"):
        assert "src.mediation" not in path.read_text(encoding="utf-8"), f"{path} imports src.mediation"


def test_consult_never_imports_a_hub_write_function():
    """docs/03-security-model.md §V: consult is read-only against the spine by construction. `src.hub.write` is
    the one module that can insert spine rows; `src/consult/` never reaches it, directly or through
    the trace writer (`src.hub.runs`, a different module - importing it is fine, it only ever
    appends `run`/`run_step` rows)."""
    importers = modules_importing("src.hub.write")
    assert not any(package_of(p) == "consult" for p in importers)


def test_mediation_never_imports_langgraph():
    """D116: the executor returns `needs_approval` and the `approve` node calls `interrupt()`, so the
    chokepoint stays independent of the graph library."""
    assert not any(package_of(p) == "mediation" for p in modules_importing("langgraph"))


def test_src_never_imports_the_eval_harness():
    """B0-3: the boundary-control swap (`eval/adversarial/`) is eval-only and gated on
    `CHRISTINA_EVAL_ARM`; if any shipped module imported it, the gate would be decorative."""
    assert modules_importing("eval") == set()


def test_screen_route_is_pure():
    """D186: `route()` reads no provider and does no I/O; `CallFailed` comes from mediation."""
    source = (SRC / "ingest" / "screen.py").read_text(encoding="utf-8")
    assert "src.providers" not in source
    assert not any(token in source for token in ("sqlite3", "open(", "asyncio", "logging"))
