"""The four seams a harness run binds: identity, transport, job runner, approval actor.

ceiling: the team set is in-process stand-ins; HTTP, a worker process and approval replace them.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from eval.harness.model import Profile
from src import cli
from src.mediation.executor import Executor, launch_detached
from src.mediation.wiring import build

logger = logging.getLogger(__name__)

#: Virtual user number to principal. Kept in the harness's own rows; the executor does not know it.
Identity = Callable[[int], str]
Transport = Callable[[Executor, str, str, dict[str, Any]], Awaitable[Any]]
Job = Callable[[], Awaitable[None]]
JobRunner = Callable[[Job], Awaitable[None]]
#: Run id to the exit code of `christina approve`.
ApprovalActor = Callable[[str], int]


@dataclass(frozen=True)
class Bindings:
    profile: Profile
    identity: Identity
    transport: Transport
    runner: JobRunner
    approval_actor: ApprovalActor


async def _in_process(executor: Executor, node: str, tool: str, args: dict[str, Any]) -> Any:
    return await executor.call(node, tool, args)


async def _run_here(job: Job) -> None:
    await job()


def _operator_at_a_terminal(run_id: str) -> int:
    """Answers the terminal check itself, so it runs only with nothing real behind `approve` (I3)."""
    if cli.launch_detached is launch_detached or cli.build_wiring is build:
        raise RuntimeError("the solo approval actor needs a fake launcher and a fake build_wiring on src.cli")
    return cli.approve(argparse.Namespace(run_id=run_id), is_terminal=lambda: True)


def _refuse(run_id: str) -> int:
    logger.error("approval refused for %s: no team approval carrier before V2-O12", run_id)
    return 2


BINDINGS: Mapping[str, Bindings] = {
    "solo": Bindings(
        profile="solo", identity=lambda _user: "operator", transport=_in_process, runner=_run_here,
        approval_actor=_operator_at_a_terminal,
    ),
    "team": Bindings(
        profile="team", identity=lambda user: f"user-{user + 1}", transport=_in_process, runner=_run_here,
        approval_actor=_refuse,
    ),
}
