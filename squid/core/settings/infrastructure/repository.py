"""SQLAlchemy server settings repository."""

from collections.abc import Callable, Collection, Iterable, Sequence
from itertools import batched

from sqlalchemy import ARRAY, BigInteger, any_, delete, literal, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from squid.core.accounts.models import Account
from squid.core.catalogue.domain.baseline import BaselineRestriction
from squid.core.edits.domain import Revision
from squid.core.edits.revisions import flush_revision
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.core.settings.models import (
    DiscordLocalePreference,
    DiscordTitlePreference,
    RuntimeSetting,
    RuntimeSettingChange,
    ServerSetting,
)
from squid.core.tags.models import TagDefinition


async def ensure_server_settings(session: AsyncSession, server_ids: Iterable[int | None]) -> Sequence[int]:
    """Create default settings rows for guilds that have none, in the caller's transaction.

    `server_settings` is the table of guilds the bot knows about, and several tables reference
    it by foreign key. Its rows are normally created when the bot joins a guild, but that event
    can be missed, so every write that stores a guild ID calls this first instead of assuming the
    row exists. Concurrent callers are safe: the insert skips rows that already exist.

    The new row's `in_server` keeps its default of true. Guild presence is owned by
    `SettingsService.guild_joined`, `guild_removed`, and `sync_presence`, which correct it.

    Args:
        session: The database session of the transaction that will reference the guilds.
        server_ids: Guild IDs to ensure. None, which stands for a DM, is skipped.

    Returns:
        The guild IDs whose rows this call created.
    """
    ids = sorted({server_id for server_id in server_ids if server_id is not None})
    if not ids:
        return ()
    created: list[int] = []
    for batch in batched(ids, 1000, strict=False):
        inserted = await session.scalars(
            insert(ServerSetting)
            .values([{"server_id": server_id} for server_id in batch])
            .on_conflict_do_nothing(index_elements=[ServerSetting.server_id])
            .returning(ServerSetting.server_id)
        )
        created.extend(inserted)
    return created


class PostgresSettingsRepository:
    """Load settings within the caller's unit of work."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def baseline_options(self, ids: Collection[int] | None = None) -> tuple[BaselineRestriction, ...]:
        statement = select(TagDefinition).where(
            TagDefinition.semantic_kind == "restriction",
            TagDefinition.value_type == "none",
            TagDefinition.moderation_status == "approved",
            TagDefinition.withdrawn.is_(False),
        )
        statement = statement.order_by(
            TagDefinition.title_rank.nulls_last(), TagDefinition.display_name, TagDefinition.id
        )
        if ids is not None:
            statement = statement.where(TagDefinition.id.in_(ids)).options(
                joinedload(TagDefinition.aliases), joinedload(TagDefinition.applicabilities)
            )
        else:
            statement = statement.options(
                selectinload(TagDefinition.aliases), selectinload(TagDefinition.applicabilities)
            )
        rows = (await self._active_session().scalars(statement)).unique()
        return tuple(
            BaselineRestriction(
                row.id,
                row.display_name,
                row.opposite_names[0] if row.opposite_names else BaselineRestriction.default_opposite(row.display_name),
                tuple(row.alias_names),
                tuple(a.build_kind for a in row.applicabilities),
            )
            for row in rows
        )

    async def discord_locale(self, discord_id: int) -> str | None:
        return await self._active_session().scalar(
            select(DiscordLocalePreference.locale).where(DiscordLocalePreference.discord_id == discord_id)
        )

    async def save_discord_locale(self, discord_id: int, locale: str | None) -> None:
        session = self._active_session()
        if locale is None:
            await session.execute(
                delete(DiscordLocalePreference).where(DiscordLocalePreference.discord_id == discord_id)
            )
        else:
            await session.execute(
                insert(DiscordLocalePreference)
                .values(discord_id=discord_id, locale=locale)
                .on_conflict_do_update(index_elements=[DiscordLocalePreference.discord_id], set_={"locale": locale})
            )

    async def time_zone(self, account_id: int) -> str | None:
        return await self._active_session().scalar(select(Account.time_zone).where(Account.id == account_id))

    async def save_time_zone(self, account_id: int, zone: str | None) -> None:
        await self._active_session().execute(update(Account).where(Account.id == account_id).values(time_zone=zone))

    async def title_preference(self, account: int | None, discord: int | None) -> tuple[int, ...] | None:
        if account is not None:
            return await self._active_session().scalar(select(Account.title_baseline).where(Account.id == account))
        if discord is not None:
            return await self._active_session().scalar(
                select(DiscordTitlePreference.title_baseline).where(DiscordTitlePreference.discord_id == discord)
            )
        return None

    async def save_title_preference(
        self, account: int | None, discord: int | None, value: tuple[int, ...] | None
    ) -> None:
        session = self._active_session()
        if account is not None:
            await session.execute(update(Account).where(Account.id == account).values(title_baseline=value))
        elif discord is not None:
            if value is None:
                await session.execute(
                    delete(DiscordTitlePreference).where(DiscordTitlePreference.discord_id == discord)
                )
            else:
                await session.execute(
                    insert(DiscordTitlePreference)
                    .values(discord_id=discord, title_baseline=value)
                    .on_conflict_do_update(index_elements=["discord_id"], set_={"title_baseline": value})
                )

    async def runtime(self, defaults: RuntimeSettings, *, for_update: bool = False) -> RuntimeSetting:
        session = self._active_session()
        statement = select(RuntimeSetting).where(RuntimeSetting.id == 1)
        if for_update:
            statement = statement.with_for_update()
        existing = await session.scalar(statement)
        if existing is not None:
            return existing
        # Seed from deployment configuration once; subsequent processes never overwrite it.
        await session.execute(insert(RuntimeSetting).values(id=1, **defaults.model_dump()).on_conflict_do_nothing())
        return (await session.scalars(statement)).one()

    async def flush_runtime_revision(self, row: RuntimeSetting, expected: Revision) -> Revision:
        return await flush_revision(self._active_session(), row, expected)

    async def flush_guild_revision(self, row: ServerSetting, expected: Revision) -> Revision:
        return await flush_revision(self._active_session(), row, expected)

    async def record_runtime_change(
        self, actor_account_id: int, before: RuntimeSettings, after: RuntimeSettings
    ) -> None:
        session = self._active_session()
        if before.title_baseline != after.title_baseline:
            await session.execute(
                text("""
                SELECT public.upsert_discord_sync_request(resource_kind, resource_key, 'refresh')
                FROM (
                    SELECT DISTINCT resource_kind, resource_key FROM discord_posts
                    WHERE resource_kind IN ('build', 'vote_session') AND suppressed_at IS NULL
                    ORDER BY resource_kind, resource_key
                ) AS live_posts
            """)
            )
        session.add(
            RuntimeSettingChange(
                actor_account_id=actor_account_id,
                before=before.model_dump(mode="json"),
                after=after.model_dump(mode="json"),
            )
        )

    async def get(self, server_id: int, *, for_update: bool = False) -> ServerSetting | None:
        statement = select(ServerSetting).where(ServerSetting.server_id == server_id)
        if for_update:
            statement = statement.with_for_update()
        return await self._active_session().scalar(statement)

    async def get_many(self, server_ids: Iterable[int]) -> Sequence[ServerSetting]:
        return (
            await self._active_session().scalars(select(ServerSetting).where(ServerSetting.server_id.in_(server_ids)))
        ).all()

    async def get_or_create_for_update(self, server_id: int) -> ServerSetting:
        """Create a missing row safely under concurrent first writes, then lock it."""
        session = self._active_session()
        await ensure_server_settings(session, (server_id,))
        return (
            await session.scalars(select(ServerSetting).where(ServerSetting.server_id == server_id).with_for_update())
        ).one()

    async def sync_presence(self, present_server_ids: Collection[int]) -> tuple[Sequence[int], Sequence[int]]:
        """Make `in_server` true exactly for the given guilds, creating rows for new ones.

        Returns:
            The guilds that became present (including newly created rows) and the guilds
            that became absent.
        """
        session = self._active_session()
        ids = list(present_server_ids)
        created = set(await ensure_server_settings(session, ids))
        present = ServerSetting.server_id == any_(literal(ids, type_=ARRAY(BigInteger)))
        flipped = (
            await session.execute(
                update(ServerSetting)
                .where(ServerSetting.in_server.is_distinct_from(present))
                .values(in_server=present, revision=ServerSetting.revision + 1)
                .returning(ServerSetting.server_id, ServerSetting.in_server)
            )
        ).all()
        joined = sorted(created | {server_id for server_id, in_server in flipped if in_server})
        left = sorted(server_id for server_id, in_server in flipped if not in_server)
        return joined, left
