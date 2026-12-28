import json
import sys
import tempfile
import unittest
from pathlib import Path

if sys.version_info < (3, 11):
    raise unittest.SkipTest("schema tooling uses Python 3.11 tomllib")

from tools.generate import SOURCE, load, load_schema, main, render


class Generator(unittest.TestCase):
    def test_drift(self):
        for path, contents in render(SOURCE.read_bytes()).items():
            self.assertEqual(path.read_bytes(), contents.encode())

    def test_reject_ambiguous_or_ungranted_schema(self):
        for before, after in (
            (b"read_write", b"read"),
            (b"compiler", b"unknown"),
            (b"cache-test-bins", b"disable"),
            (b"false", b"0"),
            (b"bool", b"path"),
        ):
            with self.assertRaises(ValueError):
                load(SOURCE.read_bytes().replace(before, after))

    def test_custom_schema_cli_generation(self):
        custom_toml = (
            "schema_version = 1\n"
            'contract = "0.1"\n'
            'component = "ForgeEnv"\n'
            'prefix = "FORGE_"\n'
            "\n"
            "[key.IN_CONTAINER]\n"
            'type = "bool"\n'
            "default = false\n"
            'flag = "in-container"\n'
            'help = "Running inside the glibc floor container."\n'
        ).encode()
        schema = load_schema(custom_toml)
        self.assertEqual(schema.component, "ForgeEnv")
        self.assertEqual(schema.prefix, "FORGE_")
        self.assertEqual(len(schema.keys), 1)
        self.assertEqual(schema.keys[0].name, "FORGE_IN_CONTAINER")
        self.assertEqual(schema.keys[0].suffix, "IN_CONTAINER")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            schema_path = root / "forge.toml"
            out_dir = root / "out"
            schema_path.write_bytes(custom_toml)

            main(["--schema", str(schema_path), "--out-dir", str(out_dir)])
            main(["--schema", str(schema_path), "--out-dir", str(out_dir), "--check"])

            py_text = (out_dir / "python/typed_env/generated.py").read_text(
                encoding="utf-8"
            )
            self.assertIn("class ForgeEnv(Enum):", py_text)
            self.assertIn('IN_CONTAINER = "FORGE_IN_CONTAINER"', py_text)

            env_json = json.loads(
                (out_dir / "docs/env.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(env_json), 1)
            self.assertEqual(env_json[0]["name"], "FORGE_IN_CONTAINER")
            self.assertEqual(env_json[0]["symbol"], "InContainer")
