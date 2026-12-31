"""A sample tag library screen for the preview and the gallery."""

from unittest.mock import AsyncMock

from squid.bot.tags_view import TagsScreen
from squid.core.actors import Actor, UserActor
from squid.core.permissions.domain.catalogue import (
    RESTRICTION_ALIAS_CREATE,
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_ARCHIVE,
    TAG_PROPOSAL_LIST,
)
from squid.core.tags.application.services import TagService
from squid.core.tags.domain import PatternGroup
from squid.core.tags.models import TagAlias
from tests.support.discord import FakeClient
from tests.support.grants import grants
from tests.support.services import bot_application
from tests.support.tags import official_tag


def tag_library(*, staff: bool = True) -> TagsScreen:
    """A tag library with a few published tags in each kind."""
    seamless = official_tag("Seamless", "wiring-placement", id=1, rank=1)
    seamless.description = "No redstone is visible from the front."
    seamless.aliases = [TagAlias(alias="Hidden", normalized_alias="hidden")]
    full = official_tag("Full Seamless", "wiring-placement", rank=0)
    full.broader_tags = [seamless]
    published = [
        seamless,
        full,
        official_tag("Flush", "wiring-placement"),
        official_tag("Observerless", "component"),
        official_tag("Entityless", "component"),
        official_tag("Flying Machine", "showcase"),
    ]
    for index, tag in enumerate(published):
        tag.build_count = 40 - 7 * index
    stacked = official_tag("Hipster", "pattern")
    stacked.pattern_group = PatternGroup.DOOR_BLOCK_ARRANGEMENT
    published.append(stacked)
    tags = AsyncMock(spec=TagService)
    tags.public_definitions.return_value = published
    nodes = (
        TAG_PROPOSAL_LIST,
        TAG_PROPOSAL_APPROVE,
        TAG_PROPOSAL_ARCHIVE,
        RESTRICTION_ALIAS_CREATE,
    )

    async def actor() -> Actor:
        return UserActor(account_id=1)

    return TagsScreen(
        FakeClient.serving(bot_application(tags=tags)),
        actor,
        actor_account_id=1,
        grants=grants(*nodes) if staff else grants(),
    )
