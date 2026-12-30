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

import tomllib

ROOT = Path(__file__).resolve().parent.parent
COMMAND = ["soldr", "lint", "--check"]
# Paths relative to ROOT, never basename globs. In particular, Pyrighter
# walks output-named directories inside its source and import roots.
OUTPUTS = {
    ".git",
    ".cache",
    ".venv",
    "target",
    "dylint/target",
    ".pytest_cache",
    ".ruff_cache",
}


def parse_cargo_indirection(path: Path) -> bool:
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    env = config.get("env", {})
    return "include" in config or not isinstance(env, dict) or "CLIPPY_CONF_DIR" in env


# Keep the fast path limited to the reviewed, filesystem-independent policy.
# A policy change remains valid for Soldr even before reuse is reviewed.
SUPPORTED_PYTHON = """
[tool.ruff]
target-version = "py310"
respect-gitignore = false
extend-exclude = [
    "python/typed_env/generated.py", "target", ".cache", "__pycache__",
    "*.egg-info", "build", ".venv", ".pytest_cache", ".ruff_cache",
]
src = []

[tool.ruff.lint]
select = ["E4", "E7", "E9", "F", "I"]

[tool.ruff.lint.isort]
detect-same-package = false
known-first-party = ["tools", "typed_env"]

[tool.pyrighter]
typeCheckingMode = "basic"
extraPaths = ["python"]
include = ["python/typed_env", "tests", "tools", "examples"]
pythonVersion = "3.11"
"""


def parse_supported_python(path: Path) -> bool:
    with path.open("rb") as stream:
        tool = tomllib.load(stream).get("tool", {})
    supported = tomllib.loads(SUPPORTED_PYTHON)["tool"]
    return (
        isinstance(tool, dict)
        and not (tool.keys() & {"pyright", "basedpyright"})
        and all(tool.get(key) == value for key, value in supported.items())
    )


def parse_warm_check(path: Path) -> list[str]:
    """Only replay the reviewed Soldr extra, never arbitrary manifest commands."""
    with path.open("rb") as stream:
        manifest = tomllib.load(stream)
    try:
        lint = manifest["workspace"]["metadata"]["soldr"]["lint"]
        extra = lint["extra"]
    except (KeyError, TypeError) as exc:
        raise OSError("unknown Soldr lint policy") from exc
    command = [
        "uvx",
        "--from",
        "https://github.com/forge-ci/pyrighter/releases/download/v0.4.0/pyrighter-0.4.0-py3-none-any.whl",
        "pyrighter",
    ]
    if extra != [command] or lint.get("steps") != ["fmt", "clippy", "dylint", "python"]:
        raise OSError("custom Soldr lint policy requires fresh lint")
    return command


def external_configs(home: Path) -> set[Path]:
    """Include possible discovery paths, even when a closer file shadows one."""
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    candidates: set[Path] = set()
    cargo = Path(os.environ.get("CARGO_HOME", home / ".cargo"))
    soldr = Path(os.environ.get("SOLDR_HOME", home / ".soldr"))
    # Cargo can force or relativize overrides and merge included files.
    # Defer indirect policy to Cargo instead of guessing effective values.
    cargo_dirs = {cargo, *(parent / ".cargo" for parent in ROOT.parents)}
    cargo_dirs.update(ROOT / member / ".cargo" for member in ("", "bindings", "dylint"))
    for directory in cargo_dirs:
        for name in ("config", "config.toml"):
            path = directory / name
            if path.is_file() and parse_cargo_indirection(path):
                raise OSError("indirect Cargo lint policy")
            candidates.add(path)
    candidates.update(soldr / name for name in ("config", "config.toml"))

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
    files = set()
    for path in candidates:
        try:
            path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        files.add(path)
    return files


def fingerprint() -> str:
    files: set[Path] = set()
    digest = hashlib.sha256()
    for directory, dirs, names in os.walk(ROOT, onerror=raise_error):
        parent = Path(directory)
        relative = parent.relative_to(ROOT)
        dirs[:] = sorted(
            name for name in dirs if (relative / name).as_posix() not in OUTPUTS
        )
        # Missing include roots can fail type checking even if they were empty.
        if relative.parts and relative.parts[0] in {
            "tests",
            "tools",
            "examples",
            "python",
        }:
            digest.update(os.fsencode(relative) + b"\0")
        if any((parent / name).is_symlink() for name in dirs):
            raise OSError("linked directory")
        files.update(parent / name for name in names)

    # Include tracked files even under output directories.
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT, timeout=15)
    files.update(ROOT / os.fsdecode(name) for name in tracked.split(b"\0") if name)
    digest.update(tracked)
    home = Path.home()
    files.update(external_configs(home))
    project = ROOT / "pyproject.toml"
    policies = {
        p
        for p in files
        if p.name
        in {
            "pyproject.toml",
            "ruff.toml",
            ".ruff.toml",
            "pyrightconfig.json",
            "basedpyrightconfig.json",
            "pyrighterconfig.json",
        }
    }
    if (
        policies != {project}
        or project.is_symlink()
        or not parse_supported_python(project)
    ):
        raise OSError("custom or nested Python policy requires fresh lint")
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
    # Ruff keys unchanged paths by metadata. Isolate restored-mtime edits
    # as well as package layout changes using the existing content key.
    env["RUFF_CACHE_DIR"] = str(cache)

    # Soldr 0.9.70 replays Clippy even after an external clippy.toml edit.
    # Only with external lint policy, require fresh verdicts on a wrapper miss.
    try:
        external = external_configs(Path.home())
        needs_fresh = any(
            path.name.lstrip(".") in {"clippy.toml", "rustfmt.toml"}
            and not path.is_relative_to(ROOT)
            for path in external
        )
    except (OSError, ValueError, RuntimeError):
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
                warm_check = parse_warm_check(ROOT / "Cargo.toml")
                before = fingerprint()
                if marker.is_file() and marker.read_bytes() == before.encode():
                    # Imports can reach ignored build trees or installed packages.
                    # Reuse other checks, but let Pyrighter resolve its full graph.
                    print("$ rechecking Pyrighter imports", flush=True)
                    result = subprocess.run(
                        warm_check, cwd=ROOT, timeout=600, check=False
                    )
                    if result.returncode:
                        marker.write_text("")
                        return result.returncode
                    print("soldr lint --check: cache hit", flush=True)
                    return 0
            marker.write_text("")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        marker = None

    print("$ soldr lint --check", flush=True)
    with tempfile.TemporaryDirectory() as scratch:
        cache = marker.parent / "ruff" / before if marker and before else Path(scratch)
        env = lint_environment(cache)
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
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            pass  # Cache unavailable. The actual check still determines success.
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
