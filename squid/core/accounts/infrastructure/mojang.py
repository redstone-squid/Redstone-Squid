"""Bounded, process-owned Mojang account lookup adapter."""

from uuid import UUID

import aiohttp
from pydantic import BaseModel, ConfigDict, ValidationError

from squid.core.accounts.errors import MinecraftServiceUnavailableError

MAX_PROFILE_RESPONSE_BYTES = 64 * 1024
DEFAULT_PROFILE_URL = "https://sessionserver.mojang.com/session/minecraft/profile"


class _MojangProfile(BaseModel):
    # The upstream may add unrelated profile fields; this client only uses the name.
    model_config = ConfigDict(extra="ignore", frozen=True)

    name: str


class MojangClient:
    """Resolve Minecraft names through a reusable HTTP session.

    A supplied session remains the caller's responsibility. Otherwise the first
    lookup creates a session with timeouts, and aclose closes it.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession | None = None,
        *,
        profile_url: str = DEFAULT_PROFILE_URL,
    ) -> None:
        self._session = session
        self._owns_session = session is None
        self._profile_url = profile_url.rstrip("/")

    async def get_username(self, minecraft_uuid: UUID) -> str | None:
        """Return Mojang's current username, or None for a 204 response.

        Other statuses, transport failures, oversized responses, and invalid profile
        payloads raise MinecraftServiceUnavailableError. Redirects are not followed.
        """
        session = self._session
        if session is None:
            session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10, connect=3, sock_read=5),
                raise_for_status=False,
            )
            self._session = session
        url = f"{self._profile_url}/{minecraft_uuid!s}"
        try:
            async with session.get(url, allow_redirects=False) as response:
                if response.status == 204:
                    return None
                if response.status != 200:
                    raise _service_error(minecraft_uuid, response.status)
                payload = await _read_bounded(response, MAX_PROFILE_RESPONSE_BYTES)
        except MinecraftServiceUnavailableError:
            raise
        except (aiohttp.ClientError, TimeoutError) as error:
            raise _service_error(minecraft_uuid, None) from error

        try:
            return _MojangProfile.model_validate_json(payload).name
        except ValidationError as error:
            raise _service_error(minecraft_uuid, 200) from error

    async def aclose(self) -> None:
        """Close the reusable HTTP session when this client owns it."""
        if self._owns_session and self._session is not None:
            await self._session.close()
        self._session = None


async def _read_bounded(response: aiohttp.ClientResponse, max_bytes: int) -> bytes:
    if response.content_length is not None and response.content_length > max_bytes:
        msg = "The Mojang profile response exceeded its size limit."
        raise MinecraftServiceUnavailableError(msg)
    payload = bytearray()
    async for chunk in response.content.iter_any():
        payload += chunk
        if len(payload) > max_bytes:
            msg = "The Mojang profile response exceeded its size limit."
            raise MinecraftServiceUnavailableError(msg)
    return bytes(payload)


def _service_error(minecraft_uuid: UUID, status: int | None) -> MinecraftServiceUnavailableError:
    msg = "The Mojang session service is temporarily unavailable."
    context: dict[str, str | int] = {"minecraft_uuid": str(minecraft_uuid)}
    if status is not None:
        context["status"] = status
    return MinecraftServiceUnavailableError(msg, context=context)
