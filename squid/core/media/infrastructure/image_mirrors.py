"""Copy linked build images before their source URLs expire."""

import ipaddress
import re
import socket
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import aiohttp
import anyio
import bs4
import discord
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from yarl import URL

from squid.core.media.application.image_mirrors import (
    BILIBILI_API_HOST,
    DISCORD_IMAGE_PROXIES,
    PREVIEW_VERSION,
    ImageHostRateLimited,
    ImageMirrorDeferred,
    ImageMirrorUnitOfWork,
    LinkedVideo,
    MirrorClaim,
)
from squid.core.media.domain import VideoEmbed
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.discord_rest import RestOnlyClient

IMGUR_PAGES = {"imgur.com", "www.imgur.com"}
DISCORD_ATTACHMENTS = {"cdn.discordapp.com", "media.discordapp.net"}
MAX_PAGE_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024


def public_socket(addr_info: tuple) -> socket.socket:
    """Validate the actual connection address, including numeric hosts and redirects."""
    family, kind, proto, _, sockaddr = addr_info
    address = ipaddress.ip_address(sockaddr[0])
    if not isinstance(address, ipaddress.IPv4Address) or not address.is_global or address.is_multicast:
        msg = "Image host requires a public IPv4 address"
        raise ValueError(msg)
    return socket.socket(family, kind, proto)


def imgur_image(page: bytes) -> URL:
    soup = bs4.BeautifulSoup(page, "html.parser")
    tag = soup.find("meta", property="og:image")
    content = tag.get("content") if isinstance(tag, bs4.Tag) else None
    url = URL(content) if isinstance(content, str) else URL()
    if (
        not url.is_absolute()
        or url.origin() != URL("https://i.imgur.com")
        or not re.fullmatch(r"/[A-Za-z0-9]+[.](?:jpe?g|png|webp|gif)", url.path, re.I)
        or url.path == "/removed.png"
    ):
        msg = "Imgur page has no downloadable image"
        raise ValueError(msg)
    return url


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
                if url.host == "i.imgur.com" and url.path == "/removed.png":
                    msg = "Imgur image was removed"
                    raise ValueError(msg)
                async with session.get(url, allow_redirects=False, headers={"Accept-Encoding": "identity"}) as response:
                    if response.status in {301, 302, 303, 307, 308} and "Location" in response.headers:
                        url = url.join(URL(response.headers["Location"]))
                        continue
                    if response.status == 429:
                        raise ImageHostRateLimited(url.host, response.headers.get("Retry-After"))
                    if response.status != 200:
                        msg = "Image request failed"
                        raise ValueError(msg)
                    if url.host in IMGUR_PAGES and response.content_type == "text/html":
                        page = bytearray()
                        async for chunk in response.content.iter_chunked(65536):
                            page.extend(chunk)
                            if len(page) > MAX_PAGE_BYTES:
                                msg = "Imgur page exceeds mirror limit"
                                raise ValueError(msg)
                        url = imgur_image(bytes(page))
                        continue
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


class BuildImageSourceFetcher:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory[ImageMirrorUnitOfWork],
        discord_client: RestOnlyClient | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self.discord_client = discord_client

    async def fetch_source(self, claim: MirrorClaim, path: Path) -> None:
        build_id, source = claim.build_id, claim.url
        url = URL(source)
        if url.host in IMGUR_PAGES and claim.can_read_embeds:
            cached = await self.source_post_image(build_id, url)
            if cached:
                try:
                    await fetch_image(cached, path)
                except ValueError, aiohttp.ClientError, TimeoutError:
                    pass
                else:
                    return
        if claim.retry_at is not None:
            raise ImageMirrorDeferred
        attachment = re.fullmatch(r"/attachments/[0-9]{1,19}/([0-9]{1,19})/[^/]+", url.path)
        try:
            await fetch_image(source, path)
        except ValueError:
            if url.host not in DISCORD_ATTACHMENTS or attachment is None:
                raise
        else:
            return
        refreshed = await self.source_post_image(build_id, url, attachment.group(1))
        if refreshed is None:
            msg = "Discord source message has no matching accessible attachment"
            raise ValueError(msg)
        await fetch_image(refreshed, path)

    async def source_post_image(self, build_id: int, url: URL, attachment_id: str | None = None) -> str | None:
        if self.discord_client is None:
            return None
        async with self._uow_factory() as uow:
            messages = await uow.image_mirrors.source_messages(build_id)
        for channel_id, message_id in messages:
            try:
                message = await self.discord_client.http.get_message(channel_id, message_id)
            except discord.NotFound, discord.Forbidden:
                continue
            except (discord.HTTPException, discord.RateLimited) as exc:
                msg = "Discord source message could not be fetched"
                raise ValueError(msg) from exc
            for item in message["attachments"]:
                if str(item["id"]) == attachment_id:
                    return item["url"]
            for payload in message.get("embeds", []):
                embed = discord.Embed.from_dict(payload)
                for asset in (embed.image, embed.thumbnail):
                    if url.host in IMGUR_PAGES:
                        if (
                            embed.url
                            and URL(embed.url) == url
                            and asset.url
                            and asset.proxy_url
                            and URL(asset.url).host == "i.imgur.com"
                            and URL(asset.proxy_url).host in DISCORD_IMAGE_PROXIES
                        ):
                            return asset.proxy_url
                        continue
                    for candidate in (asset.url, asset.proxy_url):
                        if not candidate:
                            continue
                        refreshed = URL(candidate)
                        if (
                            refreshed.scheme == "https"
                            and refreshed.host in DISCORD_ATTACHMENTS
                            and refreshed.path == url.path
                            and "hm" in refreshed.query
                        ):
                            return candidate
        return None


class PostgresImageMirrorRepository:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def source_messages(self, build_id: int) -> list[tuple[int, int]]:
        rows = await self._active_session().execute(
            text("""
                SELECT m.channel_id, m.id FROM messages m JOIN build_source_messages s ON s.message_id=m.id
                WHERE s.build_id=:build AND m.channel_id IS NOT NULL AND m.deleted_at IS NULL
                ORDER BY s.position
            """),
            {"build": build_id},
        )
        return [(row.channel_id, row.id) for row in rows]

    async def claim(self, *, read_embeds: bool) -> MirrorClaim | None:
        """Claim the newest image link without a copy, retrying failures up to three times."""
        # A claim expires after a crash. The attempt count fences late workers, and link deletion cascades.
        cooldowns = dict(
            (
                await self._active_session().execute(
                    text("SELECT host,retry_at FROM image_mirror_host_cooldowns WHERE retry_at>now()")
                )
            ).all()
        )
        can_read_embeds = read_embeds and DISCORD_IMAGE_PROXIES.isdisjoint(cooldowns)
        row = (
            await self._active_session().execute(
                text("""
            INSERT INTO build_image_mirrors (build_id,url)
            SELECT l.build_id,l.url FROM build_links l
            LEFT JOIN build_image_mirrors m USING (build_id,url)
            WHERE l.media_type='image' AND (m.id IS NULL OR
                (m.content IS NULL AND m.attempts<3 AND m.retry_at<=now()))
            AND (lower(split_part(l.url,'/',3)) <> ALL(CAST(:blocked AS text[]))
                 OR (m.id IS NULL AND :embeds AND lower(split_part(l.url,'/',3)) IN ('imgur.com','www.imgur.com')))
            ORDER BY l.build_id DESC LIMIT 1
            ON CONFLICT (build_id,url) DO UPDATE SET attempts=build_image_mirrors.attempts+1,
                retry_at=now()+interval '10 minutes'
            WHERE build_image_mirrors.content IS NULL AND build_image_mirrors.attempts<3
                AND build_image_mirrors.retry_at<=now()
            RETURNING id,build_id,url,attempts
        """),
                {"blocked": list(cooldowns), "embeds": can_read_embeds},
            )
        ).first()
        return (
            None
            if row is None
            else MirrorClaim(
                row.id, row.build_id, row.url, row.attempts, can_read_embeds, cooldowns.get(URL(row.url).host)
            )
        )

    async def defer(self, claim: MirrorClaim, until: datetime) -> None:
        await self._active_session().execute(
            text("""
            UPDATE build_image_mirrors SET attempts=attempts-1, retry_at=:until
            WHERE id=:id AND attempts=:attempts AND content IS NULL
        """),
            {"attempts": claim.attempts, "id": claim.id, "until": until},
        )

    async def _pause_host(self, host: str | None, delay: timedelta) -> None:
        await self._active_session().execute(
            text("""
            INSERT INTO image_mirror_host_cooldowns (host,retry_at)
            VALUES (:host, now()+CAST(:delay AS interval))
            ON CONFLICT (host) DO UPDATE SET retry_at=greatest(image_mirror_host_cooldowns.retry_at,excluded.retry_at)
        """),
            {"host": host, "delay": delay},
        )

    async def back_off(self, claim: MirrorClaim, host: str | None, delay: timedelta) -> None:
        """Pause a host that refused a request for its rate, without counting the attempt."""
        await self._pause_host(host, delay)
        await self._active_session().execute(
            text("""
            UPDATE build_image_mirrors SET attempts=attempts-1, retry_at=now()+CAST(:delay AS interval)
            WHERE id=:id AND attempts=:attempts AND content IS NULL
        """),
            {"id": claim.id, "attempts": claim.attempts, "delay": delay},
        )

    async def store(self, claim: MirrorClaim, content: bytes, content_type: str, public_url: str) -> None:
        """Save the copy unless a later claim has taken the link over."""
        await self._active_session().execute(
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

    async def claim_video(self) -> MirrorClaim | None:
        """Claim the newest Bilibili link not looked up yet, retrying failures up to three times."""
        row = (
            await self._active_session().execute(
                text("""
            INSERT INTO build_image_mirrors (build_id, url)
            SELECT l.build_id, l.url FROM build_links l
            LEFT JOIN build_image_mirrors m USING (build_id, url)
            WHERE l.media_type = 'video' AND lower(split_part(l.url, '/', 3)) = ANY(CAST(:hosts AS text[]))
                AND (m.id IS NULL OR (m.video_url IS NULL AND m.attempts < 3 AND m.retry_at <= now()))
                AND NOT EXISTS (SELECT FROM image_mirror_host_cooldowns WHERE host = :api AND retry_at > now())
            ORDER BY l.build_id DESC LIMIT 1
            ON CONFLICT (build_id, url) DO UPDATE SET attempts = build_image_mirrors.attempts + 1,
                retry_at = now() + interval '10 minutes'
            WHERE build_image_mirrors.video_url IS NULL AND build_image_mirrors.attempts < 3
                AND build_image_mirrors.retry_at <= now()
            RETURNING id, build_id, url, attempts
        """),
                {"hosts": list(VideoEmbed.BILIBILI_LINK_HOSTS), "api": BILIBILI_API_HOST},
            )
        ).first()
        return None if row is None else MirrorClaim(row.id, row.build_id, row.url, row.attempts)

    async def store_video(self, claim: MirrorClaim, video: LinkedVideo) -> None:
        await self._active_session().execute(
            text("""
            UPDATE build_image_mirrors SET video_url = :video_url, video_title = :title, cover_url = :cover_url
            WHERE id = :id AND attempts = :attempts
        """),
            {
                "video_url": video.url,
                "title": video.title,
                "cover_url": video.cover_url,
                "id": claim.id,
                "attempts": claim.attempts,
            },
        )

    async def back_off_preview(self, claim: MirrorClaim, host: str | None, delay: timedelta) -> None:
        """Do as `back_off` does for a claim from `claim_thumbnail`."""
        await self._pause_host(host, delay)
        await self._active_session().execute(
            text("""
            UPDATE build_image_mirrors SET thumbnail_attempts = thumbnail_attempts - 1
            WHERE id = :id AND thumbnail_attempts = :attempts
        """),
            {"id": claim.id, "attempts": claim.attempts},
        )

    async def claim_thumbnail(self) -> tuple[MirrorClaim, bytes | None] | None:
        """Claim a pending or approved image, render, or video cover, including links mirrored before thumbnails existed.

        A link without a mirrored copy waits while its host is paused.
        """
        row = (
            await self._active_session().execute(
                text("""
            INSERT INTO build_image_mirrors
                (build_id, url, attempts, retry_at, thumbnail_attempts, thumbnail_retry_at)
            SELECT l.build_id, l.url, 0, now(), 1, now() + interval '10 minutes'
            FROM build_links l
            JOIN builds b ON b.id = l.build_id
            LEFT JOIN build_image_mirrors m ON m.build_id = l.build_id AND m.url = l.url
            WHERE b.submission_status IN (0, 1)
                AND (m.cover_url IS NOT NULL OR (l.media_type IN ('image', 'render')
                    AND (l.url LIKE 'https://%' OR m.content IS NOT NULL)))
                AND (m.medium_content IS NULL OR m.preview_version < :version)
                AND coalesce(m.thumbnail_attempts, 0) < 3
                AND (m.thumbnail_retry_at IS NULL OR m.thumbnail_retry_at <= now())
                AND (m.content IS NOT NULL OR NOT EXISTS (
                    SELECT FROM image_mirror_host_cooldowns c WHERE c.retry_at > now()
                        AND c.host = lower(split_part(coalesce(m.cover_url, l.url), '/', 3))))
            ORDER BY l.build_id DESC, l.media_type DESC, l.url LIMIT 1
            ON CONFLICT (build_id, url) DO UPDATE SET
                thumbnail_attempts = build_image_mirrors.thumbnail_attempts + 1,
                thumbnail_retry_at = now() + interval '10 minutes'
            WHERE (build_image_mirrors.medium_content IS NULL OR build_image_mirrors.preview_version < :version)
                AND build_image_mirrors.thumbnail_attempts < 3
                AND (build_image_mirrors.thumbnail_retry_at IS NULL OR build_image_mirrors.thumbnail_retry_at <= now())
            RETURNING id, build_id, coalesce(cover_url, url) AS url, thumbnail_attempts, content
        """),
                {"version": PREVIEW_VERSION},
            )
        ).first()
        return (
            None if row is None else (MirrorClaim(row.id, row.build_id, row.url, row.thumbnail_attempts), row.content)
        )

    async def store_previews(self, claim: MirrorClaim, square: bytes, medium: bytes, base_url: str) -> None:
        """Keep the previews and reset the attempts, so the next preview version gets its own three."""
        await self._active_session().execute(
            text("""
            UPDATE build_image_mirrors SET thumbnail_content = :square, thumbnail_url = :base_url,
                medium_content = :medium, medium_url = :medium_url, preview_version = :version,
                thumbnail_attempts = 0
            WHERE id = :id AND thumbnail_attempts = :attempts
        """),
            {
                "square": square,
                "medium": medium,
                "base_url": base_url,
                "medium_url": base_url + "?size=medium",
                "version": PREVIEW_VERSION,
                "id": claim.id,
                "attempts": claim.attempts,
            },
        )
