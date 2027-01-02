"""Where a creator can be found elsewhere, and how pasted text becomes one of those places."""

import re
from dataclasses import dataclass
from typing import Final, TypedDict
from urllib.parse import urlsplit
from uuid import UUID

from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.profiles import ProfileLink
from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid.core.snowflake import DELETED_DISCORD_USER_ID
from squid.core.validation import FieldErrorCode, SimpleIssue
from squid_i18n import Text

_YOUTUBE_HOSTS: Final = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})
_YOUTUBE_CHANNEL = re.compile(r"/(@[^/]+|channel/UC[\w-]{22}|c/[^/]+|user/[^/]+)(?:/(?:featured|videos|about)?)?/?")
_GITHUB_USER = re.compile(r"/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/?")
_USERNAMES: Final = {
    Platform.DISCORD: re.compile(r"[A-Za-z0-9_.]{2,32}"),
    Platform.JAVA: re.compile(r"\w{3,16}", re.ASCII),
    Platform.BEDROCK: re.compile(r"\w[\w ]{0,15}"),
    Platform.YOUTUBE: re.compile(r"[\w.·-]{3,30}"),
    Platform.GITHUB: re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})"),
}
_LINKED: Final = frozenset({Platform.YOUTUBE, Platform.GITHUB, Platform.WEBSITE})
"""Platforms whose handles are web pages, which an owner edits as profile links."""


class HandleJSON(TypedDict):
    platform: str
    value: str
    stable_id: str | None


@dataclass(frozen=True, slots=True)
class Handle:
    """One identifier on one platform.

    `value` is the username or address people see, or the stable ID when that is all we know. `stable_id` is the platform's permanent ID: a
    Discord ID, Java UUID, Bedrock XUID or YouTube channel ID. Only a stable ID attributes
    credits, because usernames change hands.
    """

    platform: Platform
    value: str
    stable_id: str | None = None

    @classmethod
    def parse(cls, text: str, platform: Platform | None = None) -> Handle:
        """Read a pasted address, ID or username.

        A web address decides its own platform. Anything else needs `platform`, except a UUID,
        which is a Java player.
        """
        value = text.strip()
        if "/" in value or (platform in (None, Platform.WEBSITE) and "." in value):
            return cls._from_url(value)
        if platform is None:
            try:
                player = str(UUID(value))
            except ValueError as error:
                raise _invalid(tr(t"creators-handle-platform = Choose which platform this is from.")) from error
            return cls(Platform.JAVA, player, player)
        value = value.removeprefix("@")
        match platform:
            case Platform.JAVA if len(value) >= 32:
                try:
                    player = str(UUID(value))
                except ValueError as error:
                    raise _invalid(tr(t"creators-handle-uuid = This is not a Minecraft UUID.")) from error
                return cls(platform, player, player)
            case Platform.DISCORD if value.isascii() and value.isdecimal() and len(value) >= 17:
                if int(value) >= 2**63 or int(value) == DELETED_DISCORD_USER_ID:
                    raise _invalid(tr(t"creators-handle-discord-id = This Discord ID identifies no one."))
                return cls(platform, str(int(value)), str(int(value)))
            case Platform.BEDROCK if value.isascii() and value.isdecimal() and len(value) >= 16:
                return cls(platform, str(int(value)), str(int(value)))
            case Platform.YOUTUBE if re.fullmatch(r"UC[\w-]{22}", value):
                return cls(platform, f"channel/{value}", value)
            case Platform.WEBSITE:
                return cls._from_url(value)
            case _:
                if not _USERNAMES[platform].fullmatch(value):
                    raise _invalid(tr(t"creators-handle-username = This is not a valid username there."))
                return cls(platform, f"@{value}" if platform is Platform.YOUTUBE else value)

    @classmethod
    def _from_url(cls, text: str) -> Handle:
        url = ProfileLink.parse("link", text).url
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if host in _YOUTUBE_HOSTS and not parts.query and (channel := _YOUTUBE_CHANNEL.fullmatch(parts.path)):
            value = channel[1]
            return cls(
                Platform.YOUTUBE, value, value.removeprefix("channel/") if value.startswith("channel/") else None
            )
        if host in {"github.com", "www.github.com"} and (user := _GITHUB_USER.fullmatch(parts.path)):
            return cls(Platform.GITHUB, user[1])
        return cls(Platform.WEBSITE, url)

    @classmethod
    def from_json(cls, data: HandleJSON) -> Handle:
        return cls(Platform(data["platform"]), data["value"], data["stable_id"])

    def to_json(self) -> HandleJSON:
        return {"platform": self.platform.value, "value": self.value, "stable_id": self.stable_id}

    @property
    def key(self) -> str:
        """What two spellings of the same handle share: the stable ID, else the folded value."""
        if self.stable_id is not None:
            return self.stable_id
        if self.platform is Platform.WEBSITE:
            parts = urlsplit(self.value)
            return (
                f"{parts.netloc.lower().removeprefix('www.')}{parts.path.rstrip('/')}{parts.query and '?'}{parts.query}"
            )
        return self.value.casefold()

    @property
    def needs_lookup(self) -> bool:
        """Whether YouTube can add what is missing: the channel's ID, or the handle that people know it by."""
        return (
            self.platform is Platform.YOUTUBE
            and not self.value.startswith("c/")
            and (self.stable_id is None or not self.value.startswith("@"))
        )

    @property
    def url(self) -> str | None:
        match self.platform:
            case Platform.YOUTUBE:
                return f"https://www.youtube.com/{self.value}"
            case Platform.GITHUB:
                return f"https://github.com/{self.value}"
            case Platform.WEBSITE:
                return self.value
            case _:
                return None

    @property
    def is_link(self) -> bool:
        return self.platform in _LINKED


def _invalid(message: Text) -> ValidationError:
    return ValidationError(message, issues=(SimpleIssue(field="value", code=FieldErrorCode.INVALID_VALUE),))
