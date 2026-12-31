"""Count `.env*` files and a planted canary in a `podman save` archive, layer by layer."""

from __future__ import annotations

import argparse
import gzip
import io
import json
import logging
import sys
import tarfile
from compression import zstd
from pathlib import Path, PurePosixPath
from typing import TypedDict

logger = logging.getLogger("christina.deploy")


class Report(TypedDict):
    layers: int
    #: Declared by the image's manifest but not read as a tar.
    unread_layers: list[str]
    env_files: list[str]
    canary_hits: list[str]


def _decompress(data: bytes) -> bytes:
    if data.startswith(b"\x1f\x8b"):
        return gzip.decompress(data)
    if data.startswith(b"\x28\xb5\x2f\xfd"):
        return zstd.decompress(data)
    return data


def _member_names(data: bytes) -> list[str] | None:
    """The file names in a layer, or None when the blob is not a tar (config, manifest)."""
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as layer:
            return layer.getnames()
    except tarfile.ReadError:
        return None


def _is_env_file(name: str) -> bool:
    # `.wh.<name>` marks a file deleted by a later layer: it was in the image all the same.
    return PurePosixPath(name).name.removeprefix(".wh.").startswith(".env")


def scan(archive: Path, canary: str) -> Report:
    report: Report = {"layers": 0, "unread_layers": [], "env_files": [], "canary_hits": []}
    declared: set[str] = set()
    read: set[str] = set()
    with tarfile.open(archive) as image:
        for member in image:
            # A docker-archive also links each layer under a second name.
            if not member.isfile():
                continue
            blob = image.extractfile(member)
            assert blob is not None
            data = _decompress(blob.read())
            if canary.encode() in data:
                report["canary_hits"].append(member.name)
            if member.name == "manifest.json":
                declared = {layer for entry in json.loads(data) for layer in entry["Layers"]}
            names = _member_names(data)
            if names is None:
                continue
            report["layers"] += 1
            read.add(member.name)
            report["env_files"] += [f"{member.name}: {name}" for name in names if _is_env_file(name)]
    report["unread_layers"] = sorted(declared - read)
    if not declared:
        logger.error("no manifest.json layer list: not a `podman save` archive")
        report["unread_layers"] = ["manifest.json"]
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--canary", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    report = scan(args.archive, args.canary)
    logger.info(json.dumps(report, indent=2))
    return 1 if report["unread_layers"] or report["env_files"] or report["canary_hits"] else 0


if __name__ == "__main__":
    sys.exit(main())
