# Typed environment contracts

Accepted for the [fleet policy](https://github.com/forge-ci/ci.yml/issues/651).
This document records the decisions for [#647](https://github.com/forge-ci/ci.yml/issues/647).
The [survey](https://github.com/forge-ci/ci.yml/issues/648),
[audit](https://github.com/forge-ci/ci.yml/issues/649) and
[decision register](https://github.com/forge-ci/ci.yml/issues/650) explain the evidence.

## Scope of the skeleton

The [pilot schema](schema/zccache.toml) exercises two zccache booleans. Both
languages use the same Rust parser, immutable snapshot, CLI precedence,
compiler grants and child encoding. The generator emits the enums, flags,
[GEN-035 registry](docs/env.json) and [reference](docs/env.md). The Dylint
library and Python AST checker are usable separately. The pilot does not
change soldr, zccache, runner behavior or fleet gates.

The remaining contracts below are decided for implementation during adoption.
The pilot lacks file loading, non-boolean codecs, sealed namespaces, aliases,
secret storage, Actions sinks, attestation digests and daemon negotiation.
It ignores unknown keys because its namespace is incomplete. Only the two
listed keys can affect a snapshot. Never use this partial schema to replace
a complete compiler environment without first declaring its dependencies.

## 1. Identity and ownership

Each component owns one TOML table and one ASCII prefix. A variant carries
only the suffix. The generator checks collisions and emits a Rust
`env_keys!` declaration and plain Python `Enum` members. Strings are legal
at the schema, CLI, IPC and native OS edges. Application access takes an
enum. Enum ordinals never appear on the wire. Build the registry and
documentation from the same source with `python3 tools/generate.py`.
Use `--check` to reject drift and `--print-env-schema` to inspect JSON.

Register foreign inputs such as RUSTFLAGS, PATH and CARGO_HOME under their
tool owner with exact spelling and upstream grammar. For dynamic families
use payload variants such as `Cargo::TargetLinker(TargetTriple)`. Validate
the triple, uppercase ASCII and replace hyphens with underscores. Reject
normalized collisions. No general string-key escape hatch is public.

## 2. Resolution and command lines

The owner declares type, presence, default, help and optional long flag
together. Bind only opted-in variants. Rust extends a clap Command with
`add_flags`, then passes `overrides(&matches)` to Snapshot. Python takes
an existing `argparse.ArgumentParser` in `add_flags(parser)`. The caller
parses once and gives the Namespace to `Snapshot.capture(args)` or
`Snapshot(mapping, args)`. Reserve the typed-env destination namespace.
Normal parser option conflicts fail at registration. Neither adapter reads
ambient env to populate parser defaults. Omitted flags stay absent.
Use explicit boolean arguments so an inherited true can be overridden.

Resolve each key in descending order of priority.

1. Explicit CLI input
2. The request's injected snapshot
3. Component configuration file
4. The schema default

Invalid winning input fails even when a lower layer is valid. Shadowed
values do not participate. Detect duplicate names before precedence.
Return all invalid known key identities together without raw values.
Syntax errors in argv are the caller's parser errors. Never bind secrets
to CLI arguments.

## 3. Process and API boundaries

For the [shared pilot](https://github.com/forge-ci/ci.yml/issues/652),
publish the contract once from this repository. Pin a reviewed revision in
both consumers. Parse client settings in soldr. Translate them to explicit
typed compile options at the embedded call, following
[zccache admission](https://github.com/forge-ci/zccache/issues/1550).
Carry session and path-remapping settings per request. Bind storage
directory and durability to the service instance. Reject incompatible
instance requests with a restart diagnostic. The applied startup value
remains visible even when the next client's settings differ
([soldr #2023](https://github.com/forge-ci/soldr/issues/2023)).

An in-process dependency takes a typed argument. Separately upgraded
processes use the existing IPC channel with contract major, minor and
capabilities. Refuse major mismatch or missing required capabilities
before accepting work. Ignore only explicitly optional additions. Test
both skew directions against the previous minor. A file represents durable
configuration. Environment transport remains at legacy entry points and
third-party child processes.

## 4. Concurrency and storage

Capture with `vars_os` once before starting workers. Inject immutable
settings into each operation. A daemon captures service settings once and
constructs fresh job settings from each client. Never merge daemon ambient
values into a job. Native dependencies requiring different ambient settings
run in their own child. Never mutate the parent, including at startup or
in tests. A mutex cannot coordinate unrelated native readers
([Rust safety contract](https://doc.rust-lang.org/std/env/fn.set_var.html)).

Discard unrelated inputs after selection. Resolve known fields once.
The pilot uses an immutable ordered map with no read lock. Heterogeneous
contracts generate typed fields and markers. Rust ownership handles
sharing. Python still pays the interpreter and binding costs. Benchmark
startup, repeated reads and child construction separately before optimizing.

## 5. Permissions and child processes

Default READ_ONLY permits capture only. READ_WRITE plus a named profile
grant permits set and remove in that child. The generated `CompilerKey`
enum is the writable subset. Python checks enum membership, then uses the
same Rust conversion. Each child starts empty. Rust clears the command
and applies the profile. Python returns a new mapping for subprocess env.
An explicit false encodes as 0. Removal omits the key entirely.
Inheritance requires an explicit grant and copies only the chosen value.

Default build profiles declare executable search, system, locale and
toolchain inputs individually. A compatibility wrapper that must forward
unknown native entries may carry a reviewed opaque block without inspecting
individual keys. Disable reuse in that profile and exclude secrets.
Separate append-only Actions sinks require per-key grants for GITHUB_ENV,
GITHUB_OUTPUT, GITHUB_STATE and GITHUB_PATH. Restrict paths to runner
destinations, reject reserved names and NODE_OPTIONS, frame multiline
values with collision-checked delimiters and reject embedded line breaks
in path entries. No persistent delete.

## 6. Native representation

Use OsString until a codec requires text. Preserve native paths without a
lossy UTF-8 conversion. The binding accepts native pairs via PyO3 OsString
conversion, including POSIX surrogate escapes. Keys are ASCII, exact on
Unix and ASCII case-insensitive on Windows. Reject collisions even if the
values agree. Unknown non-text names cannot match declared ASCII keys.
An undecodable known boolean is invalid. Empty, absent and removed have
distinct representations.

## 7. Validation and change control

Accept only 0, 1, false and true for the pilot. No trimming or silent
coercion. Use bounded ASCII decimal integers, checked unsigned milliseconds
for durations, exact enum tokens, native paths and strict Unicode for text.
Empty is valid only by explicit declaration. Required keys missing from all
layers fail, optional keys represent absence explicitly and defaults belong
to the schema. Retain foreign grammars. Compare legacy and new behavior
before adopting a key, especially [boolean drift](https://github.com/forge-ci/zccache/issues/2232).
Document intentional breaking changes at a major boundary.

Warn on unknown owned keys during migration once the component registry
is populated. Reject them when sealed. Ignore unrelated prefixes. A rename
retains a warning alias for at least two minor releases. Remove only at a
major. Different simultaneous alias and canonical values fail. Equal
values produce one warning and one canonical result.

## 8. Secrets, logs and build identity

Prefer systemd credentials or restricted files for new secrets. Legacy
env may be exposed through process inspection, including procfs.
Secret<T> requires explicit exposure, redacts Debug and repr, and has no
automatic serialization, forwarding, CLI flag or log output. Diagnostics
contain only key names, origin and error category.

Classify fields as public build input, ambient or secret. At startup report
applied public configuration with source, redact sensitive fields and
record a digest. Use SHA-256 over domain typed-env/fp/v1, contract version,
then public build inputs sorted by ASCII name. Length-prefix every byte
string with a big-endian u64, include a presence byte and use the canonical
codec bytes. Encode native paths with an OS tag plus Unix bytes or Windows
little-endian UTF-16 units. Bind this digest to source, target and toolchain
in build identity and attestations. Never hash secret values. Require a
public revision token for output-sensitive secrets or disable caching
and attestation. Unknown output-affecting inputs also prevent reuse.

## 9. Python distribution and parity

Python exposes typed wrappers, a generated enum, argparse integration and
type stubs. PyO3 delegates to the Rust library in-process. The independent
Python implementation served as the prototype. There is no fallback parser.
All versions share semver, with breaking changes allowed in pre-1.0 minors.
The integer schema format, component contract major.minor and package
version evolve independently. Record generator version and schema SHA-256
in generated sources. Check regeneration and runtime major.minor together.

Follow [fleet packaging](https://github.com/forge-ci/ci.yml/blob/d55f57415b7c3fe2bc181b2c676573f1ebcf4acf/docs/policy-rust.md#pypi-package).
Soldr is the PEP 517 backend. The separate extension crate declares
abi3-py310. Build it once through `soldr wheel`. Install the same
cp310-abi3 artifact in clean GIL-enabled CPython environments and test
the installed native module. Reject free-threaded imports. No console
shim is needed for a library. Run Linux quick checks locally. Release
validation covers each platform, glibc symbols, native installs and an
isolated source distribution rebuild. Pin revisions through the pilot.
Registry release follows zero pilot debt, typed embedded calls, passing
parity and two consecutive minors with a stable format.

## 10. Enforcement and testing

| Candidate | Gate contract |
| --- | --- |
| ENV-001 | Validate schema, version, ownership, aliases and generated files. Preserve GEN-035 registry checks. |
| ENV-002 | Deny ambient access outside reviewed transport adapters. |
| ENV-003 | Verify child and Actions grants, secrecy, identity and parity fixtures. |
| GATE-023 | Verify the declared checks ran in existing lint paths via attestation or hosted lint. |

Run Dylint through `soldr lint` on consumers. The pilot resolves std env
functions and Command methods including aliases. Add Clippy macro bans
outside generated build metadata adapters. A generated build script reader
emits rerun-if-env-changed for each compile-time input. Use Ruff TID251
and the AST checker for os APIs and subprocess env arguments. The pilot
AST scan is syntactic. An export method name alone cannot prove origin.
Review dynamic lookups, FFI, shell, YAML and third-party boundaries.
Do not claim complete enforcement from the pilot checks.

Run shared vectors, round trips, negative compile tests and fake client
requests without changing global state. Add legacy differential fixtures
per key, process-boundary lint cases, fingerprint goldens and compatibility
tests as the schema grows. Compare stable finding identities and scoped
exceptions with the merge base, tracking renames. Forbid additions even
when total debt drops. Move warn to ratchet to deny and delete the empty
baseline on all supported targets.

Roll out the shared boundary first, then soldr, zccache, gh-runner and
the remaining repositories tracked under the policy. Separate runner
host and job contexts. Keep DEV MODE soaks within 60 minutes.
