"""Copy linked build images before their source URLs expire."""

import ipaddress
import socket
from collections.abc import Callable
from pathlib import Path

import aiohttp
import anyio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from yarl import URL

from squid.core.media.application.image_mirrors import MirrorClaim

MAX_IMAGE_BYTES = 8 * 1024 * 1024


def public_socket(addr_info: tuple) -> socket.socket:
    """Validate the actual connection address, including numeric hosts and redirects."""
    family, kind, proto, _, sockaddr = addr_info
    address = ipaddress.ip_address(sockaddr[0])
    if not isinstance(address, ipaddress.IPv4Address) or not address.is_global or address.is_multicast:
        msg = "Image host requires a public IPv4 address"
        raise ValueError(msg)
    return socket.socket(family, kind, proto)


async def fetch_image(source: str, path: Path) -> None:
    connector = aiohttp.TCPConnector(family=socket.AF_INET, socket_factory=public_socket)
    async with aiohttp.ClientSession(
        connector=connector, auto_decompress=False, cookie_jar=aiohttp.DummyCookieJar()
    ) as session:
        url = URL(source)
        with anyio.fail_after(20):
            for _ in range(5):
                if url.scheme not in {"http", "https"} or url.user is not None or url.port not in {80, 443}:
                    msg = "Unsupported image URL"
                    raise ValueError(msg)
                async with session.get(url, allow_redirects=False) as response:
                    if response.status in {301, 302, 303, 307, 308} and "Location" in response.headers:
                        url = url.join(URL(response.headers["Location"]))
                        continue
                    if response.status != 200:
                        msg = "Image request failed"
                        raise ValueError(msg)
                    size = 0
                    async with await anyio.open_file(path, "wb") as output:
                        async for chunk in response.content.iter_chunked(65536):
                            size += len(chunk)
                            if size > MAX_IMAGE_BYTES:
                                msg = "Image exceeds mirror limit"
                                raise ValueError(msg)
                            await output.write(chunk)
                    async with await anyio.open_file(path, "rb") as saved:
                        header = await saved.read(12)
                    if not (
                        header.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a"))
                        or (header.startswith(b"RIFF") and header[8:] == b"WEBP")
                    ):
                        msg = "Unsupported image signature"
                        raise ValueError(msg)
                    return
    msg = "Too many image redirects"
    raise ValueError(msg)


class PostgresImageMirrorRepository:
    def __init__(self, session: Callable[[], AsyncSession]) -> None:
        self._session = session

    async def claim(self) -> MirrorClaim | None:
        """Claim the newest image link without a copy, retrying failures up to three times."""
        # A claim expires after a crash. The attempt count fences late workers, and link deletion cascades.
        row = (
            await self._session().execute(
                text("""
            INSERT INTO build_image_mirrors (build_id,url)
            SELECT l.build_id,l.url FROM build_links l
            LEFT JOIN build_image_mirrors m USING (build_id,url)
            WHERE l.media_type='image' AND (m.id IS NULL OR
                (m.content IS NULL AND m.attempts<3 AND m.retry_at<=now()))
            ORDER BY l.build_id DESC LIMIT 1
            ON CONFLICT (build_id,url) DO UPDATE SET attempts=build_image_mirrors.attempts+1,
                retry_at=now()+interval '10 minutes'
            WHERE build_image_mirrors.content IS NULL AND build_image_mirrors.retry_at<=now()
            RETURNING id,build_id,url,attempts
        """)
            )
        ).first()
        return None if row is None else MirrorClaim(row.id, row.build_id, row.url, row.attempts)

    async def store(self, claim: MirrorClaim, content: bytes, content_type: str, public_url: str) -> None:
        """Save the copy unless a later claim has taken the link over."""
        await self._session().execute(
            text("""
            UPDATE build_image_mirrors SET content=:content, content_type=:mime, public_url=:public_url
            WHERE id=:id AND attempts=:attempts
        """),
            {
                "public_url": public_url,
                "content": content,
                "mime": content_type,
                "id": claim.id,
                "attempts": claim.attempts,
            },
        )
