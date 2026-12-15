"""Shared SQL table names, schema versions and encoded values."""

import math
import re
from collections.abc import Callable, Hashable

SESSION_SCHEMA_VERSION = 1
SCOPED_SCHEMA_VERSION = 1
SESSION_TABLE = "squid_sessions"
SCOPED_TABLE = "squid_scoped_values"
_INVALID_SQL_TEXT = re.compile(r"[\0\ud800-\udfff]")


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
    # SQLite can bind a str subclass through its own SQL adapter.
    encoded = str.__str__(encoded)
    if not encoded or _INVALID_SQL_TEXT.search(encoded):
        msg = "encoded scope must be nonempty UTF-8 text without NUL characters"
        raise ValueError(msg)
    return encoded


def _default_scope_key(scope: Hashable) -> str:
    """Keep the original SQL format for slots with one primitive scope type."""
    if type(scope) is str:
        return scope
    if type(scope) is bytes:
        return f"bytes:{scope.hex()}"
    if type(scope) is bool:
        return f"bool:{scope}"
    if type(scope) is int:
        return f"int:{scope}"
    if type(scope) is float:
        # The stored representations of -0.0 and 0.0 differ despite equality.
        if not math.isfinite(scope) or (scope == 0 and math.copysign(1, scope) < 0):
            msg = "normalize nonfinite floats and negative zero before using them as SQL scopes"
            raise ValueError(msg)
        return f"float:{scope}"
    msg = f"custom SQL scope type {type(scope).__name__} requires an explicit scope_encoder"
    raise TypeError(msg)
