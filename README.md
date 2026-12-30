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
and environment. The key includes empty directories because Ruff uses them
to classify imports. It also covers Clippy configuration in ancestors of the
workspace and of `CLIPPY_CONF_DIR`, plus rustfmt and Ruff discovery paths.
Ruff’s file cache uses the full content fingerprint, including inherited
Ruff policy, so restored timestamps cannot hide edits. Local entries accumulate
under `~/.cache/typed-env-lint/ruff/`. You can clear that directory between
runs to reclaim space.

Reuse supports the repository’s default Ruff source roots, target version,
exclusion patterns, lint selection and literal policy inheritance. Custom
settings such as `src` can change import classification outside the checkout.
They run fresh checks, as do dynamic Ruff extensions and Cargo configurations
with includes or `[env].CLIPPY_CONF_DIR`. Indirect Cargo policy and external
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
