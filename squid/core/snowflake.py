"""Discord IDs that keep every digit in JSON."""

import re
from typing import Annotated

from pydantic import BeforeValidator, Field, PlainSerializer, TypeAdapter, WithJsonSchema

SNOWFLAKE_PATTERN = r"^[1-9][0-9]{0,19}$"


def _read_text(value: object) -> object:
    return int(value) if isinstance(value, str) and re.fullmatch(SNOWFLAKE_PATTERN, value) else value


type Snowflake = Annotated[
    int,
    Field(strict=True, ge=1),
    BeforeValidator(_read_text),
    PlainSerializer(str, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "pattern": SNOWFLAKE_PATTERN}),
]
"""A Discord ID: an `int` in Python and a string in JSON, because browsers round numbers this large."""

OPTIONAL_SNOWFLAKE: TypeAdapter[int | None] = TypeAdapter(Snowflake | None)  # pyright: ignore[reportArgumentType]
"""Converts an ID for types that write their own JSON."""

DELETED_DISCORD_USER_ID = 456226577798135808
"""The ID Discord gives the author of every message from a deleted account.

It stands for many people, so it never identifies anyone.
"""
