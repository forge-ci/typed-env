#!/usr/bin/env python3
"""Client-side cached `soldr lint --check` runner for forge-ci/typed-env.

Covers BOTH Rust (fmt, clippy) and Python (ruff format, ruff check, pyrighter)
via `[workspace.metadata.soldr.lint]` + `pyproject.toml`, cached client-side with
`zccache fp` two-layer fingerprinting (`.cache/soldr-lint-fp.json`).
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_FILE = ROOT / ".cache" / "soldr-lint-fp.json"
FP_EXTENSIONS = ("rs", "py", "pyi", "toml", "json")
FP_EXCLUDES = (
    ".cache",
    ".git",
    ".venv",
    "target",
    "build",
    "dylint",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
)


def _fp_check(zccache: str) -> int:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    cmd = [zccache, "fp", "--cache-file", str(CACHE_FILE), "check", "--root", str(ROOT)]
    for ext in FP_EXTENSIONS:
        cmd.extend(["--ext", ext])
    for exc in FP_EXCLUDES:
        cmd.extend(["--exclude", exc])
    return subprocess.run(cmd, cwd=ROOT, timeout=30, check=False).returncode


def _fp_mark(zccache: str, ok: bool) -> None:
    verb = "mark-success" if ok else "mark-failure"
    subprocess.run(
        [zccache, "fp", "--cache-file", str(CACHE_FILE), verb],
        cwd=ROOT,
        timeout=30,
        check=False,
    )


def main(argv: list[str]) -> int:
    use_cache = "--no-cache" not in argv and not os.environ.get("CI")
    zccache = shutil.which("zccache") if use_cache else None
    if zccache is not None:
        fp_rc = _fp_check(zccache)
        if fp_rc == 1:
            print("soldr lint --check: cache hit (zccache fp unchanged)", flush=True)
            return 0
        if fp_rc != 0:
            zccache = None

    cmd = ["soldr", "lint", "--check"]
    print(f"$ {shlex.join(cmd)}", flush=True)
    rc = subprocess.run(cmd, cwd=ROOT, timeout=600, check=False).returncode
    if zccache is not None:
        _fp_mark(zccache, rc == 0)
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
