"""Look up linked Bilibili videos through Bilibili's public API."""

import aiohttp
from yarl import URL

from squid.core.media.application.image_mirrors import BILIBILI_API_HOST, ImageHostRateLimited, LinkedVideo
from squid.core.media.domain import VideoEmbed

_SHORT_LINK_HOST = "b23.tv"
_RATE_LIMITED = {412, 429}
"""Bilibili answers 412, as the HTTP status or as a negative code in the body, when it blocks a client."""


async def look_up_bilibili_video(source: str) -> LinkedVideo:
    """Find the video behind a Bilibili page or b23.tv link.

    Raises ValueError when the link leads to no public video.
    """
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=20),
        cookie_jar=aiohttp.DummyCookieJar(),
        # The API answers 412 to aiohttp's default name.
        headers={"User-Agent": "link-preview/1.0"},
    ) as session:
        url = URL(source)
        embed = VideoEmbed.from_url(source)
        if embed is None and url.host == _SHORT_LINK_HOST:
            async with session.get(url.with_scheme("https"), allow_redirects=False) as response:
                _check_rate_limit(response)
                embed = VideoEmbed.from_url(response.headers.get("Location", ""))
        if embed is None:
            msg = "Link does not lead to a Bilibili video"
            raise ValueError(msg)
        player = URL(embed.player_url).query
        video_id = {name: player[name] for name in ("bvid", "aid") if name in player}
        api = URL.build(scheme="https", host=BILIBILI_API_HOST, path="/x/web-interface/view", query=video_id)
        async with session.get(api, allow_redirects=False) as response:
            _check_rate_limit(response)
            payload = await response.json(content_type=None)
    match payload:
        case {"code": 0, "data": {"bvid": str(bvid), "title": str(title), "pic": str(cover)}}:
            # Rebuilt rather than kept, because a short link's target carries the sharer's tracking parameters.
            page = URL.build(
                scheme="https",
                host="www.bilibili.com",
                path=f"/video/{bvid}",
                query={name: player[name] for name in ("p", "t") if name in player},
            )
            return LinkedVideo(str(page), title, str(URL(cover).with_scheme("https")))
        case {"code": int(code)} if -code in _RATE_LIMITED:
            raise ImageHostRateLimited(BILIBILI_API_HOST, None)
        case _:
            msg = "Bilibili has no public video for this link"
            raise ValueError(msg)


def _check_rate_limit(response: aiohttp.ClientResponse) -> None:
    if response.status in _RATE_LIMITED:
        raise ImageHostRateLimited(BILIBILI_API_HOST, response.headers.get("Retry-After"))
