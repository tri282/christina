"""Run-scoped correlation ids and the logging filter that stamps them on every record.

Vendored from `../mitya/src/observability.py:1-60,174-217` with OTel and the tenant plane stripped,
`request_id` renamed `run_id`, and `node`/`worker_idx` added (D16, D18). ContextVars rather than
threaded parameters: the ingest graph's nodes are called from the CLI, the MCP server and the eval
harness, and a module global would misattribute once P1 fans out.
"""

from __future__ import annotations

import contextvars
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

NO_RUN = "-"
NO_NODE = "-"
NO_WORKER = "-"

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s [%(run_id)s] [%(node)s/%(worker_idx)s]: %(message)s"

_run_id: contextvars.ContextVar[str] = contextvars.ContextVar("run_id", default=NO_RUN)
_node: contextvars.ContextVar[str] = contextvars.ContextVar("node", default=NO_NODE)
_worker_idx: contextvars.ContextVar[str] = contextvars.ContextVar("worker_idx", default=NO_WORKER)


def new_run_id() -> str:
    """Mint a run id: 32 lowercase hex, 128 random bits."""
    return uuid.uuid4().hex


def current_run_id() -> str:
    return _run_id.get()


def set_run_id(run_id: str) -> contextvars.Token[str]:
    return _run_id.set(run_id)


def reset_run_id(token: contextvars.Token[str]) -> None:
    _run_id.reset(token)


def current_node() -> str:
    return _node.get()


def set_node(node: str) -> contextvars.Token[str]:
    return _node.set(node)


def reset_node(token: contextvars.Token[str]) -> None:
    _node.reset(token)


def current_worker_idx() -> str:
    return _worker_idx.get()


def set_worker_idx(idx: int | None) -> contextvars.Token[str]:
    return _worker_idx.set(NO_WORKER if idx is None else str(idx))


def reset_worker_idx(token: contextvars.Token[str]) -> None:
    _worker_idx.reset(token)


@contextmanager
def scope(*, run_id: str | None = None, node: str | None = None, worker_idx: int | None = None) -> Iterator[None]:
    """Set the given ids for the duration of the block and restore them after, whatever happens.

    Every graph node runs inside one; setting the vars by hand leaks them into the next node.
    """
    tokens = [
        _run_id.set(run_id) if run_id is not None else None,
        _node.set(node) if node is not None else None,
        _worker_idx.set(NO_WORKER if worker_idx is None else str(worker_idx)) if worker_idx is not None else None,
    ]
    try:
        yield
    finally:
        for var, token in zip((_run_id, _node, _worker_idx), tokens, strict=True):
            if token is not None:
                var.reset(token)


class RunIdFilter(logging.Filter):
    """Attach the current run id, node and worker index to every record reaching a handler.

    Installed on the handler, not on one logger: third-party records reach the same handler and
    would otherwise KeyError against LOG_FORMAT.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = current_run_id()
        record.node = current_node()
        record.worker_idx = current_worker_idx()
        return True


def configure_logging(level: int = logging.INFO) -> None:
    """basicConfig plus the filter on every existing handler. Idempotent."""
    logging.basicConfig(level=level, format=LOG_FORMAT)
    formatter = logging.Formatter(LOG_FORMAT)
    handlers = list(logging.getLogger().handlers)
    for name in list(logging.root.manager.loggerDict):
        handlers += getattr(logging.getLogger(name), "handlers", [])
    for handler in handlers:
        if not any(isinstance(f, RunIdFilter) for f in handler.filters):
            handler.addFilter(RunIdFilter())
        handler.setFormatter(formatter)
