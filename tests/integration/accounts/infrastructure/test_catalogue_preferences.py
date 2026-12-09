"""Account and tab isolation for saved catalogue choices."""

from functools import partial

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account, CataloguePreference
from squid.core.actors import ActingContext, AnonymousActor, UserActor
from squid.core.permissions.application.services import PermissionService
from squid.core.settings.application import SettingsService
from squid.core.settings.domain.runtime import RuntimeSettings
from tests.support.database import TEST_WORKER


async def test_catalogue_preferences_replace_and_clear_one_tab(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        first, second = Account(), Account()
        session.add_all([first, second])
        await session.flush()
        first_id, second_id = first.id, second.id

    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")
    for account_id, scope, filters, sort in (
        (first_id, "builds", "width:3", "width"),
        (second_id, "builds", "", "-width"),
        (first_id, "records", "criterion:fastest", ""),
        (first_id, "builds", "width:5", "-width"),
    ):
        async with factory() as uow:
            await uow.accounts.save_catalogue_preference(
                CataloguePreference(account_id=account_id, scope=scope, filters=filters, sort=sort)
            )
            await uow.commit()
    async with factory() as uow:
        rows = await uow.accounts.catalogue_preferences(first_id)
        assert {(row.scope, row.filters, row.sort) for row in rows} == {
            ("builds", "width:5", "-width"),
            ("records", "criterion:fastest", ""),
        }
        await uow.accounts.save_catalogue_preference(
            CataloguePreference(account_id=first_id, scope="builds", filters="", sort="")
        )
        await uow.commit()
    async with factory() as uow:
        assert [row.scope for row in await uow.accounts.catalogue_preferences(first_id)] == ["records"]
        assert [row.sort for row in await uow.accounts.catalogue_preferences(second_id)] == ["-width"]


async def test_title_preference_survives_discord_link_and_shared_titles_follow_runtime(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        tag_id = (
            await session.execute(
                text("""
            INSERT INTO tag_definitions (stable_key, display_name, normalized_name, authority, semantic_kind,
                restriction_type, value_type, moderation_status, render_template, opposite_names)
            VALUES ('test_no_glass', 'No Glass', 'no glass', 'official', 'restriction',
                'component', 'none', 'approved', '{name}', ARRAY['Glassful', 'Uses Glass'])
            RETURNING id
        """)
            )
        ).scalar_one()
        await session.execute(text("INSERT INTO tag_applicabilities VALUES (:id, 'Door')"), {"id": tag_id})

    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")
    settings = partial(SettingsService, uow_factory=factory, permissions=PermissionService(uow_factory=factory))
    guest = ActingContext.direct(AnonymousActor())
    discord = ActingContext.direct(UserActor(discord_user_id=12345))
    assert (await settings(actor=guest.effective).baseline_preferences()).effective is None

    async with migrated_session_factory.begin() as session:
        await session.execute(text("INSERT INTO messages (id, author_id) VALUES (100, 1), (101, 1)"))
        await session.execute(
            text("""
            INSERT INTO discord_posts (message_id, channel_id, resource_kind, resource_key, surface, suppressed_at)
            VALUES (100, 7, 'build', '1', 'build_card', NULL), (101, 7, 'build', '2', 'build_card', now())
        """)
        )

    await settings(actor=discord.effective).save_title_preference((tag_id, tag_id))
    option = (await settings(actor=discord.effective).baseline_preferences()).effective
    assert option is not None
    assert option.restrictions[0].opposite == "Glassful"
    assert option.restrictions[0].applies("door")
    assert (await settings(actor=discord.effective).baseline_preferences(shared=True)).effective is None
    async with factory() as uow:
        account = await uow.accounts.get_or_create_identity(IdentityProvider.DISCORD, "12345")
        runtime = await uow.settings.runtime(RuntimeSettings(), for_update=True)
        before = RuntimeSettings.model_validate(runtime)
        runtime.title_baseline = (tag_id,)
        await uow.settings.record_runtime_change(account.id, before, RuntimeSettings.model_validate(runtime))
        await uow.commit()
    async with migrated_session_factory() as session:
        queued = await session.execute(
            text("SELECT source_key, action FROM discord_sync_queue WHERE resource_kind = 'build'")
        )
        assert queued.all() == [("1", "refresh")]
    browser = ActingContext.direct(UserActor(account_id=account.id))
    assert (await settings(actor=browser.effective).baseline_preferences()).selection == (tag_id,)
    assert (await settings(actor=guest.effective).baseline_preferences()).effective == option
    await settings(actor=browser.effective).save_title_preference(())
    linked = ActingContext.direct(UserActor(account_id=account.id, discord_user_id=12345))
    assert (await settings(actor=linked.effective).baseline_preferences()).effective is None
    assert await settings(actor=linked.effective).effective_baseline(shared=True) == option
    assert await settings(actor=linked.effective).effective_baseline() is None
    await settings(actor=linked.effective).save_title_preference(None)
    assert await settings(actor=browser.effective).effective_baseline() == option
    async with migrated_session_factory.begin() as session:
        await session.execute(
            text("UPDATE accounts SET title_baseline = ARRAY[987654321] WHERE id = :id"), {"id": account.id}
        )
    assert await settings(actor=browser.effective).effective_baseline() is None
