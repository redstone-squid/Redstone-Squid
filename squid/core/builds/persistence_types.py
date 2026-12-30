"""Persistence conversion for doors that come in more than one size."""

from typing import Annotated, override

from pydantic import Field, TypeAdapter
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator

from squid.core.builds.domain.door_form import ExpandableDoor, MultiSizeDoor, TileableDoor

_SCALING = TypeAdapter[MultiSizeDoor](Annotated[ExpandableDoor | TileableDoor, Field(discriminator="kind")])


class MultiSizeDoorJSON(TypeDecorator[MultiSizeDoor]):
    """Validate scaling documents on reads. None, a fixed door, stores SQL NULL."""

    impl = JSONB(none_as_null=True)
    cache_ok = True

    @override
    def process_bind_param(self, value: MultiSizeDoor | None, dialect: Dialect) -> dict[str, object] | None:
        return _SCALING.dump_python(value, mode="json") if value is not None else None

    @override
    def process_result_value(self, value: object, dialect: Dialect) -> MultiSizeDoor | None:
        return _SCALING.validate_python(value) if value is not None else None
