"""Read the numeric block IDs in MCEdit's pre-1.13 `.schematic` files."""

from collections import defaultdict

from squid.core.schematics.domain.models import SchematicLimits
from squid.core.schematics.infrastructure.java_structure import JavaStructureDecodeError, read_java_nbt

type LegacyBlock = tuple[int, int]
"""A numeric block ID and its four-bit data value."""


def decode_legacy_blocks(data: bytes, limits: SchematicLimits) -> dict[LegacyBlock, list[int]]:
    """Group the file's non-air cells by block, as flat `[x0, y0, z0, x1, y1, z1, ...]` coordinates."""
    root = read_java_nbt(data, limits)
    width, length = root.get("Width"), root.get("Length")
    ids, values, high_bits = root.get("Blocks"), root.get("Data"), root.get("AddBlocks")
    if (
        not isinstance(width, int)
        or not isinstance(length, int)
        or min(width, length) <= 0
        or not isinstance(ids, bytes)
        or not isinstance(values, bytes)
        or len(ids) != len(values)
    ):
        msg = "Legacy schematic has invalid dimensions or block arrays"
        raise JavaStructureDecodeError(msg)

    cells: defaultdict[LegacyBlock, list[int]] = defaultdict(list)
    for index, (block_id, value) in enumerate(zip(ids, values, strict=True)):
        # AddBlocks packs the upper four bits of two IDs into each byte, low nibble first.
        if isinstance(high_bits, bytes) and index // 2 < len(high_bits):
            block_id |= (high_bits[index // 2] >> (index % 2 * 4) & 0xF) << 8
        if block_id:
            layer, x = divmod(index, width)
            y, z = divmod(layer, length)
            cells[block_id, value & 0xF] += (x, y, z)
    return dict(cells)
