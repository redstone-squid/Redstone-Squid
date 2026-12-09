"""Static contracts shared by the owner-scoped Discord facade."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import discord
from discord.ext import commands
from squid_ui.authoring.semantic import Document, LayoutNode
from squid_ui.content.text import Localization, TextLike
from squid_ui.ext.discord.delivery import Messageable, Replyable
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.runtime.definition import Component

if TYPE_CHECKING:
    from squid_ui.ext.discord.request import Request


type RequestSource = discord.Interaction[Any] | commands.Context[Any] | discord.Message | Replyable


type ScreenNode[ClientT: discord.Client = discord.Client] = LayoutNode[ComponentsV2Target, Request[Any, ClientT]]


type DocumentContent[ClientT: discord.Client = discord.Client] = (
    Document[ComponentsV2Target, Request[Any, ClientT]] | ScreenNode[ClientT] | Sequence[ScreenNode[ClientT]]
)


type StaticContent[ClientT: discord.Client = discord.Client] = (
    MessagePayload | str | discord.Embed | discord.ui.View | discord.ui.LayoutView | DocumentContent[ClientT]
)


type FacadeContent[ClientT: discord.Client = discord.Client] = (
    StaticContent[ClientT] | Component[ComponentsV2Target, Request[Any, ClientT]]
)


# Both halves for the same reason `send_to` has two overloads: discord.py's overloaded `send`
# does not structurally satisfy the protocol, so a real channel needs naming on its own.
type SendDestination = discord.abc.Messageable | Messageable


type LocalizationResolver = Callable[[RequestSource], Awaitable[Localization]]


@dataclass(frozen=True, slots=True)
class Private:
    """Require an ephemeral interaction response or private-message delivery.

    For guild messages without an interaction, the payload goes to the actor's DMs and
    ``reason`` accompanies a public delivery confirmation. The ``"personal"`` audience
    alone does not provide this DM fallback.
    """

    reason: TextLike


type Visibility = Literal["public", "personal"] | Private


type Audience = Visibility


__all__ = [
    "Audience",
    "DocumentContent",
    "FacadeContent",
    "LocalizationResolver",
    "Private",
    "RequestSource",
    "SendDestination",
    "StaticContent",
    "Visibility",
]
