"""Recognize schematic containers and estimate their decompressed size before native parsing.

Format detection searches a bounded prefix for characteristic NBT names. It is a heuristic,
not an NBT validator; the native loader still has to parse the selected format. A filename
extension is used only when the prefix resembles an NBT root but contains no known markers.
"""

import zlib
from collections.abc import Mapping
from typing import Literal

from squid.core.schematics.domain.models import SchematicFormat
from squid.core.schematics.errors import DecompressionBudgetExceededError, InvalidSchematicError

type Container = Literal["gzip", "zlib", "zip", "raw-nbt", "unknown"]

_GZIP_MAGIC = b"\x1f\x8b"
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_TAG_COMPOUND = 0x0A

_CHUNK_BYTES = 64 * 1024
_GZIP_WBITS = 31
_ZLIB_WBITS = 15

SCHEMATIC_EXTENSIONS: Mapping[str, SchematicFormat] = {
    ".litematic": SchematicFormat.LITEMATIC,
    ".schem": SchematicFormat.SPONGE_SCHEM,
    ".schematic": SchematicFormat.LEGACY_SCHEMATIC,
    ".nbt": SchematicFormat.STRUCTURE_NBT,
    ".mcstructure": SchematicFormat.MCSTRUCTURE,
}


def format_from_filename(filename: str) -> SchematicFormat | None:
    """Return the format claimed by the final extension, case-insensitively.

    Return None for an unknown extension. The filename alone does not establish the file's format.
    """
    lowered = filename.lower()
    for extension, schematic_format in SCHEMATIC_EXTENSIONS.items():
        if lowered.endswith(extension):
            return schematic_format
    return None


def sniff_container(data: bytes) -> Container:
    """Classify the outer wrapper of `data` from its magic bytes alone.

    `"raw-nbt"` means the bytes begin plausibly like an uncompressed NBT file: a root
    `TAG_Compound` followed by a name length that fits inside the data. That is a shape check,
    not a validation - `.mcstructure` (little-endian) and Java structure files both land here.
    """
    if data.startswith(_GZIP_MAGIC):
        return "gzip"
    if any(data.startswith(magic) for magic in _ZIP_MAGICS):
        return "zip"
    if _looks_like_zlib(data):
        return "zlib"
    if _looks_like_raw_nbt(data):
        return "raw-nbt"
    return "unknown"


def inflated_size_at_most(data: bytes, limit: int) -> int:
    """Count decompressed bytes and reject a stream that exceeds the limit.

    Compressed output is discarded in 64 KiB chunks, so the entire inflated file is never retained.
    Counting stops at the end of the first compressed stream; trailing data is not validated here.
    Uncompressed data only needs a plausible NBT header and is measured directly.

    Raises:
        DecompressionBudgetExceededError: The decompressed size exceeds the limit.
        InvalidSchematicError: The compressed stream is corrupt or incomplete, or the container
            is unsupported. ZIP archives are not accepted.
    """
    container = sniff_container(data)
    if container == "gzip":
        return _streamed_inflated_size(data, limit, wbits=_GZIP_WBITS)
    if container == "zlib":
        return _streamed_inflated_size(data, limit, wbits=_ZLIB_WBITS)
    if container == "raw-nbt":
        if len(data) > limit:
            raise DecompressionBudgetExceededError(limit=limit)
        return len(data)
    if container == "zip":
        raise InvalidSchematicError(
            context={"container": container},
            developer_action="World archives are out of scope; reject them before this call.",
        )
    raise InvalidSchematicError(context={"container": container})


def sniff_schematic_format(
    data: bytes,
    *,
    filename_hint: str | None = None,
    max_sniff_bytes: int = 64 * 1024,
) -> SchematicFormat | None:
    """Infer a supported format from a bounded prefix, or return None.

    Only the first max_sniff_bytes of decompressed output are searched. Matching length-prefixed
    names does not establish their position in the NBT tree or validate the rest of the file.
    If the prefix has a plausible NBT root but no known markers, fall back to filename_hint.
    """
    container = sniff_container(data)
    if container == "zip" or container == "unknown":
        return None

    prefix = _inflated_prefix(data, max_sniff_bytes, container=container)
    if not _looks_like_raw_nbt(prefix):
        return None

    # Litematica nests everything under Metadata/Regions, and is checked first because its
    # region compounds also contain a BlockStatePalette.
    if _names_present(prefix, ("Regions", "Metadata")):
        return SchematicFormat.LITEMATIC
    # Sponge v1/v2 put Palette at the root, v3 under a Schematic compound. Either way the
    # capitalised name appears, and legacy MCEdit files have no palette at all.
    if _names_present(prefix, ("Palette",)):
        return SchematicFormat.SPONGE_SCHEM
    # Sponge v3 also has Blocks and Data, but there Blocks is a compound. Its Palette may lie past the prefix.
    if _names_present(prefix, ("Blocks", "Data")) and b"\x0a\x00\x06Blocks" not in prefix:
        return SchematicFormat.LEGACY_SCHEMATIC
    # Vanilla structure blocks use lowercase member names.
    if _names_present(prefix, ("blocks", "palette", "size")):
        return SchematicFormat.STRUCTURE_NBT
    # Bedrock writes little-endian NBT.
    if _names_present(prefix, ("size", "structure"), little_endian=True):
        return SchematicFormat.MCSTRUCTURE

    return format_from_filename(filename_hint) if filename_hint else None


def _looks_like_zlib(data: bytes) -> bool:
    """Report whether `data` opens with a well-formed zlib header."""
    if len(data) < 2:
        return False
    cmf, flg = data[0], data[1]
    return cmf & 0x0F == 8 and (cmf << 8 | flg) % 31 == 0


def _looks_like_raw_nbt(data: bytes) -> bool:
    """Report whether `data` opens like an uncompressed NBT root compound."""
    if len(data) < 3 or data[0] != _TAG_COMPOUND:
        return False
    # Accept a root name that fits in either byte order; Bedrock uses little-endian NBT.
    big = int.from_bytes(data[1:3], "big")
    little = int.from_bytes(data[1:3], "little")
    return min(big, little) + 3 <= len(data)


def _names_present(payload: bytes, names: tuple[str, ...], *, little_endian: bool = False) -> bool:
    """Check for each length-prefixed name anywhere in the prefix.

    Including the length reduces accidental matches, but does not prove these bytes are tag names.
    """
    byte_order: Literal["little", "big"] = "little" if little_endian else "big"
    return all(
        len(encoded).to_bytes(2, byte_order) + encoded in payload
        for encoded in (name.encode("utf-8") for name in names)
    )


def _streamed_inflated_size(data: bytes, limit: int, *, wbits: int) -> int:
    """Inflate `data` in bounded chunks, returning its total size."""
    total = 0
    decompressor = zlib.decompressobj(wbits)
    pending = memoryview(data)

    while pending or decompressor.unconsumed_tail:
        if decompressor.unconsumed_tail:
            feed: memoryview | bytes = decompressor.unconsumed_tail
        else:
            feed, pending = pending[:_CHUNK_BYTES], pending[_CHUNK_BYTES:]
        try:
            total += len(decompressor.decompress(feed, _CHUNK_BYTES))
        except zlib.error as exc:
            raise InvalidSchematicError(context={"reason": "corrupt compressed stream"}) from exc
        if total > limit:
            raise DecompressionBudgetExceededError(limit=limit)
        if decompressor.eof:
            return total

    raise InvalidSchematicError(context={"reason": "truncated compressed stream"})


def _inflated_prefix(data: bytes, size: int, *, container: Container) -> bytes:
    """Return a bounded prefix without requiring the compressed stream to end.

    Return empty bytes if decompression fails while reading the prefix. The unread tail is not checked.
    """
    if container == "raw-nbt":
        return data[:size]

    wbits = _GZIP_WBITS if container == "gzip" else _ZLIB_WBITS
    try:
        return zlib.decompressobj(wbits).decompress(data, size)
    except zlib.error:
        return b""


__all__ = [
    "SCHEMATIC_EXTENSIONS",
    "Container",
    "format_from_filename",
    "inflated_size_at_most",
    "sniff_container",
    "sniff_schematic_format",
]
