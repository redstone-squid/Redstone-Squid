"""Serve stored media bytes through a private temporary file."""

import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from litestar.background_tasks import BackgroundTask
from litestar.response import File


async def media_file(fetch: Callable[[Path], Awaitable[str]], *, cache_control: str = "no-store") -> File:
    """Stream bytes that `fetch` copies to the given path, then delete the copy.

    `fetch` returns the content type, or raises to abort the response.
    """
    # Keep the directory owned by the response even if a failed send skips its background task.
    directory = tempfile.TemporaryDirectory(prefix="squid-media-")
    path = Path(directory.name) / "content"
    try:
        content_type = await fetch(path)
    except BaseException:
        directory.cleanup()
        raise
    return File(
        path,
        media_type=content_type,
        content_disposition_type="inline",
        headers={"Cache-Control": cache_control, "X-Content-Type-Options": "nosniff"},
        background=BackgroundTask(directory.cleanup),
    )
