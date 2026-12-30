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
from dataclasses import dataclass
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


def external_configs(home: Path) -> set[Path]:
    """Include possible discovery paths, even when a closer file shadows one."""
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    candidates: set[Path] = set()
    cargo = Path(os.environ.get("CARGO_HOME", home / ".cargo"))
    soldr = Path(os.environ.get("SOLDR_HOME", home / ".soldr"))
    for directory in [cargo, soldr, *(parent / ".cargo" for parent in ROOT.parents)]:
        candidates.update(directory / name for name in ("config", "config.toml"))

    # Clippy starts at its override or the crate manifest and walks upward.
    # Resolve relative overrides from both the workspace and member roots.
    search = set(ROOT.parents)
    for key in ("CLIPPY_CONF_DIR", "CARGO_MANIFEST_DIR"):
        if value := os.environ.get(key):
            for base in (ROOT, ROOT / "bindings", ROOT / "dylint"):
                start = (base / value).resolve()
                search.update((start, *start.parents))
    for directory in search:
        candidates.update(directory / name for name in ("clippy.toml", ".clippy.toml"))
    for directory in (*ROOT.parents, home, xdg / "rustfmt"):
        candidates.update(
            directory / name for name in ("rustfmt.toml", ".rustfmt.toml")
        )
    for directory in (*ROOT.parents, xdg / "ruff"):
        candidates.update(
            directory / name
            for name in (
                "ruff.toml",
                ".ruff.toml",
                "pyproject.toml",
                ".ignore",
                ".gitignore",
            )
        )
    candidates.add(xdg / "git" / "ignore")

    files = set()
    for path in candidates:
        try:
            path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        files.add(path)
    return files


@dataclass(frozen=True)
class SourceTree:
    files: set[Path]
    topology: str


def source_tree() -> SourceTree:
    files: set[Path] = set()
    digest = hashlib.sha256()
    for directory, dirs, names in os.walk(ROOT, onerror=raise_error):
        # Ruff classifies imports using even empty namespace directories.
        digest.update(os.fsencode(directory) + b"\0")
        dirs.sort()
        if Path(directory) in (ROOT, ROOT / "src"):
            for name in dirs:
                if name in OUTPUTS and name.isidentifier():
                    digest.update(os.fsencode(Path(directory) / name) + b"\0")
        dirs[:] = [name for name in dirs if name not in OUTPUTS]
        if any((Path(directory) / name).is_symlink() for name in dirs):
            raise OSError("linked directory")
        files.update(Path(directory) / name for name in names)

    # A new module file also changes how unchanged imports are classified.
    for path in sorted(files):
        if path.suffix in {".py", ".pyi"}:
            digest.update(os.fsencode(path) + b"\0")
    return SourceTree(files, digest.hexdigest())


def fingerprint() -> str:
    tree = source_tree()
    files = tree.files
    # Include tracked files even under output directories.
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT, timeout=15)
    files.update(ROOT / os.fsdecode(name) for name in tracked.split(b"\0") if name)
    digest = hashlib.sha256(tracked)
    digest.update(tree.topology.encode())
    home = Path.home()
    files.update(external_configs(home))
    # A linked worktree has a gitfile pointing at shared metadata.
    exclude = ROOT / os.fsdecode(
        subprocess.check_output(
            ["git", "rev-parse", "--git-path", "info/exclude"], cwd=ROOT, timeout=15
        ).rstrip(b"\n")
    )
    if exclude.is_file():
        files.add(exclude)
    for tool in ("soldr", "uv", "uvx", "dylint-link", "cargo-dylint", "ruff"):
        resolved = shutil.which(tool)
        if resolved:
            files.add(Path(resolved).resolve())
    files.add(Path(sys.executable).resolve())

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


def lint_environment(cache: Path) -> dict[str, str]:
    env = os.environ.copy()
    # Ruff's per-file cache can replay I001 across package discovery changes.
    # Partition it by topology, retaining reuse across ordinary content edits.
    try:
        topology = source_tree().topology
        env["RUFF_CACHE_DIR"] = str(cache / "ruff" / topology)
    except OSError:
        env["RUFF_NO_CACHE"] = "true"

    # Soldr 0.9.70 replays Clippy even after an external clippy.toml edit.
    # Only with external lint policy, require fresh verdicts on a wrapper miss.
    try:
        external = external_configs(Path.home())
        needs_fresh = any(
            path.name.lstrip(".") in {"clippy.toml", "rustfmt.toml"}
            and not path.is_relative_to(ROOT)
            for path in external
        )
    except (OSError, RuntimeError):
        needs_fresh = True
    if needs_fresh:
        env["SOLDR_VERDICTS"] = "off"
    return env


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
    with tempfile.TemporaryDirectory() as scratch:
        env = lint_environment(marker.parent if marker else Path(scratch))
        rc = subprocess.run(
            COMMAND, cwd=ROOT, env=env, timeout=600, check=False
        ).returncode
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
