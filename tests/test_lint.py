import unittest

from typed_env.lint import violations


class Lint(unittest.TestCase):
    def test_banned(self):
        for source in (
            'import os as sysos; sysos.getenv("x")',
            'from os import environ as e; e["x"] = "0"',
            "import os; os.environ.copy()",
            'from subprocess import run as start; start(["cc"], env={})',
            'import asyncio; asyncio.create_subprocess_exec("cc", env=raw)',
        ):
            with self.subTest(source=source):
                self.assertEqual(violations(source), [1])

    def test_adapter(self):
        self.assertEqual(
            violations("import subprocess; subprocess.run(cmd, env=child.export())"), []
        )
        self.assertEqual(violations("other(env=data)"), [])
