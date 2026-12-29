"""Start build reviews from recorded events."""

import logging
from typing import TYPE_CHECKING

from squid.bot.voting.sessions import ensure_build_review
from squid.core.actors import ActingContext
from squid.core.builds.domain import BuildStatus
from squid.core.events import DomainEvent, UnsupportedEventVersionError

if TYPE_CHECKING:
    import squid.bot.app

logger = logging.getLogger(__name__)


class PostSubmittedBuildHandler:
    """Create or resume Discord review delivery for a submitted build."""

    _SCHEMA_VERSIONS = frozenset({1, 2})

    def __init__(self, bot: squid.bot.app.RedstoneSquid) -> None:
        self.bot = bot

    async def handle(self, event: DomainEvent, context: ActingContext) -> None:
        if event.schema_version not in self._SCHEMA_VERSIONS:
            msg = f"Unsupported build.submitted schema version {event.schema_version}"
            raise UnsupportedEventVersionError(msg)
        build = await self.bot.open(context).build_queries.get(event.aggregate_id)
        if build is None:
            logger.warning(
                "Cannot post a submitted build that no longer exists",
                extra={"squid.build.id": event.aggregate_id},
            )
            return
        if build.submission_status != BuildStatus.PENDING:
            return
        await ensure_build_review(self.bot, build)
