# typed-env

Resolve zccache settings once per request, then build an isolated child environment.
Rust owns parsing and permissions. Python 3.10+ calls the same runtime through PyO3.

See [design.md](design.md) for the decisions, [the pilot keys](docs/env.md)
for the supported surface, and [Rust](examples/compiler.rs) and
[Python](examples/compiler.py) for usage. This skeleton has no published packages.

## Local checks

Use Python 3.11+ for the generator, lint helper and tests. The wheel supports GIL-enabled CPython 3.10+.
Run from the repository root with a fresh virtual environment.

```sh
python3 tools/generate.py --check
soldr cargo test --workspace --locked
(cd dylint && env -u RUSTUP_TOOLCHAIN soldr cargo test --locked)
soldr wheel
uv pip install target/wheels/*.whl
python -m unittest discover -s tests
python -m typed_env.lint examples/compiler.py
soldr cargo run --example compiler
python examples/compiler.py
python3 tools/lint.py # soldr lint --check (Rust + Python) with content-based reuse
```

The helper stores a successful check in a private `~/.cache/typed-env-lint`
directory locally. Use `--no-cache` to force the command. CI supplies a fresh
`TYPED_ENV_LINT_DIR` outside the checkout for one job. Without that directory
CI runs Soldr every time. A hit requires identical checkout inputs (including
Dylint sources, manifests, lockfiles and toolchain pins), tools, configuration
and environment. This includes Clippy configuration in ancestors of the
workspace and of `CLIPPY_CONF_DIR`, plus rustfmt configuration. Ruff’s file
cache uses the full content fingerprint so restored timestamps cannot hide
edits. Clear `~/.cache/typed-env-lint/ruff/` between runs to reclaim space.

The project names `tools` and `typed_env` as first-party imports and disables
automatic source-root and same-package discovery. Ruff uses explicit output
and generated-file exclusions, so local directories and Git ignore preferences
cannot change import grouping or hide source files. The wrapper only reuses
results for the reviewed root Ruff and Pyrighter settings in `tools/lint.py`.
Output exclusions use checkout-relative paths. For example, the root build
directory `target/` is excluded while `tests/target/` is fingerprinted because
Pyrighter analyzes files there, including untracked files. Imports can still
reach build outputs and installed packages. On a hit the helper reuses the
other checks and runs the pinned Pyrighter command again. Changes to Soldr’s
`steps` or `extra` lists fall back to the full command. Custom, inherited or
nested Python policies run fresh checks. Cargo configurations with
includes or `[env].CLIPPY_CONF_DIR` also run fresh checks.
Indirect Cargo policy and external
Clippy or rustfmt settings require fresh Soldr verdicts on a helper miss.
Soldr 0.9.70 can otherwise replay Clippy after an external configuration edit.
Compiler caching and worker scheduling remain enabled.

The lint job checks the real checkout and rejects an invalid Dylint manifest.
Temporary repositories test both a required warm hit and successful uncached
fallback. Only the trusted verifier can skip the job. `./push` runs Prooft
with the direct Soldr lane in `ci-attestations.yml` and never uses this marker.

Workspace tests, examples, wheel builds and lint inherit Soldr scheduling,
frontend and compiler cache defaults. Neither nextest profile limits threads.
The separate Dylint crate needs its pinned nightly for compiler internals,
`dylint-link` for library naming and release `opt-level = 0` for the compiler
crash guard. Only its test command clears the inherited toolchain override.
The schema’s zccache flags describe application inputs. The workflow’s uv
cache stores Python dependencies.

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
