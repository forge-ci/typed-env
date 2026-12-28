"""Generate typed environment artifacts from a schema TOML.

Reject unsupported schema fields rather than silently dropping policy.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TypedDict, TypeVar

import tomllib

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "schema/zccache.toml"

_COMPONENT_RE = re.compile(r"[A-Z][A-Za-z0-9]*")
_PREFIX_RE = re.compile(r"[A-Z][A-Z0-9_]*_")
_SUFFIX_RE = re.compile(r"[A-Z][A-Z0-9]*(_[A-Z0-9]+)*")
_FLAG_RE = re.compile(r"[a-z][a-z0-9-]*")


class SchemaContract(Enum):
    V0_1 = "0.1"


class KeyType(Enum):
    BOOL = "bool"


class KeyOwner(Enum):
    OWNED = "owned"


class KeyVisibility(Enum):
    PUBLIC = "public"


class KeyAccess(Enum):
    READ = "read"
    READ_WRITE = "read_write"


class ChildTarget(Enum):
    COMPILER = "compiler"


class KeyRecord(TypedDict):
    name: str
    symbol: str
    default: bool
    help: str
    flag: str | None
    access: str
    child: list[str]
    type: str
    owner: str
    visibility: str


_SCHEMA_KEYS = frozenset({"component", "prefix", "contract", "schema_version", "key"})
_KEY_REQUIRED_FIELDS = frozenset({"help", "default"})
_KEY_ALLOWED_FIELDS = frozenset(
    {"help", "default", "type", "flag", "access", "child", "owner", "visibility"}
)


# pyrighter: edge -- wire serialization helper for ChildTarget
def _child_target_wire(target: ChildTarget) -> str:
    return target.value


@dataclass(frozen=True)
class Key:
    name: str
    symbol: str
    default: bool
    help: str
    flag: str | None
    access: KeyAccess = KeyAccess.READ
    child: tuple[ChildTarget, ...] = ()
    type: KeyType = KeyType.BOOL
    owner: KeyOwner = KeyOwner.OWNED
    visibility: KeyVisibility = KeyVisibility.PUBLIC
    prefix: str = "ZCCACHE_"

    @property
    def suffix(self) -> str:
        return self.name.removeprefix(self.prefix)

    def to_record(self) -> KeyRecord:
        return KeyRecord(
            name=self.name,
            symbol=self.symbol,
            default=self.default,
            help=self.help,
            flag=self.flag,
            access=self.access.value,
            child=[target.value for target in self.child],
            type=self.type.value,
            owner=self.owner.value,
            visibility=self.visibility.value,
        )


@dataclass(frozen=True)
class EnvSchema:
    component: str
    prefix: str
    contract: SchemaContract
    schema_version: int
    keys: tuple[Key, ...]


_E = TypeVar("_E", bound=Enum)


def _parse_enum(enum_cls: type[_E], value: object, context: str) -> _E:
    if not isinstance(value, str):
        raise ValueError(context)
    try:
        return enum_cls(value)
    except ValueError as exc:
        raise ValueError(context) from exc


def parse_schema(raw: bytes) -> EnvSchema:
    parsed = tomllib.loads(raw.decode())
    if set(parsed.keys()) != _SCHEMA_KEYS:
        raise ValueError("unsupported pilot schema")

    raw_component = parsed["component"]
    raw_prefix = parsed["prefix"]
    raw_contract = parsed["contract"]
    raw_schema_version = parsed["schema_version"]
    raw_keys = parsed["key"]

    if (
        not isinstance(raw_keys, dict)
        or not raw_keys
        or not isinstance(raw_component, str)
        or not _COMPONENT_RE.fullmatch(raw_component)
        or not isinstance(raw_prefix, str)
        or (raw_prefix != "" and not _PREFIX_RE.fullmatch(raw_prefix))
        or type(raw_schema_version) is not int
        or raw_schema_version != 1
    ):
        raise ValueError("unsupported pilot schema")

    contract = _parse_enum(SchemaContract, raw_contract, "unsupported pilot schema")

    keys: list[Key] = []
    for suffix, fields in raw_keys.items():
        if not isinstance(suffix, str) or not _SUFFIX_RE.fullmatch(suffix):
            raise ValueError(str(suffix))
        if not isinstance(fields, dict):
            raise ValueError(suffix)
        name = raw_prefix + suffix
        field_names = set(fields.keys())
        if not _KEY_REQUIRED_FIELDS.issubset(field_names) or not field_names.issubset(
            _KEY_ALLOWED_FIELDS
        ):
            raise ValueError(name)

        raw_help = fields["help"]
        raw_default = fields["default"]
        raw_flag = fields.get("flag")
        raw_type = fields.get("type")
        raw_owner = fields.get("owner")
        raw_visibility = fields.get("visibility")
        raw_access = fields.get("access")
        raw_child = fields.get("child", [])

        symbol = suffix.title().replace("_", "")
        key_type = (
            KeyType.BOOL if raw_type is None else _parse_enum(KeyType, raw_type, name)
        )
        owner = (
            KeyOwner.OWNED
            if raw_owner is None
            else _parse_enum(KeyOwner, raw_owner, name)
        )
        visibility = (
            KeyVisibility.PUBLIC
            if raw_visibility is None
            else _parse_enum(KeyVisibility, raw_visibility, name)
        )
        access = (
            KeyAccess.READ
            if raw_access is None
            else _parse_enum(KeyAccess, raw_access, name)
        )
        if not isinstance(raw_child, list):
            raise ValueError(name)
        children = tuple(_parse_enum(ChildTarget, item, name) for item in raw_child)

        if (
            type(raw_default) is not bool
            or (access, children)
            not in (
                (KeyAccess.READ, ()),
                (KeyAccess.READ_WRITE, (ChildTarget.COMPILER,)),
            )
            or not isinstance(raw_help, str)
            or not raw_help
            or not raw_help.isprintable()
            or "|" in raw_help
            or (
                raw_flag is not None
                and (not isinstance(raw_flag, str) or not _FLAG_RE.fullmatch(raw_flag))
            )
            or any(
                k.symbol == symbol or (raw_flag and raw_flag == k.flag) for k in keys
            )
        ):
            raise ValueError(name)

        keys.append(
            Key(
                name=name,
                symbol=symbol,
                default=raw_default,
                help=raw_help,
                flag=raw_flag,
                access=access,
                child=children,
                type=key_type,
                owner=owner,
                visibility=visibility,
                prefix=raw_prefix,
            )
        )

    return EnvSchema(
        component=raw_component,
        prefix=raw_prefix,
        contract=contract,
        schema_version=raw_schema_version,
        keys=tuple(keys),
    )


def load_schema(raw: bytes) -> EnvSchema:
    return parse_schema(raw)


def load(raw: bytes) -> list[Key]:
    return list(load_schema(raw).keys)


def render(raw: bytes, *, out_dir: Path = ROOT) -> dict[Path, str]:
    schema = load_schema(raw)
    keys = schema.keys
    stamp = (
        "Generated by tools/generate.py 0.1.0 / SHA-256 "
        + hashlib.sha256(raw).hexdigest()
    )
    rust = [f"// {stamp}", "env_keys! {"]
    py = [
        f"# {stamp}",
        "from enum import Enum",
        "",
        "",
        f"class {schema.component}(Enum):",
    ]
    docs = [
        f"# {schema.component} pilot",
        "",
        "Key | Default | Flag | Child | Meaning",
        "--- | --- | --- | --- | ---",
    ]
    for k in keys:
        flag = f'Some("{k.flag}")' if k.flag else "None"
        help_text = json.dumps(k.help, ensure_ascii=False)
        default = str(k.default).lower()
        rust.append(f'    {k.symbol} => ("{k.name}", {default}, {flag}, {help_text}),')
        py.append(f'    {k.suffix} = "{k.name}"')
        child_names = ", ".join(_child_target_wire(target) for target in k.child) or "—"
        docs.append(
            f"{k.name} | {default} | {'--' + k.flag if k.flag else '—'} | "
            f"{child_names} | {k.help}"
        )
    rust += ["}", "", "compiler_keys! {"]
    rust.extend(f"    {k.symbol}," for k in keys if k.child)
    rust.append("}")
    py += ["", "", "FLAGS = {"]
    py.extend(
        f'    {schema.component}.{k.suffix}: ("--{k.flag}", {json.dumps(k.help, ensure_ascii=False)}),'
        for k in keys
        if k.flag
    )
    py.append("}")
    return {
        out_dir / "src/generated.rs": "\n".join(rust) + "\n",
        out_dir / "python/typed_env/generated.py": "\n".join(py) + "\n",
        out_dir / "docs/env.md": "\n".join(docs) + "\n",
        out_dir / "docs/env.json": json.dumps([k.to_record() for k in keys], indent=2)
        + "\n",
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--schema",
        type=Path,
        default=SOURCE,
        help="Path to the schema TOML file (defaults to schema/zccache.toml).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT,
        help="Output root directory for generated artifacts (defaults to repository root).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--print-env-schema", action="store_true")
    args = parser.parse_args(argv)
    out_dir: Path = args.out_dir
    outputs = render(args.schema.read_bytes(), out_dir=out_dir)
    if args.print_env_schema:
        print(outputs[out_dir / "docs/env.json"], end="")
        return
    for path, text in outputs.items():
        if args.check:
            if not path.exists() or path.read_bytes() != text.encode():
                raise SystemExit(f"stale generated file: {path}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())


if __name__ == "__main__":
    main()
