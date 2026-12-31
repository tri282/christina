"""Container roles: `server` and `worker` are placeholders, `cli` is the christina CLI."""

from __future__ import annotations

import logging
import os
import signal
import sys
from types import FrameType

logger = logging.getLogger("christina.deploy")


def _stop(signum: int, frame: FrameType | None) -> None:
    sys.exit(0)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    role, *rest = argv or [""]
    if role == "cli":
        os.execv(sys.executable, [sys.executable, "-m", "src.cli", *rest])
    if role not in ("server", "worker"):
        logger.error("unknown role %r: expected server, worker or cli", role)
        return 2
    # PID 1 in a container ignores SIGTERM unless it installs a handler.
    signal.signal(signal.SIGTERM, _stop)
    logger.info("%s placeholder waiting", role)
    while True:
        signal.pause()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
