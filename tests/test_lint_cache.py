"""Regression tests for #9. Exercise the actual CLI with a counting Soldr."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class LintCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.root = base / "repo"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, timeout=10)
        (self.root / "tools").mkdir()
        shutil.copy("tools/lint.py", self.root / "tools")
        self.tool = base / "soldr"
        self.tool.write_text(
            "#!/bin/sh\n"
            'test "$*" = "lint --check" || exit 42\n'
            'echo run >> "$RUNS"\n'
            "grep -q bad dylint/src/lib.rs && exit 9\n"
            "exit 0\n"
        )
        self.tool.chmod(0o700)
        self.runs = base / "runs"
        self.cache = base / "private"
        self.cache.mkdir(mode=0o700)
        self.env = dict(
            os.environ,
            CI="true",
            TYPED_ENV_LINT_DIR=str(self.cache),
            PATH=f"{base}{os.pathsep}{os.environ['PATH']}",
            RUNS=str(self.runs),
        )
        self.source = self.root / "dylint/src/lib.rs"
        self.source.parent.mkdir(parents=True)
        self.source.write_text("yes")

    def check(self, count: int, *args: str, status: int = 0) -> None:
        result = subprocess.run(
            [sys.executable, "tools/lint.py", *args],
            cwd=self.root,
            env=self.env,
            timeout=15,
            check=False,
        )
        self.assertEqual(result.returncode, status)
        self.assertEqual(len(self.runs.read_text().splitlines()), count)

    def test_ci_reuse_and_failure(self) -> None:
        self.check(1)
        self.check(1)
        stamp = self.source.stat()
        self.source.write_text("bad")
        os.utime(self.source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.check(2, status=9)
        self.check(3, status=9)
        self.source.write_text("yes")
        self.check(4)
        self.check(5, "--no-cache")

    def test_identity_and_trust(self) -> None:
        self.check(1)
        for count, name in enumerate(
            (
                "Cargo.lock",
                "dylint/Cargo.lock",
                "pyproject.toml",
                "dylint/rust-toolchain.toml",
                "ci-attestations.yml",
            ),
            2,
        ):
            (self.root / name).touch()
            self.check(count)
        self.tool.write_text(self.tool.read_text() + "# upgraded\n")
        self.check(7)
        self.env["RUSTFLAGS"] = "-g"
        self.check(8)
        forged = self.root / ".cache"
        shutil.copytree(self.cache, forged)
        link = self.cache.parent / "link"
        link.symlink_to(forged)
        self.env["TYPED_ENV_LINT_DIR"] = str(link)
        self.check(9)
        self.check(10)
        loop = self.cache.parent / "loop"
        loop.symlink_to(loop)
        self.env["TYPED_ENV_LINT_DIR"] = str(loop)
        self.check(11, "--no-cache")

    def test_fresh_job_and_marker_symlink(self) -> None:
        self.check(1)
        forged = self.root / ".cache"
        shutil.copytree(self.cache, forged)
        original = self.cache.with_name("first")
        self.cache.rename(original)
        self.cache.mkdir(mode=0o700)
        (self.cache / "success").symlink_to(forged / "success")
        self.check(2)
        self.assertEqual(
            (forged / "success").read_bytes(), (original / "success").read_bytes()
        )
        self.env.pop("TYPED_ENV_LINT_DIR")
        self.check(3)
        self.check(4)

    def test_mutation_during_lint_is_uncacheable(self) -> None:
        self.tool.write_text(
            self.tool.read_text().replace("exit 0", "touch Cargo.lock")
        )
        self.check(1)
        self.check(2)
        self.check(2)
