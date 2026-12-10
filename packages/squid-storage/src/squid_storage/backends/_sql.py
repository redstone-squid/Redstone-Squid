"""Shared SQL table names, schema versions and encoded values."""

import re
from collections.abc import Callable, Hashable

SESSION_SCHEMA_VERSION = 1
SCOPED_SCHEMA_VERSION = 1
SESSION_TABLE = "squid_sessions"
SCOPED_TABLE = "squid_scoped_values"


def _validate_table_name(table_name: str) -> str:
    if len(table_name) > 48 or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table_name) is None:
        message = "snapshot table name must be an unqualified SQL identifier of at most 48 characters"
        raise ValueError(message)
    return table_name


def _check_schema_version(raw: str, expected: int, table_name: str) -> None:
    try:
        version = int(raw)
    except ValueError as error:
        message = f"{table_name} schema version is malformed"
        raise RuntimeError(message) from error
    if version != expected:
        message = f"{table_name} schema {version} does not match supported version {expected}"
        raise RuntimeError(message)


def _encode_scope(scope: Hashable, encoder: Callable[[Hashable], str] | None) -> str:
    encoded = _default_scope_key(scope) if encoder is None else encoder(scope)
    if not isinstance(encoded, str):
        msg = "scope encoder must return a string"
        raise TypeError(msg)
    if not encoded:
        msg = "encoded scope must not be empty"
        raise ValueError(msg)
    return encoded


def _default_scope_key(scope: Hashable) -> str:
    """Encode common scope types for the SQL stores.

    This convenience format can collide across types: the string "int:1" and integer 1
    have the same key. Applications mixing types or persisting custom objects should
    supply a stable, collision-free scope_encoder instead of relying on repr.
    """
    if isinstance(scope, str):
        return scope
    if isinstance(scope, bytes):
        return f"bytes:{scope.hex()}"
    if isinstance(scope, bool):
        return f"bool:{scope}"
    if isinstance(scope, int | float):
        return f"{type(scope).__name__}:{scope}"
    return repr(scope)
