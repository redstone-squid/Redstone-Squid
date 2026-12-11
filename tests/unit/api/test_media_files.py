"""Lifecycle of downloaded media staged for a response."""

from pathlib import Path

import pytest

from squid.api.media_files import media_file


async def test_discarded_response_releases_its_staged_download() -> None:
    async def download(path: Path) -> str:
        path.write_bytes(b"preview")
        return "image/png"

    response = await media_file(download)
    path = Path(response.file_path)
    assert path.read_bytes() == b"preview"
    with pytest.warns(ResourceWarning, match="Implicitly cleaning up"):
        del response
    assert not path.parent.exists()
