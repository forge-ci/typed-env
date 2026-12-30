#!/usr/bin/env python3
"""Reuse a successful Soldr check within a private lint session."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMMAND = ["soldr", "lint", "--check"]
OUTPUTS = {
    ".git",
    ".cache",
    ".venv",
    "target",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
}


def fingerprint() -> str:
    # Include tracked files even under output directories, plus new and ignored
    # sources/configs. Never follow a checkout symlink into an unbounded tree.
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT, timeout=15)
    files = {ROOT / os.fsdecode(name) for name in tracked.split(b"\0") if name}
    for directory, dirs, names in os.walk(ROOT, onerror=raise_error):
        dirs[:] = [name for name in dirs if name not in OUTPUTS]
        if any((Path(directory) / name).is_symlink() for name in dirs):
            raise OSError("linked directory")
        files.update(Path(directory) / name for name in names)

    home = Path.home()
    cargo = Path(os.environ.get("CARGO_HOME", home / ".cargo"))
    soldr = Path(os.environ.get("SOLDR_HOME", home / ".soldr"))
    for directory in [cargo, soldr, *(parent / ".cargo" for parent in ROOT.parents)]:
        for name in ("config", "config.toml"):
            path = directory / name
            if path.is_file():
                files.add(path)
    for tool in ("soldr", "uv", "uvx", "dylint-link", "cargo-dylint", "ruff"):
        resolved = shutil.which(tool)
        if resolved:
            files.add(Path(resolved).resolve())
    files.add(Path(sys.executable).resolve())

    digest = hashlib.sha256(tracked)
    digest.update(
        json.dumps([COMMAND, str(ROOT), dict(os.environ)], sort_keys=True).encode()
    )
    for path in sorted(files):
        if path.is_symlink() or not path.is_file():
            raise OSError("unsupported lint input")
        digest.update(os.fsencode(path) + b"\0")
        digest.update(str(path.stat().st_mode).encode() + b"\0")
        with path.open("rb") as stream:
            content = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                content.update(chunk)
            digest.update(content.digest())
    return digest.hexdigest()


def raise_error(error: OSError) -> None:
    raise error


def marker_path() -> Path | None:
    private = os.environ.get("TYPED_ENV_LINT_DIR")
    if private:
        directory = Path(private)
    elif os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
        # Only the job can allocate its fresh private directory.
        return None
    else:
        directory = Path.home() / ".cache" / "typed-env-lint"
    if (
        not hasattr(os, "getuid")
        or not directory.is_absolute()
        or directory.resolve().is_relative_to(ROOT)
    ):
        return None
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.stat()
    if directory.is_symlink() or info.st_mode & 0o077 or info.st_uid != os.getuid():
        return None
    marker = directory / "success"
    if marker.is_symlink() or (
        marker.exists() and (not marker.is_file() or marker.stat().st_nlink != 1)
    ):
        return None
    return marker


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-cache", action="store_true")
    options = parser.parse_args(argv)
    marker = None
    before = None
    try:
        marker = marker_path()
        if marker:
            if not options.no_cache:
                before = fingerprint()
                if marker.is_file() and marker.read_bytes() == before.encode():
                    print("soldr lint --check: cache hit", flush=True)
                    return 0
            marker.write_text("")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        marker = None

    print("$ soldr lint --check", flush=True)
    rc = subprocess.run(COMMAND, cwd=ROOT, timeout=600, check=False).returncode
    if rc == 0 and marker and before:
        try:
            if fingerprint() == before:
                with tempfile.NamedTemporaryFile(
                    dir=marker.parent, delete=False
                ) as output:
                    output.write(before.encode())
                os.replace(output.name, marker)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            pass  # Cache unavailable. The actual check still determines success.
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
