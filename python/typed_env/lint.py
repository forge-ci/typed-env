"""Pilot ENV-002 checker for Python sources outside the runtime."""

import ast
import sys
from pathlib import Path

_RAW = {
    "os.environ",
    "os.environb",
    "os.getenv",
    "os.getenvb",
    "os.putenv",
    "os.unsetenv",
    "os.reload_environ",
}
_SPAWN = {
    "subprocess.Popen",
    "subprocess.run",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "asyncio.create_subprocess_exec",
    "asyncio.create_subprocess_shell",
}


def violations(source: str) -> list[int]:
    tree = ast.parse(source)
    aliases: dict[str, str] = {}
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.asname:
                    aliases[item.asname] = item.name
        if isinstance(node, ast.ImportFrom) and node.module:
            for item in node.names:
                name = f"{node.module}.{item.name}"
                aliases[item.asname or item.name] = name
                if name in _RAW:
                    lines.add(node.lineno)

    def resolve(expr: ast.expr) -> str:
        if isinstance(expr, ast.Name):
            return aliases.get(expr.id, expr.id)
        if isinstance(expr, ast.Attribute):
            return f"{resolve(expr.value)}.{expr.attr}"
        return ""

    for node in ast.walk(tree):
        if isinstance(node, (ast.Name, ast.Attribute)) and resolve(node) in _RAW:
            lines.add(node.lineno)
        if isinstance(node, ast.Call) and resolve(node.func) in _SPAWN:
            for kw in node.keywords:
                if kw.arg == "env" and not (
                    isinstance(kw.value, ast.Call)
                    and isinstance(kw.value.func, ast.Attribute)
                    and kw.value.func.attr == "export"
                ):
                    lines.add(kw.lineno)
    return sorted(lines)


def main() -> None:
    if not sys.argv[1:]:
        raise SystemExit("pass Python source paths")
    failed = False
    for path in sys.argv[1:]:
        for line in violations(Path(path).read_text(encoding="utf-8")):
            print(f"{path}:{line}: ENV-002 use Snapshot or ChildEnv")
            failed = True
    raise SystemExit(int(failed))


if __name__ == "__main__":
    main()
