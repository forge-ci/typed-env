import argparse
import os
import unittest
from pathlib import Path
from typing import cast

from typed_env import ChildEnv, Snapshot, Zccache, add_flags

VECTORS = Path(__file__).resolve().parents[1] / "vectors/boolean.tsv"


class Contract(unittest.TestCase):
    def test_rejects_raw_keys_and_untyped_values(self):
        raw = cast(Zccache, "ZCCACHE_CACHE_TEST_BINS")
        child = ChildEnv()
        with self.assertRaises(TypeError):
            Snapshot({}).get(raw)
        with self.assertRaises(TypeError):
            child.set(raw, True)
        with self.assertRaises(TypeError):
            child.set(Zccache.CACHE_TEST_BINS, cast(bool, "false"))
        self.assertEqual(child.export(), {})

    def test_explicit_false_overrides_true(self):
        parser = argparse.ArgumentParser()
        add_flags(parser)
        cli = parser.parse_args(["--disable", "false"])
        self.assertFalse(Snapshot({"ZCCACHE_DISABLE": "1"}, cli).get(Zccache.DISABLE))

    def test_existing_argument_parser(self):
        parser = argparse.ArgumentParser(exit_on_error=False)
        parser.add_argument("--project", required=True)
        parser.add_argument("--other", dest="DISABLE", default=False)
        add_flags(parser)
        self.assertIn("--cache-test-bins", parser.format_help())
        args = parser.parse_args(["--project", "example", "--cache-test-bins", "1"])
        self.assertEqual(args.project, "example")
        snapshot = Snapshot(
            {"ZCCACHE_DISABLE": "1", "ZCCACHE_CACHE_TEST_BINS": "0"}, args
        )
        self.assertTrue(snapshot.get(Zccache.DISABLE))
        self.assertTrue(snapshot.get(Zccache.CACHE_TEST_BINS))
        with self.assertRaises(argparse.ArgumentError):
            parser.parse_args(["--project", "example", "--disable", "typo"])

    @unittest.skipUnless(os.name == "posix", "POSIX surrogate escape")
    def test_bytes(self):
        raw = os.fsdecode(bytes([255]))
        self.assertFalse(Snapshot({"OTHER": raw}).get(Zccache.DISABLE))
        with self.assertRaisesRegex(ValueError, "^ZCCACHE_DISABLE$"):
            Snapshot({"ZCCACHE_DISABLE": raw})

    def test_two_clients(self):
        for enabled in (True, False):
            child = ChildEnv()
            child.set(Zccache.CACHE_TEST_BINS, enabled)
            result = Snapshot(child.export())
            self.assertIs(result.get(Zccache.CACHE_TEST_BINS), enabled)
            self.assertFalse(result.get(Zccache.DISABLE))

    def test_shared_vectors_and_round_trip(self):
        for row in VECTORS.read_text().splitlines():
            raw, expected = row.split("\t")
            with self.subTest(raw=raw):
                source = {"ZCCACHE_CACHE_TEST_BINS": raw}
                if expected == "error":
                    with self.assertRaises(ValueError):
                        Snapshot(source)
                else:
                    child = ChildEnv()
                    key = Zccache.CACHE_TEST_BINS
                    child.set(key, Snapshot(source).get(key))
                    self.assertIs(Snapshot(child.export()).get(key), expected == "true")

    def test_cli_and_isolation(self):
        parser = argparse.ArgumentParser()
        add_flags(parser)
        source = {"ZCCACHE_DISABLE": "bad", "SECRET": "do not copy"}
        snapshot = Snapshot(source, parser.parse_args(["--disable", "true"]))
        source.clear()
        self.assertTrue(snapshot.get(Zccache.DISABLE))
        child = ChildEnv()
        with self.assertRaises(PermissionError):
            child.set(Zccache.DISABLE, True)
        with self.assertRaises(PermissionError):
            child.remove(Zccache.DISABLE)
        child.set(Zccache.CACHE_TEST_BINS, False)
        self.assertEqual(child.export(), {"ZCCACHE_CACHE_TEST_BINS": "0"})
        child.remove(Zccache.CACHE_TEST_BINS)
        self.assertEqual(child.export(), {})

    def test_aggregate_redacted(self):
        with self.assertRaises(ValueError) as caught:
            Snapshot({key.value: "secret" for key in Zccache})
        self.assertEqual(
            str(caught.exception), "ZCCACHE_CACHE_TEST_BINS, ZCCACHE_DISABLE"
        )

    def test_case_collision(self):
        source = {"ZCCACHE_DISABLE": "1", "zccache_disable": "0"}
        with self.assertRaises(ValueError):
            Snapshot(source, windows=True)
        self.assertTrue(Snapshot(source, windows=False).get(Zccache.DISABLE))
