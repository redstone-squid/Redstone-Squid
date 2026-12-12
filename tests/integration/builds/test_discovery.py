"""Public discovery queries and first-approval search alerts."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildStatus
from squid.core.builds.infrastructure.queries import PostgresBuildQueries
from squid.core.builds.models import Door
from squid.core.events.models import DomainEvent
from squid.core.notifications.domain import NotificationKind, SubscriptionKind
from squid.core.notifications.infrastructure.repository import PostgresNotificationRepository
from squid.core.notifications.models import NotificationProfile, NotificationSubscription
from tests.support.build_edits import build_edit_session


async def test_saved_search_matches_the_new_projection_once_per_reader(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with build_edit_session(migrated_session_factory) as session:
        owner = Account()
        session.add(owner)
        await session.flush()
        builds = [
            Door(
                submitter_account_id=owner.id,
                submission_status=status,
                door_width=2,
                door_height=2,
                orientation="Door",
                width=width,
                height=4,
                depth=4,
            )
            for status, width in ((BuildStatus.APPROVED, 5), (BuildStatus.PENDING, 5), (BuildStatus.APPROVED, 6))
        ]
        session.add_all(builds)
        searches = [
            NotificationSubscription(account_id=owner.id, kind=SubscriptionKind.BUILD_SEARCH, search_query=q)
            for q in ("width:5", "height:4", "width:6")
        ]
        session.add(NotificationProfile(account_id=owner.id, dm_enabled=True))
        session.add_all(searches)
        await session.flush()
        build, _, other = builds
        event = DomainEvent(id=123, aggregate_kind="build", aggregate_id=build.id, event_type="build.confirmed")
        alerts = await PostgresNotificationRepository(lambda: session)._search_matches(session, event, build.id, {})
        assert len(alerts) == 1
        assert alerts[0].kind is NotificationKind.SEARCH_MATCH
        assert alerts[0].subscription_ids == (searches[0].id, searches[1].id)
        listing = PostgresBuildQueries(lambda: session)
        assert await listing.pick("width:5", None) == build.id
        assert await listing.pick("", "2026-01-01") == await listing.pick("", "2026-01-01")
        assert [row.id for row in await listing.similar(build)] == [other.id]
