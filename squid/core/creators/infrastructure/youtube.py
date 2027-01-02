"""Find YouTube channels through the YouTube Data API."""

import httpx
from pydantic import BaseModel, Field, ValidationError

from squid.core.creators.application.ports import ChannelLookupError, FoundChannel
from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.platforms import Platform

API_URL = "https://www.googleapis.com/youtube/v3/channels"


class _Snippet(BaseModel):
    title: str
    custom_url: str | None = Field(default=None, alias="customUrl")
    """The handle with its `@`. Old channels may have none."""


class _Channel(BaseModel):
    id: str
    snippet: _Snippet


class _ChannelList(BaseModel):
    items: tuple[_Channel, ...] = ()
    """Missing if no channel matches."""


class YouTubeChannels:
    """Look up channels. Each lookup uses one unit of the key's daily quota."""

    def __init__(self, api_key: str, http: httpx.AsyncClient) -> None:
        self._headers = {"X-Goog-Api-Key": api_key}
        self._http = http

    async def find(self, handle: Handle) -> FoundChannel | None:
        params = {"part": "snippet"}
        if handle.stable_id is not None:
            params["id"] = handle.stable_id
        elif handle.value.startswith("user/"):
            params["forUsername"] = handle.value.removeprefix("user/")
        else:
            params["forHandle"] = handle.value
        try:
            response = await self._http.get(API_URL, params=params, headers=self._headers)
            response.raise_for_status()
            channels = _ChannelList.model_validate_json(response.content).items
        except (httpx.HTTPError, ValidationError) as error:
            msg = f"YouTube could not look up {handle.value}: {error}"
            raise ChannelLookupError(msg) from error
        if not channels:
            return None
        channel = channels[0]
        name = channel.snippet.custom_url
        value = name if name is not None and name.startswith("@") else f"channel/{channel.id}"
        return FoundChannel(Handle(Platform.YOUTUBE, value, channel.id), channel.snippet.title)
