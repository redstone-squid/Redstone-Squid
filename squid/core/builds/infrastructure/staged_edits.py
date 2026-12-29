"""PostgreSQL storage for changes staged in build editors."""

from collections.abc import Callable

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.application.staged_edits import StagedAnswer, StagedAnswers
from squid.core.builds.models import StagedBuildEdit


class PostgresStagedBuildEditRepository:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def get(self, account_id: int, build_id: int, *, since: Instant) -> StagedAnswers:
        stored = await self._active_session().scalar(
            select(StagedBuildEdit.answers).where(
                StagedBuildEdit.account_id == account_id,
                StagedBuildEdit.build_id == build_id,
                StagedBuildEdit.saved_at >= since,
            )
        )
        return {field_id: StagedAnswer(**answer) for field_id, answer in (stored or {}).items()}

    async def replace(self, account_id: int, build_id: int, answers: StagedAnswers, *, expired_before: Instant) -> None:
        session = self._active_session()
        own = and_(StagedBuildEdit.account_id == account_id, StagedBuildEdit.build_id == build_id)
        expired = StagedBuildEdit.saved_at < expired_before
        await session.execute(delete(StagedBuildEdit).where(expired if answers else or_(own, expired)))
        if not answers:
            return
        values = {
            "answers": {field_id: answer._asdict() for field_id, answer in answers.items()},
            "saved_at": Instant.now(),
        }
        await session.execute(
            insert(StagedBuildEdit)
            .values(account_id=account_id, build_id=build_id, **values)
            .on_conflict_do_update(index_elements=[StagedBuildEdit.account_id, StagedBuildEdit.build_id], set_=values)
        )
