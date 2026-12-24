"""Verified originals for staff review."""

import hashlib
import json
import mimetypes
from uuid import UUID

from squid.config import attachment_review_archive_root
from squid.core.media.domain.models import IMAGE_CONTENT_TYPES, VIDEO_CONTENT_TYPES


def preview_type(filename: str) -> str | None:
    kind = mimetypes.guess_file_type(filename)[0]
    return kind if kind in IMAGE_CONTENT_TYPES | VIDEO_CONTENT_TYPES else None


def retained_bytes(identity: str, filename: str, *, limit: int = 100_000_000) -> bytes:
    """Read the verified archived original, addressed only by source UUID."""
    root = attachment_review_archive_root()
    key = str(UUID(identity))
    with (root / "retained-files.jsonl").open() as manifest:
        for line in manifest:
            entry = json.loads(line)
            if entry["source_id"] != key or not entry.get("retained") or entry["filename"] != filename:
                continue
            path = root / "retained-files" / key
            if entry["byte_size"] > min(limit, 100_000_000):
                msg = "Archived original exceeds the preview limit"
                raise ValueError(msg)
            if path.stat().st_size != entry["byte_size"]:
                msg = "Archived original size does not match the manifest"
                raise ValueError(msg)
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() == entry["sha256"]:
                return data
            msg = "Archived original checksum does not match the manifest"
            raise ValueError(msg)
    msg = "No retained manifest entry matches the attachment ID and filename"
    raise ValueError(msg)
