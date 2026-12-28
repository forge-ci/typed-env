"""Python 3.10+ bindings to the Rust environment contract."""

import argparse
import os
import sysconfig
from collections.abc import Mapping
from dataclasses import dataclass

from .generated import FLAGS
from .generated import Zccache as Zccache

if sysconfig.get_config_var("Py_GIL_DISABLED"):
    raise ImportError("typed-env requires a GIL-enabled CPython for abi3")

from . import _native  # noqa: E402


# pyrighter: edge -- Rust FFI wire serialization for Zccache
def _name(key: Zccache) -> str:
    if not isinstance(key, Zccache):
        raise TypeError("expected Zccache")
    return key.value


def _dest(key: Zccache) -> str:
    return f"_typed_env_{_name(key)}"


def add_flags(parser: argparse.ArgumentParser) -> None:
    """Register schema options on the application's parser without parsing argv."""
    for key, (flag, help_text) in FLAGS.items():
        parser.add_argument(
            flag,
            dest=_dest(key),
            type=_native.parse,
            help=help_text,
            default=argparse.SUPPRESS,
        )


@dataclass(frozen=True, slots=True, init=False)
class Snapshot:
    _inner: _native.Snapshot

    def __init__(
        self,
        source: Mapping[str, str] | None = None,
        cli: argparse.Namespace | None = None,
        *,
        windows: bool = os.name == "nt",
    ) -> None:
        overrides = (
            []
            if cli is None
            else [
                (_name(key), getattr(cli, _dest(key)))
                for key in FLAGS
                if hasattr(cli, _dest(key))
            ]
        )
        pairs = None if source is None else list(source.items())
        object.__setattr__(self, "_inner", _native.Snapshot(pairs, overrides, windows))

    @classmethod
    def capture(cls, cli: argparse.Namespace | None = None) -> "Snapshot":
        return cls(cli=cli)

    def get(self, key: Zccache) -> bool:
        return self._inner.get(_name(key))


class ChildEnv:
    """Pass export() as the complete subprocess environment."""

    def __init__(self) -> None:
        self._inner = _native.ChildEnv()

    def set(self, key: Zccache, value: bool) -> None:
        self._inner.set(_name(key), value)

    def remove(self, key: Zccache) -> None:
        self._inner.remove(_name(key))

    def export(self) -> dict[str, str]:
        return self._inner.export()
