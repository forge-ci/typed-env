# typed-env

Resolve zccache settings once per request, then build an isolated child environment.
Rust owns parsing and permissions. Python 3.10+ calls the same runtime through PyO3.

See [design.md](design.md) for the decisions, [the pilot keys](docs/env.md)
for the supported surface, and [Rust](examples/compiler.rs) and
[Python](examples/compiler.py) for usage. This skeleton has no published packages.

## Local checks

Use Python 3.11+ for the TOML generator. The wheel supports GIL-enabled CPython 3.10+.
Run from the repository root with a fresh virtual environment.

```sh
python3 tools/generate.py --check
soldr cargo test --locked
(cd dylint && soldr cargo test --locked)
soldr wheel
uv pip install target/wheels/*.whl
python -m unittest discover -s tests
python -m typed_env.lint examples/compiler.py
soldr cargo run --example compiler
python examples/compiler.py
python3 tools/lint.py # soldr lint --check (Rust + Python) with zccache fp caching
```

Run `python3 tools/generate.py` after editing [the schema](schema/zccache.toml).
Use `python3 tools/generate.py --print-env-schema` for the registry JSON.

## Extend an existing parser

```python
import argparse
from typed_env import Snapshot, Zccache, add_flags

parser = argparse.ArgumentParser()
parser.add_argument("--project")
add_flags(parser)
args = parser.parse_args()
settings = Snapshot.capture(args)
cache_tests = settings.get(Zccache.CACHE_TEST_BINS)
```

`add_flags` registers options and help on your parser. Your application owns parsing.
For example, `python examples/compiler.py --project demo --cache-test-bins 1`
overrides the environment for that invocation. Omitting the flag preserves the
environment value. Use `Snapshot(mapping, args)` to inject a request or test fixture.
