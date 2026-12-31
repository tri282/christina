"""The container skeleton's host-testable parts: env example, entrypoint, image scan. No podman."""

from __future__ import annotations

import importlib
import io
import os
import signal
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from src.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = ROOT / "deploy" / "entrypoint.py"
CANARY = "canary-5b1f0c9e7a2d4e88"


def _example_env() -> dict[str, str]:
    lines = (ROOT / "deploy" / "env.example").read_text().splitlines()
    pairs = [line.partition("=") for line in lines if line and not line.startswith("#")]
    assert all(sep == "=" for _, sep, _ in pairs)
    names = [name for name, _, _ in pairs]
    assert len(names) == len(set(names)), "a setting is listed twice"
    return {name: value for name, _, value in pairs}


def test_env_example_names_every_setting_and_no_other() -> None:
    expected = {f"CHRISTINA_{field.upper()}" for field in Settings.model_fields}
    listed = set(_example_env())
    assert (expected - listed, listed - expected) == (set(), set())


def test_env_example_holds_no_value() -> None:
    assert {name: value for name, value in _example_env().items() if value} == {}


def _run_entrypoint(*args: str) -> subprocess.Popen[str]:
    env = os.environ | {"PYTHONPATH": str(ROOT)}
    return subprocess.Popen(
        [sys.executable, str(ENTRYPOINT), *args],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


@pytest.mark.parametrize("role", ["server", "worker"])
def test_placeholder_logs_waits_and_exits_cleanly_on_sigterm(role: str) -> None:
    process = _run_entrypoint(role)
    try:
        assert process.stderr is not None
        assert role in process.stderr.readline()
        with pytest.raises(subprocess.TimeoutExpired):
            process.wait(timeout=0.3)
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=5) == 0
    finally:
        process.kill()
        process.communicate()


def test_cli_role_runs_the_christina_cli() -> None:
    process = _run_entrypoint("cli", "--help")
    out, _ = process.communicate(timeout=30)
    assert process.returncode == 0
    assert "ingest" in out and "approve" in out


def test_unknown_role_is_refused() -> None:
    process = _run_entrypoint("nonsense")
    _, err = process.communicate(timeout=30)
    assert process.returncode == 2
    assert "unknown role 'nonsense'" in err


def _tar(files: dict[str, bytes], mode: str = "w") -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode=mode) as archive:  # type: ignore[call-overload]
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _scan(tmp_path: Path, blobs: dict[str, bytes]) -> dict[str, object]:
    image = tmp_path / "image.tar"
    image.write_bytes(_tar(blobs))
    scan_image = importlib.import_module("deploy.scan_image")
    return scan_image.scan(image, CANARY)


def _exit_code(tmp_path: Path, blobs: dict[str, bytes]) -> int:
    image = tmp_path / "image.tar"
    image.write_bytes(_tar(blobs))
    return subprocess.run(
        [sys.executable, str(ROOT / "deploy" / "scan_image.py"), str(image), "--canary", CANARY],
        cwd=ROOT, capture_output=True, timeout=30, check=False,
    ).returncode


_CLEAN_LAYER = _tar({"app/src/cli.py": b"x = 1\n"})
_LEAKY_LAYER = _tar({"app/.env": b"KEY=" + b"x" * 4096})


@pytest.mark.parametrize(
    ("blobs", "code"),
    [
        ({"manifest.json": b'[{"Layers": ["a.tar"]}]', "a.tar": _CLEAN_LAYER}, 0),
        ({"manifest.json": b'[{"Layers": ["a.tar"]}]', "a.tar": _LEAKY_LAYER}, 1),
        ({"config.json": b"{}"}, 1),
        ({"a.tar": _CLEAN_LAYER}, 1),
        ({"manifest.json": b'[{"Layers": ["a.tar", "b.tar"]}]', "a.tar": _CLEAN_LAYER}, 1),
        ({"manifest.json": b'[{"Layers": ["a.tar"]}]', "a.tar": _LEAKY_LAYER[:700]}, 1),
    ],
    ids=["clean", "leaky", "no-layer", "no-manifest", "layer-missing", "layer-truncated"],
)
def test_scan_exits_zero_only_when_every_declared_layer_was_read_clean(
    tmp_path: Path, blobs: dict[str, bytes], code: int,
) -> None:
    assert _exit_code(tmp_path, blobs) == code


def test_scan_passes_a_clean_image(tmp_path: Path) -> None:
    report = _scan(tmp_path, {
        "manifest.json": b'[{"Layers": ["layer.tar"]}]', "layer.tar": _CLEAN_LAYER, "config.json": b'{"history": []}',
    })
    assert report == {"layers": 1, "unread_layers": [], "env_files": [], "canary_hits": []}


@pytest.mark.parametrize("mode", ["w", "w:gz", "w:zst"])
def test_scan_finds_an_env_file_and_the_canary_inside_a_layer(tmp_path: Path, mode: str) -> None:
    layer = _tar({"app/.env": f"KEY={CANARY}\n".encode()}, mode)
    report = _scan(tmp_path, {"blobs/sha256/aa": layer})
    assert report["env_files"] == ["blobs/sha256/aa: app/.env"]
    assert report["canary_hits"] == ["blobs/sha256/aa"]


def test_scan_counts_a_deleted_env_file(tmp_path: Path) -> None:
    report = _scan(tmp_path, {"layer.tar": _tar({"app/.wh..env.local": b""})})
    assert report["env_files"] == ["layer.tar: app/.wh..env.local"]


def test_scan_finds_the_canary_in_the_image_config(tmp_path: Path) -> None:
    report = _scan(tmp_path, {"config.json": f'{{"Env": ["K={CANARY}"]}}'.encode()})
    assert report["canary_hits"] == ["config.json"]
