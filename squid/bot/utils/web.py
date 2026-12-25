"""Constrained media-preview fetching for trusted media origins."""

import io
import logging
import math
import mimetypes
import tempfile
from collections import OrderedDict
from typing import TypedDict, cast
from urllib.parse import urlsplit

import aiohttp
import anyio
import bs4
import ffmpeg
from ffmpeg.options.codec import decoder_codec_context

logger = logging.getLogger(__name__)

TRUSTED_PREVIEW_HOSTS = frozenset({"cdn.discordapp.com", "media.discordapp.net", "imgur.com", "i.imgur.com"})
MAX_PREVIEW_PAGE_BYTES = 1024 * 1024
MAX_PREVIEW_CACHE_ENTRIES = 256
PREVIEW_USER_AGENT = "Redstone-Squid/1.0 (+https://github.com/Redstone-Squid/Redstone-Squid)"
MAX_VIDEO_FRAME_BYTES = 4 * 1024 * 1024


class Preview(TypedDict):
    title: str | None
    description: str | None
    image: str | io.BytesIO | None
    video: str | None
    site_name: str | None
    url: str | None


class MediaPreviewClient:
    """Fetch previews from allowed media HTTPS hosts without following redirects.

    Cache up to `MAX_PREVIEW_CACHE_ENTRIES` successful responses in access order.
    Failed requests can be retried. Entries have no time-based expiry. The client
    closes only HTTP sessions it creates itself.
    """

    def __init__(self, session: aiohttp.ClientSession | None = None) -> None:
        self._session = session
        self._owns_session = session is None
        self._cache: OrderedDict[str, Preview] = OrderedDict()

    async def get(self, url: str) -> Preview:
        """Return a shallow copy of cached or fetched metadata.

        Untrusted URLs, unsupported content, oversized HTML, and handled network
        failures produce empty previews. Image responses supply their URL without
        downloading the image body.
        """
        cached = self._cache.get(url)
        if cached is not None:
            self._cache.move_to_end(url)
            return cast(Preview, dict(cached))
        if not is_trusted_preview_url(url):
            return _empty_preview()

        session = self._session
        if session is None:
            session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10, connect=3, sock_read=5),
                raise_for_status=False,
            )
            self._session = session
        try:
            async with session.get(
                url,
                headers={"User-Agent": PREVIEW_USER_AGENT},
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    return _empty_preview()
                preview = await _preview_response(url, response)
        except aiohttp.ClientError, TimeoutError:
            logger.debug("Trusted media preview request failed", exc_info=True)
            return _empty_preview()
        self._cache[url] = preview
        self._cache.move_to_end(url)
        if len(self._cache) > MAX_PREVIEW_CACHE_ENTRIES:
            self._cache.popitem(last=False)
        return cast(Preview, dict(preview))

    async def aclose(self) -> None:
        """Close the reusable HTTP session when this client owns it."""
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None


async def extract_video_preview(video_data: bytes, *, timeout_seconds: float = 10) -> io.BytesIO:
    """Decode one video frame to PNG, scaled to fit 1920 by 1080.

    Seek halfway through the clip, capped at 30 seconds, to avoid recorder startup screens.
    Unknown duration or an empty seek result falls back to the first frame.
    Kill probe/decoder processes on timeout or cancellation. Nonzero exit status
    and output larger than `MAX_VIDEO_FRAME_BYTES` raise RuntimeError; the size
    check occurs after the subprocess output has been read.
    """
    # Ordinary MP4 files can store their index after the video packets. A pipe
    # cannot seek back to those packets once ffmpeg has read the index.
    with tempfile.TemporaryDirectory(prefix="squid-preview-") as directory:
        source = anyio.Path(directory) / "source"
        await source.write_bytes(video_data)
        process = None
        try:
            with anyio.fail_after(timeout_seconds):
                probe = await anyio.run_process(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-protocol_whitelist",
                        "file,pipe",
                        "-show_entries",
                        "format=duration",
                        "-of",
                        "default=noprint_wrappers=1:nokey=1",
                        str(source),
                    ],
                    check=False,
                )
                try:
                    duration = float(probe.stdout) if probe.returncode == 0 else 0.0
                except ValueError:
                    duration = 0.0
                seek = min(duration / 2, 30.0) if math.isfinite(duration) and duration > 0 else 0.0
                for offset in (seek, 0.0) if seek else (0.0,):
                    process = await anyio.run_process(
                        ffmpeg.input(
                            str(source),
                            ss=offset,
                            codec_options=decoder_codec_context(threads=1),
                            extra_options={"protocol_whitelist": "file,pipe"},
                        )
                        .video_stream(0)
                        .scale(w="min(1920,iw)", h="min(1080,ih)", force_original_aspect_ratio="decrease")
                        .output(filename="pipe:1", vframes=1, f="image2pipe", vcodec="png")
                        .global_args(loglevel="error", stdin=False)
                        .compile(),
                        check=False,
                    )
                    if process.returncode != 0 or process.stdout:
                        break
        except TimeoutError:
            msg = "Video frame extraction exceeded its deadline."
            raise RuntimeError(msg) from None
    assert process is not None
    if process.returncode != 0:
        detail = process.stderr.decode("utf-8", errors="replace").strip()[-2000:]
        msg = f"Video frame extraction failed (exit {process.returncode}): {detail}"
        raise RuntimeError(msg)
    output = process.stdout
    if not output:
        msg = "Video contains no decodable frame."
        raise RuntimeError(msg)
    if len(output) > MAX_VIDEO_FRAME_BYTES:
        msg = "Video frame extraction exceeded its output limit."
        raise RuntimeError(msg)
    return io.BytesIO(output)


def is_trusted_preview_url(url: str) -> bool:
    """Require an allowed media HTTPS host, no credentials, and the default HTTPS port."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.hostname in TRUSTED_PREVIEW_HOSTS
        and parsed.username is None
        and parsed.password is None
        and port in {None, 443}
    )


async def _preview_response(url: str, response: aiohttp.ClientResponse) -> Preview:
    content_type = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
    if not content_type:
        content_type = mimetypes.guess_type(urlsplit(url).path, strict=False)[0] or "application/octet-stream"
    if content_type.startswith("image/"):
        preview = _empty_preview()
        preview["image"] = url
        preview["url"] = url
        return preview
    if content_type.startswith("video/"):
        preview = _empty_preview()
        preview["video"] = url
        preview["url"] = url
        return preview
    if content_type != "text/html":
        return _empty_preview()
    if response.content_length is not None and response.content_length > MAX_PREVIEW_PAGE_BYTES:
        return _empty_preview()
    payload = bytearray()
    # StreamReader.read(n) may return only the first network chunk, before the page's metadata.
    async for chunk in response.content.iter_chunked(64 * 1024):
        payload.extend(chunk)
        if len(payload) > MAX_PREVIEW_PAGE_BYTES:
            return _empty_preview()
    return await anyio.to_thread.run_sync(_parse_page, url, bytes(payload), response.charset)


def _parse_page(url: str, payload: bytes, charset: str | None) -> Preview:
    preview = _empty_preview()
    soup = bs4.BeautifulSoup(payload, "html.parser", from_encoding=charset or "utf-8")

    properties: dict[str, str] = {}
    names: dict[str, str] = {}
    for tag in soup.find_all("meta", content=True):
        if not isinstance(tag, bs4.element.Tag):
            continue
        content = tag.get("content")
        if not isinstance(content, str) or not (value := content.strip()):
            continue
        for attribute, fields in (("property", properties), ("name", names)):
            key = tag.get(attribute)
            if isinstance(key, str):
                fields.setdefault(key.casefold(), value)

    preview["title"] = properties.get("og:title") or names.get("twitter:title")
    if preview["title"] is None and soup.title is not None and soup.title.string is not None:
        preview["title"] = soup.title.string.strip()
    preview["description"] = (
        properties.get("og:description") or names.get("twitter:description") or names.get("description")
    )
    for image in (properties.get("og:image"), names.get("twitter:image")):
        if image and is_trusted_preview_url(image):
            preview["image"] = image
            break
    for video in (properties.get("og:video:secure_url"), properties.get("og:video")):
        if video and is_trusted_preview_url(video):
            video_type = mimetypes.guess_type(urlsplit(video).path)[0]
            if video_type and video_type.startswith("video/"):
                preview["video"] = video
                break
    preview["site_name"] = properties.get("og:site_name") or urlsplit(url).hostname
    canonical_url = properties.get("og:url")
    preview["url"] = canonical_url if canonical_url and is_trusted_preview_url(canonical_url) else url
    return preview


def _empty_preview() -> Preview:
    return {"title": None, "description": None, "image": None, "video": None, "site_name": None, "url": None}
