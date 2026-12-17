"""A sample tag library screen for the preview and the gallery."""

from unittest.mock import AsyncMock
from uuid import uuid4

from whenever import Instant

from squid.bot.tags_view import TagsScreen
from squid.core.actors import Actor, UserActor
from squid.core.builds.application.tag_review import TagReview, UnofficialName
from squid.core.builds.history import HistoryActor
from squid.core.permissions.domain.catalogue import (
    RESTRICTION_ALIAS_CREATE,
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_ARCHIVE,
    TAG_PROPOSAL_LIST,
    TAG_PROPOSAL_REJECT,
)
from squid.core.tags.application.services import TagProposal, TagService
from squid.core.tags.domain import PatternGroup, TagAuthority, TagModerationStatus
from squid.core.tags.models import TagAlias
from tests.support.discord import FakeClient
from tests.support.grants import grants
from tests.support.services import bot_application
from tests.support.tags import official_tag


def tag_library(*, staff: bool = True) -> TagsScreen:
    """A tag library with a few published tags in each kind, one proposal and one unmatched name."""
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
    proposal = official_tag("Compact", "showcase")
    proposal.authority, proposal.moderation_status = TagAuthority.USER, TagModerationStatus.PENDING
    proposal.created_at = Instant.now().subtract(hours=3)

    tags = AsyncMock(spec=TagService)
    tags.public_definitions.return_value = published
    tags.list_proposals.return_value = [TagProposal(proposal, HistoryActor("Alex", uuid4()))]
    review = AsyncMock(spec=TagReview)
    review.names.return_value = [UnofficialName("restriction", "Seemless", 4)]
    nodes = (
        TAG_PROPOSAL_LIST,
        TAG_PROPOSAL_APPROVE,
        TAG_PROPOSAL_REJECT,
        TAG_PROPOSAL_ARCHIVE,
        RESTRICTION_ALIAS_CREATE,
    )

    async def actor() -> Actor:
        return UserActor(account_id=1)

    return TagsScreen(
        FakeClient.serving(bot_application(tags=tags, tag_review=review)),
        actor,
        actor_account_id=1,
        grants=grants(*nodes) if staff else grants(),
    )
