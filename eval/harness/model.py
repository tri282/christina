"""What a harness run is made of: the workload file and the stamped rows. No field has a default, so a
row without its provenance cannot be built (V2-O3)."""

from __future__ import annotations

from itertools import product
from pathlib import Path
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt

Profile = Literal["solo", "team"]
Verdict = Literal["EMPTY", "PASS", "FAIL"]

WORKLOADS = Path(__file__).parent / "workloads"


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Latency(_Strict):
    p50_s: PositiveFloat
    source: str = Field(min_length=1)


class Cell(NamedTuple):
    hub_papers: int
    users: int
    with_ingest: bool


class Workload(_Strict):
    """One versioned file under `workloads/`. A changed value is a new file with a new id."""

    workload_id: str = Field(min_length=1)
    consults_per_ingest: PositiveInt
    no_ingest_baseline: bool
    hub_papers: tuple[PositiveInt, ...] = Field(min_length=1)
    users: tuple[PositiveInt, ...] = Field(min_length=1)
    consults_per_cell: PositiveInt
    consult_latency: Latency
    ingest_latency: Latency

    def cells(self) -> list[Cell]:
        mixes = (True, False) if self.no_ingest_baseline else (True,)
        return [Cell(*cell) for cell in product(self.hub_papers, self.users, mixes)]


def load_workload(workload_id: str, *, directory: Path = WORKLOADS) -> Workload:
    path = directory / f"{workload_id}.json"
    workload = Workload.model_validate_json(path.read_text(encoding="utf-8"))
    if workload.workload_id != workload_id:
        raise ValueError(f"{path} holds workload {workload.workload_id!r}, not {workload_id!r}")
    return workload


class Stamped(_Strict):
    """The provenance every harness row carries. `time_scale` multiplies every fake latency."""

    workload_id: str = Field(min_length=1)
    profile: Profile
    code_rev: str = Field(min_length=1)
    time_scale: float = Field(gt=0, le=1)


class SuiteRow(Stamped):
    suite: str
    pass_condition: str
    passed: tuple[str, ...]
    failed: tuple[str, ...]

    @property
    def verdict(self) -> Verdict:
        if self.failed:
            return "FAIL"
        return "PASS" if self.passed else "EMPTY"
