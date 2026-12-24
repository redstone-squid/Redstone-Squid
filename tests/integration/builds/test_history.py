"""Editing scopes are mandatory; PostgreSQL records their complete transactional outcome."""

from functools import partial

import anyio
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildStatus
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.history import BuildEditContext
from squid.core.builds.history_models import BuildHistoryEntry, BuildHistorySnapshot, PendingBuildEdit
from squid.core.builds.infrastructure.edit_scope import build_edit_scope
from squid.core.builds.models import OtherBuild
from squid.core.pagination import PageSelector
from tests.support.database import TEST_WORKER


def edit_context() -> BuildEditContext:
    return BuildEditContext(operation="edit", source="test", actor_system="test_worker")


async def seed(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        account_id = account.id
    async with (
        SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow,
        uow.builds.editing(actor="test_worker", source="test"),
    ):
        build = OtherBuild(submitter_account_id=account_id, submission_status=BuildStatus.PENDING, description="first")
        await uow.builds.save(build)
        await uow.commit()
        assert build.id is not None
        return build.id


async def test_snapshot_reuse_pagination_and_final_state(sessions: async_sessionmaker[AsyncSession]) -> None:
    build_id = await seed(sessions)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    for description in ("second", "third"):
        async with factory() as uow, uow.builds.editing(actor="test_worker", source="test"):
            build = await uow.builds.get_for_update(build_id)
            assert build is not None
            build.description = "intermediate"
            await uow.builds.save(build)
            build.description = description
            # A tracked mutation without save must also be captured, at commit.
            await uow.commit()
    async with sessions() as session:
        entries = (await session.scalars(select(BuildHistoryEntry).order_by(BuildHistoryEntry.id))).all()
        assert len(entries) == 3
        assert await session.scalar(select(func.count()).select_from(BuildHistorySnapshot)) == 3
        assert entries[1].before_state_id == entries[0].after_state_id
        assert entries[2].before_state_id == entries[1].after_state_id
        assert await session.scalar(select(func.count()).select_from(PendingBuildEdit)) == 0
    async with factory() as uow:
        page = await uow.build_history.list_history(build_id, page_size=1)
        assert page.total == 3
        assert page.next is not None
        second = await uow.build_history.list_history(build_id, selector=page.next.selector(), page_size=1)
        assert second.prev is not None
        back = await uow.build_history.list_history(build_id, selector=second.prev.selector(), page_size=1)
        assert back.items == page.items
        detail = await uow.build_history.get_history_entry(build_id, page.items[0].id)
        assert detail is not None
        assert detail.before is not None
        assert detail.after is not None
        assert isinstance(detail.before.payload["build"], dict)
        assert isinstance(detail.after.payload["build"], dict)
        assert detail.before.payload["build"]["description"] == "second"
        assert detail.after.payload["build"]["description"] == "third"
        assert await uow.build_history.get_history_entry(build_id + 1, detail.id) is None


@pytest.fixture
async def sessions(migrated_session_factory: async_sessionmaker[AsyncSession]) -> async_sessionmaker[AsyncSession]:
    return migrated_session_factory


async def test_noops_bookkeeping_rollback_and_direct_sql(sessions: async_sessionmaker[AsyncSession]) -> None:
    build_id = await seed(sessions)
    async with sessions.begin() as session:
        await session.execute(
            text("UPDATE builds SET edited_time = now(), revision = revision + 1 WHERE id = :id"), {"id": build_id}
        )
    async with sessions.begin() as session, build_edit_scope(session, edit_context()):
        await session.execute(text("UPDATE builds SET description = 'transient' WHERE id = :id"), {"id": build_id})
        await session.execute(text("UPDATE builds SET description = 'first' WHERE id = :id"), {"id": build_id})
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
        with pytest.raises(ValueError, match="cancel"):  # noqa: PT012 -- verify rollback when a scope body fails
            async with uow.builds.editing(actor="test_worker", source="test"):
                build = await uow.builds.get(build_id)
                assert build is not None
                build.description = "rolled back"
                await uow.builds.save(build)
                raise ValueError("cancel")
    async with sessions.begin() as session, build_edit_scope(session, edit_context()):
        await session.execute(
            text("INSERT INTO build_links (build_id, url, media_type) VALUES (:id, 'https://example.com', 'image')"),
            {"id": build_id},
        )
        await session.execute(text("UPDATE builds SET description = 'second' WHERE id = :id"), {"id": build_id})
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
        page = await uow.build_history.list_history(build_id)
        assert page.total == 2
        detail = await uow.build_history.get_history_entry(build_id, page.items[0].id)
        assert detail is not None
        assert detail.after is not None
        assert detail.after.payload["links"] == [{"url": "https://example.com", "media_type": "image"}]


async def test_concurrent_edits_record_only_the_winner(sessions: async_sessionmaker[AsyncSession]) -> None:
    build_id = await seed(sessions)
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
        original = await uow.builds.get(build_id)
        assert original is not None
    results: list[str] = []

    async def write(description: str) -> None:
        draft = original.copy_for_edit()
        draft.description = description
        try:
            async with (
                SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow,
                uow.builds.editing(actor="test_worker", source="test"),
            ):
                await uow.builds.save(draft)
                await uow.commit()
            results.append("saved")
        except BuildRevisionMismatchError:
            results.append("stale")

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(write, "left")
        tasks.start_soon(write, "right")
    assert sorted(results) == ["saved", "stale"]
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
        assert (await uow.build_history.list_history(build_id)).total == 2


async def test_public_history_starts_with_published_values(sessions: async_sessionmaker[AsyncSession]) -> None:
    build_id = await seed(sessions)
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow, uow.builds.editing(actor="moderator", source="test"):
        build = await uow.builds.get_for_update(build_id)
        assert build is not None
        build.submission_status = BuildStatus.APPROVED
        build.description = "Published"
        await uow.commit()

    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
        history = await uow.build_history.public_page(
            build_id, {"description": "Description"}, selector=PageSelector(offset=0), page_size=1
        )
        assert history.total == 1
        (revision,) = history.items
        (description,) = [change for change in revision.changes if change.field == "description"]
        assert description.before is None
        assert description.after == "Published"
        assert description.label == "Description"
        assert revision.actor is None
        publication = await uow.build_history.publication(build)
        assert publication.approved_at == revision.at
        assert publication.history_count == history.total
        assert publication.submitted_by is not None
        assert publication.last_edited is not None
        assert publication.last_edited.at == revision.at

    earlier_id = await seed(sessions)
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow, uow.builds.editing(actor="moderator", source="test"):
        build = await uow.builds.get_for_update(build_id)
        assert build is not None
        build.predecessor_id, build.iteration_note = earlier_id, "Smaller"
        await uow.commit()
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
        history = await uow.build_history.public_page(build_id, {}, selector=PageSelector(offset=0), page_size=1)
        assert {change.field: change.after for change in history.items[0].changes} == {
            "earlier_version": earlier_id,
            "iteration_note": "Smaller",
        }
