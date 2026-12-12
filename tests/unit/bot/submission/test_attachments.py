"""Attachment classification tests."""

import pytest

from squid.bot.submission.attachments import AttachmentKind, classify_attachment
from squid.core.schematics.errors import InvalidSchematicError, SchematicTooLargeError

MAX_BYTES = 2 * 1024 * 1024


@pytest.mark.parametrize(
    ("filename", "content_type", "expected"),
    [
        ("door.litematic", None, "schematic"),
        ("screenshot.png", "image/png", "image"),
        ("clip.mp4", None, "video"),
        ("door.png.litematic", "image/png", "schematic"),
    ],
)
def test_classification(filename: str, content_type: str | None, expected: AttachmentKind) -> None:
    classified = classify_attachment(filename, content_type, 1024, max_bytes=MAX_BYTES)

    assert classified.kind == expected


@pytest.mark.parametrize(
    ("filename", "content_type"),
    [("payload.bin", "application/octet-stream"), ("clip.mp4", "application/zip")],
)
def test_unsupported_attachments_are_refused_by_name(filename: str, content_type: str | None) -> None:
    with pytest.raises(InvalidSchematicError) as raised:
        classify_attachment(filename, content_type, 1024, max_bytes=MAX_BYTES)

    assert raised.value.public_context["filename"] == filename
    assert raised.value.public_context["accepted_extensions"]


def test_size_is_checked_before_anything_else_so_a_big_upload_is_never_downloaded() -> None:
    with pytest.raises(SchematicTooLargeError) as raised:
        classify_attachment("door.litematic", None, MAX_BYTES + 1, max_bytes=MAX_BYTES)

    assert raised.value.limit == MAX_BYTES
