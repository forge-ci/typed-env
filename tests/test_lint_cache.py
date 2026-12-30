"""Regression tests for #9. Exercise the actual CLI with a counting Soldr."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.lint import SUPPORTED_PYTHON


class LintCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.root = base / "repo"
        self.root.mkdir()
        (self.root / "pyproject.toml").write_text(SUPPORTED_PYTHON)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, timeout=10)
        (self.root / "tools").mkdir()
        shutil.copy("tools/lint.py", self.root / "tools")
        # Exercise the same extra-command contract independently of local overrides.
        (self.root / "Cargo.toml").write_text(
            "[workspace.metadata.soldr.lint]\n"
            'steps = ["fmt", "clippy", "dylint", "python"]\n'
            'extra = [["uvx", "--from", "https://github.com/forge-ci/pyrighter/releases/download/v0.4.0/pyrighter-0.4.0-py3-none-any.whl", "pyrighter"]]\n'
        )
        self.uvx = base / "uvx"
        self.uvx.write_text('#!/bin/sh\ntest "$3" = pyrighter\n')
        self.uvx.chmod(0o700)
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
            timeout=60,
            check=False,
        )
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertEqual(len(self.runs.read_text().splitlines()), count)
        return result.stdout

    def test_ci_reuse_and_failure(self) -> None:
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
            (self.root / name).write_text(
                "# changed\n" + (SUPPORTED_PYTHON if name == "pyproject.toml" else "")
            )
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
        self.use_ruff()
        imports = self.root / "example.py"
        imports.write_text("import assets\nimport thirdparty\n")
        self.check(1)
        for i, parent in enumerate((self.root, self.root / "src")):
            assets = parent / "assets"
            assets.mkdir(parents=True)
            self.check(1 + 2 * i)
            (assets / "README.md").touch()
            self.check(2 + 2 * i)
            assets.rename(self.root.parent / f"removed{i}")
            self.check(3 + 2 * i)
        # A forced check must agree with the cached classification.
        (self.root / "assets").mkdir()
        self.check(6, "--no-cache")
        imports.write_text("import thirdparty\n\nimport assets\n")
        self.assertIn("I001", self.check(7, status=1))

    def test_external_git_excludes(self) -> None:
        metadata = self.root.parent / "metadata"
        (self.root / ".git").rename(metadata)
        (self.root / ".git").write_text(f"gitdir: {metadata}\n")
        self.check(1)
        self.check(1)
        (metadata / "info" / "exclude").write_text("example.py\n")
        self.check(2)

    def use_ruff(self, flags: str = "--select I001", path: str = "example.py") -> None:
        self.env["PATH"] = os.pathsep.join(
            [str(self.tool.parent), str(Path(sys.executable).parent), self.env["PATH"]]
        )
        self.tool.write_text(
            self.tool.read_text().replace("exit 0", f"exec ruff check {flags} {path}")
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
        self.check(2)
        policy.write_text('lint.select = ["I001"]\n')
        self.assertIn("I001", self.check(3, status=1))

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

    def test_git_global_excludes(self) -> None:
        self.use_ruff(path="--exclude tools .")
        (self.root / "pyproject.toml").write_text('[tool.ruff.lint]\nselect = ["I"]\n')
        (self.root / "example.py").write_text("import sys\nimport os\n")
        excludes = self.root.parent / "external-ignore"
        (self.root.parent / ".gitconfig").write_text(
            f"[core]\nexcludesFile = {excludes}\n"
        )
        excludes.write_text("example.py\n")
        self.check(1)
        excludes.write_text("")
        self.assertIn("I001", self.check(2, status=1))

    def test_nested_project_target(self) -> None:
        self.use_ruff(path="python")
        shutil.copy(".gitignore", self.root)
        package = self.root / "python"
        package.mkdir()
        (package / "ruff.toml").write_text('lint.select = ["I"]\n')
        (package / "example.py").write_text("import target\nimport thirdparty\n")
        self.check(1)
        (package / "target").mkdir()
        self.assertIn("I001", self.check(2, status=1))

    def test_supported_ruff_ignores_global_exclusions(self) -> None:
        self.use_ruff(path=".")
        (self.root / "example.py").write_text("import sys\nimport os\n")
        excludes = self.root.parent / "external-ignore"
        (self.root.parent / ".gitconfig").write_text(
            f"[core]\nexcludesFile = {excludes}\n"
        )
        excludes.write_text("example.py\n")
        self.assertIn("example.py", self.check(1, status=1))

    def use_pyrighter(self) -> None:
        self.env["PATH"] = os.pathsep.join(
            [str(self.tool.parent), str(Path(sys.executable).parent), self.env["PATH"]]
        )
        self.tool.write_text(self.tool.read_text().replace("exit 0", "exec pyrighter"))

        # Use the already installed dev-group wheel instead of downloading it.
        self.uvx.write_text(
            '#!/bin/sh\ntest "$3" = pyrighter || exit 42\nexec pyrighter\n'
        )

    def test_pyrighter_nested_output_inputs(self) -> None:
        shutil.copy(".gitignore", self.root)
        self.use_pyrighter()
        (self.root / "python/typed_env").mkdir(parents=True)
        (self.root / "examples").mkdir()
        folder = self.root / "tests" / "target"
        folder.mkdir(parents=True)
        probe = folder / "probe.py"
        self.check(1)
        self.assertIn("cache hit", self.check(1))

        probe.write_text('answer: int = "wrong"\n')
        self.assertIn("reportAssignmentType", self.check(2, status=1))
        self.assertIn("reportAssignmentType", self.check(3, "--no-cache", status=1))
        probe.write_text("answer: int = 42\n")
        self.check(4)
        self.assertIn("cache hit", self.check(4))
        probe.write_text('answer: int = "bad"\n')
        self.assertIn("reportAssignmentType", self.check(5, status=1))
        probe.write_text("answer: int = 42\n")
        self.check(6)
        probe.rename(self.root.parent / "removed.py")
        self.check(7)
        self.assertIn("cache hit", self.check(7))
        self.check(8, "--no-cache")

    def test_custom_type_discovery_runs_fresh(self) -> None:
        project = self.root / "pyproject.toml"
        project.write_text(SUPPORTED_PYTHON.replace('["python"]', '["../deps"]'))
        self.check(1)
        self.check(2)
        project.write_text(SUPPORTED_PYTHON)
        (self.root / "pyrightconfig.json").write_text("{}")
        self.check(3)
        self.check(4)

    def test_warm_pyrighter_checks_imports_outside_source_roots(self) -> None:
        self.use_pyrighter()
        for name in ("python/typed_env", "tests", "examples", "target"):
            (self.root / name).mkdir(parents=True)
        (self.root / "tests/test_local.py").write_text(
            "from target.probe import answer\nvalue: int = answer\n"
        )
        imported = self.root / "target/probe.py"
        imported.write_text("answer = 42\n")
        self.check(1)
        self.assertIn("cache hit", self.check(1))
        imported.write_text('answer = "wrong"\n')
        self.assertIn("reportAssignmentType", self.check(1, status=1))
        self.assertIn("reportAssignmentType", self.check(2, "--no-cache", status=1))
