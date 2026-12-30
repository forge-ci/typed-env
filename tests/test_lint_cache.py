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
            HOME=str(base),
            XDG_CONFIG_HOME=str(base / ".config"),
            CARGO_HOME=str(base / ".cargo"),
            SOLDR_HOME=str(base / ".soldr"),
            TYPED_ENV_LINT_DIR=str(self.cache),
            PATH=f"{base}{os.pathsep}{os.environ['PATH']}",
            RUNS=str(self.runs),
        )
        self.source = self.root / "dylint/src/lib.rs"
        self.source.parent.mkdir(parents=True)
        self.source.write_text("yes")

    def check(self, count: int, *args: str, status: int = 0) -> str:
        result = subprocess.run(
            [sys.executable, "tools/lint.py", *args],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertEqual(len(self.runs.read_text().splitlines()), count)
        return result.stdout

    def test_ci_reuse_and_failure(self) -> None:
        # Exercise the supported policy without inheriting checkout overrides.
        (self.root / "pyproject.toml").write_text(
            '[tool.ruff]\ntarget-version = "py310"\n'
            'extend-exclude = ["python/typed_env/generated.py"]\n'
            '[tool.ruff.lint]\nselect = ["E4", "E7", "E9", "F", "I"]\n'
        )
        self.check(1)
        self.assertIn("soldr lint --check: cache hit", self.check(1))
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

    def test_external_clippy_config(self) -> None:
        self.tool.write_text(
            self.tool.read_text().replace(
                "exit 0",
                'test "$SOLDR_VERDICTS" = off && grep -q bad "$PROBE" && exit 7\nexit 0',
            )
        )
        external = self.root.parent / "config"
        nested = external / "nested"
        nested.mkdir(parents=True)
        for i, (config, override) in enumerate(
            (
                (external / "clippy.toml", external),
                (external / ".clippy.toml", nested),
                (self.root.parent / ".clippy.toml", None),
            )
        ):
            with self.subTest(path=config):
                if override:
                    self.env["CLIPPY_CONF_DIR"] = str(override)
                else:
                    self.env.pop("CLIPPY_CONF_DIR", None)
                self.env["PROBE"] = str(config)
                config.write_text("msrv = '1.85'\n")
                self.check(2 * i + 1)
                self.check(2 * i + 1)
                config.write_text("msrv = 'bad!'\n")
                self.check(2 * i + 2, status=7)

    def test_ruff_import_discovery(self) -> None:
        (self.root / "pyproject.toml").write_text('[tool.ruff.lint]\nselect = ["I"]\n')
        imports = self.root / "example.py"
        imports.write_text("import assets\nimport thirdparty\n")
        self.use_ruff()
        (self.root / "src").mkdir()
        self.check(1)
        self.check(1)
        for i, parent in enumerate((self.root, self.root / "src")):
            with self.subTest(parent=parent):
                assets = parent / "assets"
                assets.mkdir()
                self.assertIn("I001", self.check(2 + 3 * i, status=1))
                (assets / "README.md").touch()
                self.assertIn("I001", self.check(3 + 3 * i, status=1))
                assets.rename(self.root.parent / f"removed{i}")
                self.check(4 + 3 * i)
                self.check(4 + 3 * i)

        # Prime a success with an empty first-party directory. Removing it
        # must now invalidate the reverse classification as well.
        imports.write_text("import thirdparty\n\nimport assets\n")
        assets = self.root / "assets"
        assets.mkdir()
        self.check(8)
        self.check(8)
        (assets / "README.md").touch()
        self.check(9)
        self.check(9)
        assets.rename(self.root.parent / "removed-package")
        self.assertIn("I001", self.check(10, status=1))

    def test_external_git_excludes(self) -> None:
        metadata = self.root.parent / "metadata"
        (self.root / ".git").rename(metadata)
        (self.root / ".git").write_text(f"gitdir: {metadata}\n")
        self.check(1)
        self.check(1)
        (metadata / "info" / "exclude").write_text("example.py\n")
        self.check(2)

    def use_ruff(self, flags: str = "--select I001") -> None:
        self.env["PATH"] = os.pathsep.join(
            [str(self.tool.parent), str(Path(sys.executable).parent), self.env["PATH"]]
        )
        self.tool.write_text(
            self.tool.read_text().replace(
                "exit 0", f"exec ruff check {flags} example.py"
            )
        )

    def test_ruff_restored_timestamp(self) -> None:
        self.use_ruff()
        source = self.root / "example.py"
        source.write_text("import os\nimport sys\n")
        stamp = source.stat()
        self.check(1)
        self.check(1)
        source.write_text("import sys\nimport os\n")
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertIn("I001", self.check(2, status=1))

    def test_inherited_ruff_policy(self) -> None:
        self.use_ruff("")
        (self.root / "example.py").write_text("import sys\nimport os\n")
        (self.root / "pyproject.toml").write_text(
            '[tool.ruff]\nextend = "../base.toml"\n'
        )
        (self.root.parent / "base.toml").write_text('extend = "policy.toml"\n')
        policy = self.root.parent / "policy.toml"
        policy.write_text('lint.select = ["E4"]\n')
        self.check(1)
        self.check(1)
        policy.write_text('lint.select = ["I001"]\n')
        self.assertIn("I001", self.check(2, status=1))

    def test_cargo_clippy_policy(self) -> None:
        cargo = self.root / ".cargo"
        cargo.mkdir()
        (cargo / "config.toml").write_text(
            '[env]\nCLIPPY_CONF_DIR = { value = "../policy", relative = true, force = true }\n'
        )
        policy = self.root.parent / "policy" / "clippy.toml"
        policy.parent.mkdir()
        self.tool.write_text(
            self.tool.read_text().replace(
                "exit 0",
                'test "$SOLDR_VERDICTS" = off && grep -q bad ../policy/clippy.toml && exit 7\nexit 0',
            )
        )
        policy.write_text("msrv = '1.85'\n")
        self.check(1)
        policy.write_text("msrv = 'bad!'\n")
        self.check(2, status=7)

    def test_external_ruff_source_root(self) -> None:
        self.use_ruff()
        external = self.root.parent / "external"
        external.mkdir()
        (self.root / "pyproject.toml").write_text(
            '[tool.ruff]\nsrc = ["../external"]\n'
        )
        (self.root / "example.py").write_text("import assets\nimport thirdparty\n")
        self.check(1)
        package = external / "assets"
        package.mkdir()
        self.assertIn("I001", self.check(2, status=1))
        package.rename(external / "unrelated")
        self.check(3)
        self.check(4)

    def test_inherited_ruff_source_root(self) -> None:
        self.use_ruff()
        external = self.root.parent / "dependencies"
        external.mkdir()
        package = external / "assets"
        package.mkdir()
        (self.root / "ruff.toml").write_text('extend = "../base.toml"\n')
        (self.root.parent / "base.toml").write_text(f'src = ["{external}"]\n')
        (self.root / "example.py").write_text("import thirdparty\n\nimport assets\n")
        self.check(1)
        package.rename(external / "unrelated")
        self.assertIn("I001", self.check(2, status=1))

    def test_ci_uncached_fallback(self) -> None:
        cargo = self.root / ".cargo"
        cargo.mkdir()
        (cargo / "config.toml").write_text('[env]\nCLIPPY_CONF_DIR = "../policy"\n')
        self.check(1)
        self.check(2)
        self.source.write_text("bad")
        self.check(3, status=9)
