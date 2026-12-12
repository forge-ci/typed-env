import unittest
from importlib import import_module
from importlib.machinery import EXTENSION_SUFFIXES
from importlib.metadata import distribution


class Wheel(unittest.TestCase):
    def test_native_module(self):
        module = import_module("typed_env._native")
        self.assertTrue(str(module.__file__).endswith(tuple(EXTENSION_SUFFIXES)))
        metadata = distribution("forge-typed-env").read_text("WHEEL") or ""
        self.assertIn("Tag: cp310-abi3-", metadata)
        self.assertIn("Generator: soldr ", metadata)
