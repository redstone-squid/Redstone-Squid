"""PostgreSQL opaque-session repository."""

from collections.abc import Callable, Sequence
from typing import override
from uuid import UUID

from sqlalchemy import ColumnElement, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.accounts.models import Account
from squid.core.auth.application.ports import ImpersonationRepository, WebSessionRepository
from squid.core.auth.domain.sessions import WebSessionIdentity
from squid.core.auth.models.sessions import ImpersonationSession, ImpersonationUse, OAuthState, WebSession


class PostgresWebSessionRepository(WebSessionRepository):
    """Store OAuth state and browser sessions in the caller's transaction.

    Methods flush changes but do not commit. The caller must commit state
    consumption before performing an external OAuth exchange.
    """

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    @override
    async def save_state(self, state: OAuthState) -> None:
        """Store a login attempt, clearing out expired ones that never reached the callback."""
        session = self._active_session()
        expired = (
            select(OAuthState.state).where(OAuthState.expires_at <= Instant.now()).with_for_update(skip_locked=True)
        )
        await session.execute(delete(OAuthState).where(OAuthState.state.in_(expired)))
        session.add(state)
        await session.flush()

    @override
    async def consume_state(self, state: str, *, now: Instant) -> OAuthState | None:
        """Delete the state and return it if unexpired; expired state is also deleted."""
        session = self._active_session()
        model = await session.scalar(delete(OAuthState).where(OAuthState.state == state).returning(OAuthState))
        await session.flush()
        if model is None or model.expires_at <= now:
            return None
        return model

    @override
    async def create_session(
        self,
        *,
        token_hash: bytes,
        account_id: int,
        expires_at: Instant,
        user_agent: str | None,
    ) -> str:
        session = self._active_session()
        model = WebSession(
            token_hash=token_hash,
            account_id=account_id,
            expires_at=expires_at,
            user_agent=user_agent,
        )
        session.add(model)
        await session.flush()
        return str(model.id)

    @override
    async def authenticate(self, token_hash: bytes, *, now: Instant, seen_before: Instant) -> WebSessionIdentity | None:
        session = self._active_session()
        row = (
            await session.execute(
                select(WebSession, Account)
                .join(Account, Account.id == WebSession.account_id)
                .where(
                    WebSession.token_hash == token_hash,
                    WebSession.revoked_at.is_(None),
                    WebSession.expires_at > now,
                )
            )
        ).one_or_none()
        if row is None:
            return None
        web_session, account = row
        if web_session.last_seen_at < seen_before:
            await session.execute(
                update(WebSession)
                .where(WebSession.id == web_session.id, WebSession.last_seen_at < seen_before)
                .values(last_seen_at=now)
            )
            await session.flush()
        return WebSessionIdentity(str(web_session.id), account.id, web_session.created_at, account.title_baseline)

    @override
    async def revoke(self, token_hash: bytes, *, now: Instant) -> None:
        session = self._active_session()
        await session.execute(update(WebSession).where(WebSession.token_hash == token_hash).values(revoked_at=now))
        await session.flush()

    @override
    async def list_active(self, account_id: int, *, now: Instant) -> Sequence[WebSession]:
        rows = await self._active_session().scalars(
            select(WebSession).where(*self._active(account_id, now)).order_by(WebSession.created_at, WebSession.id)
        )
        return rows.all()

    @override
    async def revoke_owned(self, account_id: int, *, now: Instant, session_id: UUID) -> bool:
        revoked = await self._active_session().scalar(
            update(WebSession)
            .where(*self._active(account_id, now), WebSession.id == session_id)
            .values(revoked_at=now)
            .returning(WebSession.id)
        )
        return revoked is not None

    @override
    async def revoke_others(self, account_id: int, *, now: Instant, keep_session_id: UUID) -> int:
        revoked = await self._active_session().scalars(
            update(WebSession)
            .where(*self._active(account_id, now), WebSession.id != keep_session_id)
            .values(revoked_at=now)
            .returning(WebSession.id)
        )
        return len(revoked.all())

    @override
    async def delete_ended(self, cutoff: Instant) -> int:
        deleted = await self._active_session().scalars(
            delete(WebSession)
            .where(or_(WebSession.expires_at <= cutoff, WebSession.revoked_at <= cutoff))
            .returning(WebSession.id)
        )
        return len(deleted.all())

    @staticmethod
    def _active(account_id: int, now: Instant) -> tuple[ColumnElement[bool], ...]:
        return (
            WebSession.account_id == account_id,
            WebSession.revoked_at.is_(None),
            WebSession.expires_at > now,
        )


class PostgresImpersonationRepository(ImpersonationRepository):
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    @override
    async def add(self, session: ImpersonationSession) -> None:
        self._active_session().add(session)

    @override
    async def locked(self, session_id: UUID, operator_id: int, binding: str) -> ImpersonationSession | None:
        return await self._active_session().scalar(
            select(ImpersonationSession)
            .where(
                ImpersonationSession.id == session_id,
                ImpersonationSession.operator_id == operator_id,
                ImpersonationSession.binding == binding,
            )
            .with_for_update()
        )

    @override
    async def record_use(self, session_id: UUID, operation: str) -> UUID:
        use = ImpersonationUse(session_id=session_id, operation=operation)
        self._active_session().add(use)
        return use.id

    async def count_commit(self, use_id: UUID) -> None:
        """Count a transaction committed under this impersonated use."""
        await self._active_session().execute(
            update(ImpersonationUse).where(ImpersonationUse.id == use_id).values(commits=ImpersonationUse.commits + 1)
        )
