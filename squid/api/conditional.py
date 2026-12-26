"""Conditional reads of serialized HTTP responses."""

from hashlib import sha256

from litestar import Request


def validate_representation(request: Request, body: bytes) -> tuple[str, bool]:
    """Return the response ETag and whether If-None-Match permits a 304."""
    etag = f'"{sha256(body).hexdigest()}"'
    fields = request.headers.getall("if-none-match", [])
    if len(fields) == 1 and fields[0].strip() == "*":
        return etag, True
    # Our tags are hex digests, so no matching tag can contain a comma.
    return etag, any(tag.strip().removeprefix("W/") == etag for field in fields for tag in field.split(","))
