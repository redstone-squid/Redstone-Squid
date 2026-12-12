"""Container and format sniffing tests.

These run on the paths that see attacker-controlled bytes first, so the properties worth
asserting are total ones: the sniffers must never raise on arbitrary input, the inflation
budget must never be exceeded, and a filename must never talk the sniffer into a format the
bytes contradict.
"""

import gzip
import zlib
from typing import Literal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from squid.core.schematics.domain.formats import (
    inflated_size_at_most,
    sniff_container,
    sniff_schematic_format,
)
from squid.core.schematics.domain.models import SchematicFormat
from squid.core.schematics.errors import DecompressionBudgetExceededError, InvalidSchematicError


def nbt_root(*names: str, little_endian: bool = False, root_name: str = "") -> bytes:
    """Build a minimal uncompressed NBT file whose root compound holds the given members.

    Every member is a `TAG_Byte`, which is enough for name-based sniffing and keeps the
    fixtures small enough to read.
    """
    byte_order: Literal["little", "big"] = "little" if little_endian else "big"
    encoded_root = root_name.encode("utf-8")
    out = bytearray([0x0A]) + len(encoded_root).to_bytes(2, byte_order) + encoded_root
    for name in names:
        encoded = name.encode("utf-8")
        out += bytes([0x01]) + len(encoded).to_bytes(2, byte_order) + encoded + bytes([0x00])
    return bytes(out + bytes([0x00]))


LITEMATIC_NBT = nbt_root("Version", "Metadata", "Regions", root_name="")
SPONGE_NBT = nbt_root("Version", "DataVersion", "Palette", "BlockData", "Width")
LEGACY_NBT = nbt_root("Width", "Height", "Length", "Materials", "Blocks", "Data", root_name="Schematic")
STRUCTURE_NBT = nbt_root("DataVersion", "size", "palette", "blocks", "entities")
MCSTRUCTURE_NBT = nbt_root("format_version", "size", "structure", little_endian=True)


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (LITEMATIC_NBT, SchematicFormat.LITEMATIC),
        (SPONGE_NBT, SchematicFormat.SPONGE_SCHEM),
        (LEGACY_NBT, SchematicFormat.LEGACY_SCHEMATIC),
        (STRUCTURE_NBT, SchematicFormat.STRUCTURE_NBT),
        (MCSTRUCTURE_NBT, SchematicFormat.MCSTRUCTURE),
    ],
)
def test_each_format_is_recognised_gzipped_and_bare(payload: bytes, expected: SchematicFormat) -> None:
    assert sniff_schematic_format(payload) == expected
    assert sniff_schematic_format(gzip.compress(payload)) == expected
    assert sniff_schematic_format(zlib.compress(payload)) == expected


def test_a_filename_never_overrides_conclusive_content() -> None:
    assert sniff_schematic_format(gzip.compress(SPONGE_NBT), filename_hint="door.litematic") == (
        SchematicFormat.SPONGE_SCHEM
    )
    assert sniff_schematic_format(MCSTRUCTURE_NBT, filename_hint="door.schem") == SchematicFormat.MCSTRUCTURE


def test_a_decompression_bomb_is_refused() -> None:
    bomb = gzip.compress(bytes(8 * 1024 * 1024))
    limit = 64 * 1024
    assert len(bomb) < limit, "the bomb must be small compressed, or the test proves nothing"

    with pytest.raises(DecompressionBudgetExceededError) as exc_info:
        inflated_size_at_most(bomb, limit)

    assert exc_info.value.limit == limit
    assert exc_info.value.measure == "inflated size"


@pytest.mark.parametrize(
    "data",
    [
        gzip.compress(LITEMATIC_NBT * 200)[:40],
        zlib.compress(LITEMATIC_NBT * 200)[:40],
    ],
)
def test_a_truncated_stream_is_invalid_rather_than_silently_short(data: bytes) -> None:
    with pytest.raises(InvalidSchematicError):
        inflated_size_at_most(data, 1024 * 1024)


@given(data=st.binary(max_size=512))
def test_the_sniffers_are_total_over_arbitrary_bytes(data: bytes) -> None:
    sniff_container(data)
    sniff_schematic_format(data)
    sniff_schematic_format(data, filename_hint="door.litematic")


@given(data=st.binary(max_size=512), limit=st.integers(min_value=0, max_value=4096))
def test_the_inflation_budget_is_never_exceeded(data: bytes, limit: int) -> None:
    try:
        size = inflated_size_at_most(data, limit)
    except DecompressionBudgetExceededError, InvalidSchematicError:
        return

    assert size <= limit
