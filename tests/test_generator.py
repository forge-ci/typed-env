import sys
import unittest

if sys.version_info < (3, 11):
    raise unittest.SkipTest("schema tooling uses Python 3.11 tomllib")

from tools.generate import SOURCE, load, render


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
