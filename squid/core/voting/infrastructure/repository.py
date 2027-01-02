"""SQLAlchemy voting repository."""

from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Any

from advanced_alchemy.repository import SQLAlchemyAsyncRepository
from sqlalchemy import BigInteger, ColumnElement, Select, Text, case, delete, func, insert, select, update
from sqlalchemy import cast as cast_sql
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.selectable import ScalarSelect
from whenever import Instant

from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import AccountIdentity
from squid.core.builds.domain.credits import CreditRole
from squid.core.builds.models import Build
from squid.core.creators.infrastructure.attribution import credit_creators
from squid.core.creators.infrastructure.names import account_names
from squid.core.errors import DataIntegrityError
from squid.core.messages.errors import MessageNotFoundError
from squid.core.messages.models import Message
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.posts.models import DiscordPost
from squid.core.scores import round_score
from squid.core.settings.infrastructure.repository import ensure_server_settings
from squid.core.settings.models import ServerSetting
from squid.core.submissions.application.reviews import SubmissionStatus
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.voting.domain import (
    DEFAULT_ANNOUNCEMENT,
    DEFAULT_VOTE_MENU,
    BallotChange,
    BuildEditVoteTarget,
    BuildVoteTarget,
    EmojiPreset,
    GenericPoll,
    PollScope,
    ResultAnnouncement,
    ReviewFilters,
    ReviewSort,
    RoleWeight,
    StoredVoteMutation,
    Thresholds,
    VoteAlias,
    VoteChange,
    VoteChoice,
    VoteKind,
    VoteMenu,
    VoteMessage,
    VoteOption,
    Voter,
    VoteSelection,
    VoteSessionResult,
    VoteSessionSnapshot,
    VoteStatus,
    VoteTarget,
    VoteVisibility,
)
from squid.core.voting.domain.models import VoteConfiguration
from squid.core.voting.errors import VoteSessionNotFoundError
from squid.core.voting.models import (
    BuildVoteSession,
    GenericVoteRoleWeight,
    GenericVoteSession,
    GuildVoteEmoji,
    GuildVoteRoleWeight,
    PollSchedule,
    Vote,
    VoteBallotEvent,
    VoteSession,
    VoteSessionOption,
    VoteSessionOptionAlias,
)
from squid.core.voting.schedules import PollSettings, ScheduledPoll


@dataclass(frozen=True, slots=True)
class _Pick:
    """An option being selected, with the ballot's weight for it and the emoji it was selected with."""

    weight: float
    emoji: str | None


_LOAD_MENU = (selectinload(VoteSession.options), selectinload(VoteSession.aliases))


class _VoteSessionModelRepository(SQLAlchemyAsyncRepository[VoteSession]):
    model_type = VoteSession


class PostgresVoteRepository:
    """Store voting sessions, their ballots, and the messages that display them in PostgreSQL.

    VoteService supplies eligibility decisions and ballot weights. This
    repository records ballots and closes build reviews once their
    quorum has voted and their net score reaches a threshold. Generic polls close
    through an explicit request or the service's deadline scheduler instead.

    Before changing ballots or closing a vote, lock its
    VoteSession row. Concurrent updates to the same voting session then take
    turns, so the threshold check sees earlier committed changes. The database
    session comes from the surrounding unit of work, which also commits or rolls
    back the transaction; repository methods do not commit on their own.
    """

    def __init__(self, active_session: Callable[[], AsyncSession]):
        self._active_session = active_session

    async def schedule_poll(self, draft: ScheduledPoll) -> int:
        session = self._active_session()
        row = PollSchedule(
            account_id=draft.account_id,
            discord_id=draft.discord_id,
            guild_id=draft.guild_id,
            channel_id=draft.channel_id,
            starts=draft.starts,
            next_attempt=draft.starts,
            settings=draft.settings.model_dump(mode="json"),
        )
        session.add(row)
        await session.flush()
        return row.id

    async def scheduled_polls(
        self, *, guild_id: int | None = None, schedule_id: int | None = None, due: Instant | None = None
    ) -> Sequence[ScheduledPoll]:
        query = select(PollSchedule)
        if guild_id is not None:
            query = query.where(PollSchedule.guild_id == guild_id)
        if schedule_id is not None:
            query = query.where(PollSchedule.id == schedule_id)
        if due is not None:
            query = query.where(PollSchedule.next_attempt <= due).order_by(PollSchedule.next_attempt).limit(25)
        rows = await self._active_session().scalars(query.order_by(PollSchedule.starts, PollSchedule.id))
        return [
            ScheduledPoll(
                row.id,
                row.account_id,
                row.discord_id,
                row.guild_id,
                row.channel_id,
                row.starts,
                PollSettings.model_validate(row.settings),
                row.failures,
                row.next_attempt is None,
            )
            for row in rows
        ]

    async def remove_schedule(self, schedule_id: int) -> bool:
        return (
            await self._active_session().scalar(
                delete(PollSchedule).where(PollSchedule.id == schedule_id).returning(PollSchedule.id)
            )
            is not None
        )

    async def retry_schedule(self, draft: ScheduledPoll, when: Instant | None) -> bool:
        return (
            await self._active_session().scalar(
                update(PollSchedule)
                .where(PollSchedule.id == draft.id, PollSchedule.failures == draft.failures)
                .values(failures=draft.failures + 1, next_attempt=when)
                .returning(PollSchedule.id)
            )
            is not None
        )

    async def create_build_edit_session(
        self,
        *,
        author_account_id: int,
        thresholds: Thresholds,
        staff_review_at: Instant,
        target: BuildEditVoteTarget,
        submitter_account_id: int,
        revising: bool = False,
    ) -> int:
        """Open a review vote on a proposed edit, with its submission.

        `revising` moves the existing submission `target.submission_id`, which staff sent back
        for changes, to this vote and back into review.
        """
        session = self._active_session()
        guild_ids = (
            await session.scalars(
                select(GuildVoteEmoji.guild_id).where(GuildVoteEmoji.kind == VoteKind.BUILD_EDIT).distinct()
            )
        ).all()
        presets = await self.get_emoji_presets(guild_ids, VoteKind.BUILD_EDIT) if guild_ids else {}
        menu = VoteMenu.shared((DEFAULT_VOTE_MENU, *(preset.menu for preset in presets.values()))).validated(
            VoteKind.BUILD_EDIT
        )
        session_id = await self._create_session(
            session, author_account_id, VoteKind.BUILD_EDIT, thresholds, menu, staff_review_at=staff_review_at
        )
        assert target.submission_id is not None
        content: dict[str, object] = {
            "patch": dict(target.patch),
            "changes": list(target.changes),
            **({"comment": target.comment} if target.comment else {}),
        }
        if revising:
            await session.execute(
                update(BuildSubmission)
                .where(
                    BuildSubmission.id == target.submission_id,
                    BuildSubmission.decision == SubmissionStatus.CHANGES_REQUESTED,
                )
                .values(
                    edit_vote_id=session_id,
                    base_revision=target.revision,
                    content=content,
                    decision=SubmissionStatus.PENDING,
                )
            )
        else:
            session.add(
                BuildSubmission(
                    id=target.submission_id,
                    build_id=target.build_id,
                    submitter_account_id=submitter_account_id,
                    edit_vote_id=session_id,
                    base_revision=target.revision,
                    content=content,
                )
            )
            await session.flush()
        await session.execute(
            insert(BuildVoteSession).values(
                vote_session_id=session_id,
                build_id=target.build_id,
                changes=list(target.changes),
                comment=target.comment,
                public_suggestion=target.public_suggestion,
                proposal_revision=target.revision,
                submission_id=target.submission_id,
                proposal_patch=dict(target.patch),
            )
        )
        return session_id

    async def get_or_create_build_submission_session(
        self,
        *,
        author_account_id: int,
        thresholds: Thresholds,
        staff_review_at: Instant,
        build_id: int,
        changes: Sequence[VoteChange],
        menu: VoteMenu = DEFAULT_VOTE_MENU,
    ) -> int:
        """Return the earliest build review session, creating it under a per-build transaction lock.

        An existing session is reused even when closed. The caller must keep the
        transaction open through commit to serialize concurrent creation attempts.
        """
        menu = menu.validated(VoteKind.BUILD)
        session = self._active_session()
        lock_key = f"build-submission-vote:{build_id}"
        await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0))))
        existing = await session.scalar(
            select(BuildVoteSession.vote_session_id)
            .join(VoteSession, VoteSession.id == BuildVoteSession.vote_session_id)
            .where(
                BuildVoteSession.build_id == build_id,
                VoteSession.kind == VoteKind.BUILD,
                BuildVoteSession.reviewed_revision
                == select(Build.revision).where(Build.id == build_id).scalar_subquery(),
            )
            .order_by(BuildVoteSession.vote_session_id)
            .limit(1)
        )
        if existing is not None:
            return existing
        session_id = await self._create_session(
            session, author_account_id, VoteKind.BUILD, thresholds, menu, staff_review_at=staff_review_at
        )
        await session.execute(
            insert(BuildVoteSession).values(
                vote_session_id=session_id,
                build_id=build_id,
                changes=list(changes),
                submission_id=select(BuildSubmission.id)
                .where(BuildSubmission.build_id == build_id, BuildSubmission.edit_vote_id.is_(None))
                .limit(1)
                .scalar_subquery(),
                reviewed_revision=select(Build.revision).where(Build.id == build_id).scalar_subquery(),
            )
        )
        return session_id

    async def create_generic_session(
        self,
        *,
        author_account_id: int,
        question: str,
        visibility: VoteVisibility,
        deadline: Instant,
        menu: VoteMenu,
        guild_id: int | None = None,
        scope: PollScope = PollScope.GUILD,
        publication_channel_id: int | None = None,
        publication_guild_id: int | None = None,
        role_weights: Sequence[RoleWeight] = (),
        multiple_choice: bool = False,
        winner_count: int = 1,
        announcement: ResultAnnouncement = DEFAULT_ANNOUNCEMENT,
        description: str = "",
    ) -> int:
        menu = menu.validated(VoteKind.GENERIC)
        session = self._active_session()
        session_id = await self._create_session(session, author_account_id, VoteKind.GENERIC, None, menu)
        await ensure_server_settings(session, (guild_id,))
        await session.execute(
            insert(GenericVoteSession).values(
                vote_session_id=session_id,
                guild_id=guild_id,
                publication_channel_id=publication_channel_id,
                publication_guild_id=publication_guild_id,
                question=question,
                description=description,
                visibility=visibility,
                scope=scope,
                multiple_choice=multiple_choice,
                winner_count=winner_count,
                announce_in_channels=announcement.in_channels,
                announcement_channel_id=announcement.channel_id,
                announce_to_author=announcement.dm_author,
                deadline=deadline,
            )
        )
        if role_weights:
            await session.execute(
                insert(GenericVoteRoleWeight),
                [
                    {"vote_session_id": session_id, "role_id": weight.role_id, "multiplier": weight.multiplier}
                    for weight in role_weights
                ],
            )
        return session_id

    async def attach_message(self, vote_session_id: int, message_id: int) -> None:
        """Attach one recorded message to a vote session, tolerating an exact replay.

        A message belongs to at most one resource, while the partial unique index on
        ``discord_posts`` prevents a second live card for this session in the same
        channel. Retrying the same pair is a no-op; silently accepting a different
        resource for the same message would make the caller believe the wrong card was
        attached, so that case is rejected explicitly.
        """
        session = self._active_session()
        if await session.scalar(select(VoteSession.id).where(VoteSession.id == vote_session_id)) is None:
            raise VoteSessionNotFoundError(vote_session_id)
        channel_id = await session.scalar(select(Message.channel_id).where(Message.id == message_id))
        if channel_id is None:
            raise MessageNotFoundError(message_id)

        expected = (channel_id, "vote_session", str(vote_session_id), "vote_card")
        existing = await session.execute(
            select(
                DiscordPost.channel_id,
                DiscordPost.resource_kind,
                DiscordPost.resource_key,
                DiscordPost.surface,
            ).where(DiscordPost.message_id == message_id)
        )
        existing_values = existing.one_or_none()
        if existing_values is not None:
            if existing_values == expected:
                return
            msg = "Discord message is already attached to a different resource."
            raise DataIntegrityError(
                msg,
                context={"message_id": message_id, "vote_session_id": vote_session_id},
            )

        attached = await session.scalar(
            pg_insert(DiscordPost)
            .values(
                message_id=message_id,
                channel_id=channel_id,
                resource_kind="vote_session",
                resource_key=str(vote_session_id),
                surface="vote_card",
                applied_revision=0,
            )
            .on_conflict_do_nothing(index_elements=[DiscordPost.message_id])
            .returning(DiscordPost.message_id)
        )
        if attached is not None:
            return

        # A concurrent exact replay may have won after the read above. The
        # primary-key conflict is the only one the insert suppresses; the live
        # resource/channel uniqueness constraint still rejects a second card.
        raced = await session.execute(
            select(
                DiscordPost.channel_id,
                DiscordPost.resource_kind,
                DiscordPost.resource_key,
                DiscordPost.surface,
            ).where(DiscordPost.message_id == message_id)
        )
        if raced.one_or_none() != expected:
            msg = "Discord message was concurrently attached to a different resource."
            raise DataIntegrityError(
                msg,
                context={"message_id": message_id, "vote_session_id": vote_session_id},
            )

    @staticmethod
    async def _create_session(
        session: AsyncSession,
        author_account_id: int,
        kind: VoteKind,
        thresholds: Thresholds | None,
        menu: VoteMenu,
        *,
        staff_review_at: Instant | None = None,
    ) -> int:
        session_id = (
            await session.execute(
                insert(VoteSession)
                .values(
                    status=VoteStatus.OPEN,
                    result=VoteSessionResult.PENDING,
                    author_account_id=author_account_id,
                    kind=kind,
                    pass_threshold=None if thresholds is None else thresholds.pass_threshold,
                    fail_threshold=None if thresholds is None else thresholds.fail_threshold,
                    quorum=None if thresholds is None else thresholds.quorum,
                    staff_review_at=staff_review_at,
                )
                .returning(VoteSession.id)
            )
        ).scalar_one()
        await session.execute(
            insert(VoteSessionOption),
            [
                {
                    "vote_session_id": session_id,
                    "identifier": option.id,
                    "choice": option.choice.value,
                    "label": option.label,
                    "multiplier": option.multiplier,
                    "position": position,
                }
                for position, option in enumerate(menu.options)
            ],
        )
        positions: dict[int | None, int] = {}
        aliases = []
        for alias in menu.aliases:
            position = positions[alias.guild_id] = positions.get(alias.guild_id, -1) + 1
            aliases.append(
                {
                    "vote_session_id": session_id,
                    "option_identifier": alias.option_id,
                    "guild_id": alias.guild_id,
                    "emoji": alias.emoji,
                    "position": position,
                }
            )
        if aliases:
            await session.execute(insert(VoteSessionOptionAlias), aliases)
        return session_id

    @staticmethod
    def _card_session_id(message_id: int) -> ScalarSelect[int]:
        # Cast only the live vote card's key so the session lookup uses its numeric primary key.
        return (
            select(cast_sql(DiscordPost.resource_key, BigInteger))
            .where(
                DiscordPost.message_id == message_id,
                DiscordPost.resource_kind == "vote_session",
                DiscordPost.suppressed_at.is_(None),
            )
            .scalar_subquery()
        )

    async def open_session_id_for_message(self, message_id: int) -> int | None:
        statement = select(VoteSession.id).where(
            VoteSession.id == self._card_session_id(message_id), VoteSession.status == VoteStatus.OPEN
        )
        return await self._active_session().scalar(statement)

    async def get_by_message(self, message_id: int) -> VoteSessionSnapshot | None:
        session = self._active_session()
        statement = select(VoteSession).options(*_LOAD_MENU).where(VoteSession.id == self._card_session_id(message_id))
        row = await session.scalar(statement)
        return None if row is None else await self._to_snapshot(session, row)

    async def get(self, vote_session_id: int) -> VoteSessionSnapshot | None:
        session = self._active_session()
        row = await _VoteSessionModelRepository(session=session, load=list(_LOAD_MENU)).get_one_or_none(
            id=vote_session_id
        )
        return None if row is None else await self._to_snapshot(session, row)

    async def list_open(self, kind: VoteKind) -> Sequence[VoteSessionSnapshot]:
        session = self._active_session()
        rows = await _VoteSessionModelRepository(session=session, load=list(_LOAD_MENU)).get_many(
            VoteSession.status == VoteStatus.OPEN, VoteSession.kind == kind
        )
        return await self._snapshots(session, rows)

    async def list_reviews(
        self, filters: ReviewFilters, *, sort: ReviewSort, selector: PageSelector, page_size: int
    ) -> Page[VoteSessionSnapshot]:
        session = self._active_session()
        key = (
            func.coalesce(VoteSession.closed_at, VoteSession.created_at)
            if sort is ReviewSort.DECIDED
            else VoteSession.id
        )
        order = KeysetOrder(sort, key, VoteSession.id, descending=sort is not ReviewSort.OLDEST)
        page = await order.page(
            session,
            _reviews(select(VoteSession).options(*_LOAD_MENU), filters),
            selector,
            page_size=page_size,
        )
        return page.with_items(await self._snapshots(session, page.items))

    async def list_network_polls(
        self, statuses: Collection[VoteStatus], *, selector: PageSelector, page_size: int
    ) -> Page[VoteSessionSnapshot]:
        session = self._active_session()
        statement = (
            select(VoteSession)
            .options(*_LOAD_MENU)
            .join(GenericVoteSession, GenericVoteSession.vote_session_id == VoteSession.id)
            .where(GenericVoteSession.scope == PollScope.NETWORK)
        )
        if statuses:
            statement = statement.where(VoteSession.status.in_(statuses))
        order = KeysetOrder("newest", VoteSession.id, VoteSession.id, descending=True)
        page = await order.page(session, statement, selector, page_size=page_size)
        return page.with_items(await self._snapshots(session, page.items))

    async def transition_poll(
        self,
        snapshot: VoteSessionSnapshot,
        status: VoteStatus,
        *,
        retry_at: Instant | None = None,
        unreadable: Sequence[int] = (),
        deadline: Instant | None = None,
        question: str | None = None,
        description: str | None = None,
        actor_id: int | None = None,
        reason: str = "",
        claim: bool = False,
    ) -> VoteSessionSnapshot | None:
        session = self._active_session()
        row = await self._lock_session_row(session, snapshot.id)
        poll = await session.get(GenericVoteSession, snapshot.id)
        if (
            row is None
            or poll is None
            or snapshot.poll is None
            or row.status != snapshot.status
            or poll.count_revision != snapshot.poll.count_revision
        ):
            return None
        now = Instant.now().round("microsecond", mode="floor")
        row.status = status
        poll.count_revision += 1
        poll.retry_at = retry_at
        if claim:
            poll.voting_ended_at = None
            poll.count_attempts = 1 if snapshot.status is VoteStatus.REVIEW else poll.count_attempts + 1
        else:
            poll.unreadable_cards = list(unreadable)
        if status in (VoteStatus.REVIEW, VoteStatus.CLOSED, VoteStatus.VOID) and poll.voting_ended_at is None:
            poll.voting_ended_at = now
        if deadline is not None:
            poll.deadline = deadline
            poll.count_attempts = 0
            poll.voting_ended_at = None
        if question is not None:
            poll.question = question
        if description is not None:
            poll.description = description
        if question is not None or description is not None:
            poll.edited_at = now
        if status in (VoteStatus.CLOSED, VoteStatus.VOID):
            row.result = VoteSessionResult.CANCELLED
        if actor_id is not None:
            poll.review_history = [
                *poll.review_history,
                dict(
                    actor=actor_id,
                    at=str(now),
                    status=status.value,
                    reason=reason,
                    prior_deadline=str(snapshot.poll.deadline),
                    prior_question=snapshot.poll.question,
                    prior_description=snapshot.poll.description,
                    unreadable=list(snapshot.poll.unreadable_cards),
                ),
            ]
        await session.flush()
        return await self._to_snapshot(session, row)

    @staticmethod
    def _has_card_in(guild_id: int) -> ColumnElement[bool]:
        return cast_sql(VoteSession.id, Text).in_(
            select(DiscordPost.resource_key)
            .join(Message, Message.id == DiscordPost.message_id)
            .where(DiscordPost.resource_kind == "vote_session", Message.guild_id == guild_id)
        )

    async def guild_polls(self, guild_id: int, *, ended_since: Instant, limit: int) -> Sequence[VoteSessionSnapshot]:
        session = self._active_session()
        is_open = VoteSession.status == VoteStatus.OPEN
        # A poll still being counted has no end time yet.
        ended_at = func.coalesce(GenericVoteSession.voting_ended_at, GenericVoteSession.deadline)
        rows = await session.scalars(
            select(VoteSession)
            .options(*_LOAD_MENU)
            .join(GenericVoteSession, GenericVoteSession.vote_session_id == VoteSession.id)
            .where(
                self._has_card_in(guild_id),
                VoteSession.status != VoteStatus.VOID,
                is_open | (ended_at >= ended_since),
            )
            .order_by(is_open.desc(), case((is_open, GenericVoteSession.deadline)), ended_at.desc(), VoteSession.id)
            .limit(limit)
        )
        return await self._snapshots(session, rows.all())

    async def pending_reviews(self, guild_id: int) -> Sequence[VoteSessionSnapshot]:
        session = self._active_session()
        rows = await session.scalars(
            select(VoteSession)
            .options(*_LOAD_MENU)
            .join(GenericVoteSession, GenericVoteSession.vote_session_id == VoteSession.id)
            .where(
                VoteSession.status == VoteStatus.REVIEW,
                (GenericVoteSession.guild_id == guild_id)
                | (GenericVoteSession.guild_id.is_(None) & self._has_card_in(guild_id)),
            )
            .order_by(VoteSession.id)
        )
        return await self._snapshots(session, rows.all())

    async def list_due(self, now: Instant) -> Sequence[VoteSessionSnapshot]:
        session = self._active_session()
        rows = (
            await session.scalars(
                select(VoteSession)
                .options(*_LOAD_MENU)
                .join(GenericVoteSession, GenericVoteSession.vote_session_id == VoteSession.id)
                .where(
                    ((VoteSession.status == VoteStatus.OPEN) & (GenericVoteSession.deadline <= now))
                    | ((VoteSession.status == VoteStatus.COUNTING) & (GenericVoteSession.retry_at <= now))
                )
            )
        ).all()
        return await self._snapshots(session, rows)

    async def cast_vote(
        self,
        vote_session_id: int,
        voter: Voter,
        option: VoteOption,
        weight: float,
        *,
        guild_id: int | None = None,
        emoji: str | None = None,
        toggle: bool = True,
        count_revision: int | None = None,
    ) -> StoredVoteMutation | None:
        """Select an option in an open session, returning None if missing or closed.

        The option replaces the voter's previous one, or joins it in a multiple-choice poll.
        `guild_id` and `emoji` record the card and alias it was selected with, if any.
        Selecting an option already on the ballot takes it off unless `toggle` is false.
        """
        session = self._active_session()
        row = await self._lock_ballots(session, vote_session_id, count_revision)
        if row is None:
            return None
        held = await self._ballot(session, row.id, voter)
        wanted = dict.fromkeys(held) if await self._takes_multiple(session, row) else {}
        # Aliases of the same option toggle the same ballot: ✅ after 👍 still means "approve".
        if toggle and option.id in held:
            wanted.pop(option.id, None)
        else:
            wanted[option.id] = _Pick(weight, emoji)
        return await self._write_ballot(session, row, voter, held, wanted, guild_id)

    async def choose(
        self,
        vote_session_id: int,
        voter: Voter,
        options: Sequence[VoteOption],
        weight: float,
        *,
        guild_id: int | None = None,
        emojis: Mapping[str, str] = {},
    ) -> StoredVoteMutation | None:
        """Make the voter's ballot select exactly `options`, returning None if the session is missing or closed.

        `emojis` gives the alias of each option on the card in `guild_id`, by option ID.
        """
        session = self._active_session()
        row = await self._lock_ballots(session, vote_session_id)
        if row is None:
            return None
        held = await self._ballot(session, row.id, voter)
        wanted = {option.id: _Pick(weight * option.multiplier, emojis.get(option.id)) for option in options}
        return await self._write_ballot(session, row, voter, held, wanted, guild_id)

    async def clear_vote(
        self, vote_session_id: int, voter: Voter, *, change: BallotChange = BallotChange.CLEAR
    ) -> StoredVoteMutation | None:
        """Remove a ballot from an open session and check thresholds.

        `change` records why: the voter withdrew it, or staff voided it. Removing a
        ballot the voter does not have records nothing.
        """
        session = self._active_session()
        row = await self._lock_ballots(session, vote_session_id)
        if row is None:
            return None
        held = await self._ballot(session, row.id, voter)
        return await self._write_ballot(session, row, voter, held, {}, None, removal=change)

    async def give_reasons(
        self, vote_session_id: int, voter: Voter, reasons: Sequence[str]
    ) -> StoredVoteMutation | None:
        """Replace the reasons on the voter's deny ballot, returning None if the session is missing or closed.

        A voter without a deny ballot has nothing to explain, so nothing changes.
        """
        session = self._active_session()
        row = await self._lock_ballots(session, vote_session_id)
        if row is None:
            return None
        denials = {option.identifier for option in row.options if option.choice is VoteChoice.DENY}
        for option_id, vote in (await self._ballot(session, row.id, voter)).items():
            if option_id in denials:
                vote.reasons = list(reasons)
        await session.flush()
        return StoredVoteMutation(await self._to_snapshot(session, row))

    async def _lock_ballots(
        self, session: AsyncSession, vote_session_id: int, count_revision: int | None = None
    ) -> VoteSession | None:
        """Lock a session whose ballots may change: an open one, or one still counting `count_revision`."""
        row = await self._lock_session_row(session, vote_session_id)
        if row is None or count_revision is None:
            return row if row is not None and row.status is VoteStatus.OPEN else None
        poll = await session.get(GenericVoteSession, vote_session_id)
        counting = row.status is VoteStatus.COUNTING and poll is not None and poll.count_revision == count_revision
        return row if counting else None

    async def _write_ballot(
        self,
        session: AsyncSession,
        row: VoteSession,
        voter: Voter,
        held: Mapping[str, Vote],
        wanted: Mapping[str, _Pick | None],
        guild_id: int | None,
        *,
        removal: BallotChange = BallotChange.CLEAR,
    ) -> StoredVoteMutation:
        """Change a locked session's ballot from `held` to `wanted`, record the changes and check thresholds.

        A None pick stays as it is, apart from its weight: a ballot has the one it was last cast with.
        """
        if unknown := wanted.keys() - {stored.identifier for stored in row.options}:
            # Options are written once with the session, so the service cannot have resolved
            # an option the session does not store.
            msg = "Vote option is not one of the session's options."
            raise DataIntegrityError(msg, context={"vote_session_id": row.id, "option_ids": sorted(unknown)})
        if guild_id is not None:
            await ensure_server_settings(session, (guild_id,))
        events: list[dict[str, object]] = []
        freed = [vote for option_id, vote in held.items() if option_id not in wanted]
        if held and not wanted:
            events.append({"change": removal})
        elif freed and await self._takes_multiple(session, row):
            # Elsewhere the cast that follows says enough, because it replaces the option before it.
            events.extend({"change": removal, "option_identifier": vote.option_identifier} for vote in freed)
        weight = max((pick.weight for pick in wanted.values() if pick is not None), default=None)
        for option_id, pick in wanted.items():
            vote = held.get(option_id)
            if pick is None:
                if vote is not None and weight is not None:
                    vote.weight = weight
                continue
            values: dict[str, Any] = {
                "option_identifier": option_id,
                "guild_id": guild_id,
                "emoji": pick.emoji,
                "weight": pick.weight,
            }
            if vote is not None and all(getattr(vote, name) == value for name, value in values.items()):
                continue
            if vote is None and not freed:
                session.add(
                    Vote(
                        vote_session_id=row.id,
                        account_id=voter.account_id,
                        discord_user_id=voter.discord_user_id,
                        reasons=[],
                        **values,
                    )
                )
            else:
                if vote is None:
                    vote = freed.pop()
                    # Reasons explain the option they were given for.
                    vote.reasons = []
                for name, value in values.items():
                    setattr(vote, name, value)
            events.append({"change": BallotChange.CAST, **values})
        for vote in freed:
            await session.delete(vote)
        await session.flush()
        for event in events:
            await session.execute(
                insert(VoteBallotEvent).values(vote_session_id=row.id, **_voter_columns(voter), **event)
            )
        just_closed = await self._close_at_threshold(session, row)
        return StoredVoteMutation(await self._to_snapshot(session, row), just_closed)

    @staticmethod
    async def _takes_multiple(session: AsyncSession, row: VoteSession) -> bool:
        poll = await session.get(GenericVoteSession, row.id) if row.kind is VoteKind.GENERIC else None
        return poll is not None and poll.multiple_choice

    @staticmethod
    async def _ballot(session: AsyncSession, vote_session_id: int, voter: Voter) -> dict[str, Vote]:
        """Return the options on the voter's ballot in a locked session, by option ID.

        An account first takes over the ballot one of its Discord identities cast
        before the account could vote, so one person never holds two ballots. The
        account's own ballot wins if it already has one.
        """
        ballots = select(Vote).where(Vote.vote_session_id == vote_session_id).order_by(Vote.id)
        if voter.account_id is None:
            votes = await session.scalars(ballots.where(Vote.discord_user_id == voter.discord_user_id))
            return {vote.option_identifier: vote for vote in votes}
        own = {
            vote.option_identifier: vote
            for vote in await session.scalars(ballots.where(Vote.account_id == voter.account_id))
        }
        identities = select(cast_sql(AccountIdentity.subject, BigInteger)).where(
            AccountIdentity.account_id == voter.account_id, AccountIdentity.provider == IdentityProvider.DISCORD
        )
        placeholders = (await session.scalars(ballots.where(Vote.discord_user_id.in_(identities)))).all()
        adopted = None if own or not placeholders else placeholders[0].discord_user_id
        for placeholder in placeholders:
            if placeholder.discord_user_id == adopted:
                placeholder.account_id, placeholder.discord_user_id = voter.account_id, None
                own[placeholder.option_identifier] = placeholder
            else:
                await session.delete(placeholder)
        if placeholders:
            await session.flush()
        return own

    async def lock_id(self, vote_session_id: int) -> None:
        await self._active_session().scalar(
            select(VoteSession.id).where(VoteSession.id == vote_session_id).with_for_update()
        )

    async def close(self, vote_session_id: int) -> StoredVoteMutation | None:
        """Close an open session with the CANCELLED result; return None if missing or already closed."""
        return await self._close(vote_session_id, VoteSessionResult.CANCELLED)

    async def decide(self, vote_session_id: int, result: VoteSessionResult) -> StoredVoteMutation | None:
        """Close an open session with a staff `result` regardless of its tally; None if missing or closed."""
        return await self._close(vote_session_id, result, decided_by_staff=True)

    async def decide_build_review(self, build_id: int, result: VoteSessionResult) -> None:
        """Close a build's open review sessions with a staff `result`, before its status changes.

        Flushes at once: the status change would otherwise reach the build history trigger first,
        which closes the same sessions as cancelled.
        """
        session = self._active_session()
        ids = await session.scalars(
            select(VoteSession.id)
            .join(BuildVoteSession, BuildVoteSession.vote_session_id == VoteSession.id)
            .where(
                BuildVoteSession.build_id == build_id,
                BuildVoteSession.proposal_revision.is_(None),
                VoteSession.status == VoteStatus.OPEN,
            )
        )
        for vote_session_id in ids.all():
            await self._close(vote_session_id, result, decided_by_staff=True)
        await session.flush()

    async def _close(
        self, vote_session_id: int, result: VoteSessionResult, *, decided_by_staff: bool = False
    ) -> StoredVoteMutation | None:
        session = self._active_session()
        row = await self._lock_session_row(session, vote_session_id)
        if row is None or row.status is not VoteStatus.OPEN:
            return None
        row.status = VoteStatus.CLOSED
        row.closed_at = Instant.now().round("microsecond", mode="floor")
        row.result = result
        row.decided_by_staff = decided_by_staff
        return StoredVoteMutation(await self._to_snapshot(session, row), just_closed=True)

    @staticmethod
    async def _close_at_threshold(session: AsyncSession, row: VoteSession) -> bool:
        """Finalize a locked open session once its current tally reaches a threshold."""
        thresholds = row.thresholds
        if row.status is not VoteStatus.OPEN or thresholds is None:
            return False
        selections = await session.execute(
            select(Vote.weight, VoteSessionOption.choice)
            .join(
                VoteSessionOption,
                (VoteSessionOption.vote_session_id == Vote.vote_session_id)
                & (VoteSessionOption.identifier == Vote.option_identifier),
            )
            .where(Vote.vote_session_id == row.id)
        )
        ballots = selections.all()
        net = round_score(sum(weight if choice is VoteChoice.APPROVE else -weight for weight, choice in ballots))
        result = thresholds.decide(net, len(ballots))
        if result is None:
            return False
        row.status = VoteStatus.CLOSED
        row.closed_at = Instant.now().round("microsecond", mode="floor")
        row.result = result
        return True

    async def list_build_maintainers(self, build_id: int) -> frozenset[int]:
        session = self._active_session()
        submitter = select(Build.submitter_account_id).where(Build.id == build_id)
        credits = credit_creators(build_id)
        creators = select(credits.c.account_id).where(credits.c.role == CreditRole.CREATOR.value)
        rows = await session.scalars(submitter.union(creators))
        return frozenset(account_id for account_id in rows if account_id is not None)

    async def lock_configuration(self, guild_id: int) -> None:
        session = self._active_session()
        await ensure_server_settings(session, (guild_id,))
        await session.scalar(select(ServerSetting).where(ServerSetting.server_id == guild_id).with_for_update())

    async def _touch_configuration(self, guild_id: int) -> None:
        # Direct child SQL does not invoke the parent's ORM version mapper.
        row = await self._active_session().scalar(select(ServerSetting).where(ServerSetting.server_id == guild_id))
        assert row is not None
        row.revision += 1

    async def configurations(self, guild_id: int) -> dict[VoteKind, VoteConfiguration]:
        """Read all stored overrides while the settings editor holds the guild lock."""
        presets = {preset.kind: preset for preset in await self._emoji_presets((guild_id,), None)}
        weights: dict[VoteKind, list[RoleWeight]] = defaultdict(list)
        for weight in await self.list_role_weights(guild_id):
            weights[weight.kind].append(weight)
        return {kind: VoteConfiguration(presets.get(kind), tuple(weights[kind])) for kind in VoteKind}

    async def get_emoji_preset(self, guild_id: int, kind: VoteKind) -> EmojiPreset | None:
        return (await self.get_emoji_presets((guild_id,), kind)).get(guild_id)

    async def get_emoji_presets(self, guild_ids: Sequence[int], kind: VoteKind) -> dict[int, EmojiPreset]:
        return {preset.guild_id: preset for preset in await self._emoji_presets(guild_ids, kind)}

    async def _emoji_presets(self, guild_ids: Sequence[int], kind: VoteKind | None) -> list[EmojiPreset]:
        """Rows sharing an identifier within a menu are aliases of one option."""
        statement = select(GuildVoteEmoji).where(GuildVoteEmoji.guild_id.in_(guild_ids))
        if kind is not None:
            statement = statement.where(GuildVoteEmoji.kind == kind)
        rows = await self._active_session().scalars(
            statement.order_by(GuildVoteEmoji.guild_id, GuildVoteEmoji.kind, GuildVoteEmoji.position)
        )
        menus: dict[tuple[int, VoteKind], list[tuple[VoteOption, VoteAlias]]] = defaultdict(list)
        for row in rows:
            menus[row.guild_id, row.kind].append(
                (
                    VoteOption(row.identifier, row.choice, label=row.label),
                    VoteAlias(row.identifier, row.emoji, row.guild_id),
                )
            )
        return [EmojiPreset(guild, vote_kind, VoteMenu.of(menu)) for (guild, vote_kind), menu in menus.items()]

    async def set_emoji_preset(self, preset: EmojiPreset) -> None:
        await self.lock_configuration(preset.guild_id)
        await self._touch_configuration(preset.guild_id)
        session = self._active_session()
        await session.execute(
            delete(GuildVoteEmoji).where(GuildVoteEmoji.guild_id == preset.guild_id, GuildVoteEmoji.kind == preset.kind)
        )
        await session.execute(
            insert(GuildVoteEmoji),
            [
                {
                    "guild_id": preset.guild_id,
                    "kind": preset.kind.value,
                    "identifier": option.id,
                    "emoji": alias.emoji,
                    "choice": option.choice.value,
                    "label": option.label,
                    "position": position,
                }
                for position, (option, alias) in enumerate(preset.menu.rows())
            ],
        )

    async def list_role_weights(self, guild_id: int, kind: VoteKind | None = None) -> Sequence[RoleWeight]:
        statement = select(GuildVoteRoleWeight).where(GuildVoteRoleWeight.guild_id == guild_id)
        if kind is not None:
            statement = statement.where(GuildVoteRoleWeight.kind == kind)
        rows = await self._active_session().scalars(
            statement.order_by(GuildVoteRoleWeight.kind, GuildVoteRoleWeight.role_id)
        )
        return [RoleWeight(row.guild_id, row.kind, row.role_id, row.multiplier) for row in rows]

    async def set_role_weight(self, weight: RoleWeight) -> None:
        await self.lock_configuration(weight.guild_id)
        await self._touch_configuration(weight.guild_id)
        session = self._active_session()
        await session.execute(
            pg_insert(GuildVoteRoleWeight)
            .values(
                guild_id=weight.guild_id,
                kind=weight.kind.value,
                role_id=weight.role_id,
                multiplier=weight.multiplier,
            )
            .on_conflict_do_update(
                index_elements=[
                    GuildVoteRoleWeight.guild_id,
                    GuildVoteRoleWeight.kind,
                    GuildVoteRoleWeight.role_id,
                ],
                set_={"multiplier": weight.multiplier},
            )
        )

    async def reset_configuration(self, guild_id: int, kind: VoteKind | None = None) -> None:
        await self.lock_configuration(guild_id)
        await self._touch_configuration(guild_id)
        session = self._active_session()
        emoji = delete(GuildVoteEmoji).where(GuildVoteEmoji.guild_id == guild_id)
        weights = delete(GuildVoteRoleWeight).where(GuildVoteRoleWeight.guild_id == guild_id)
        if kind is not None:
            emoji = emoji.where(GuildVoteEmoji.kind == kind)
            weights = weights.where(GuildVoteRoleWeight.kind == kind)
        await session.execute(emoji)
        await session.execute(weights)

    @staticmethod
    async def _lock_session_row(session: AsyncSession, vote_session_id: int) -> VoteSession | None:
        """Load a session with its options and lock it until the transaction ends."""
        return await session.scalar(
            select(VoteSession)
            .options(*_LOAD_MENU)
            .where(VoteSession.id == vote_session_id)
            .with_for_update(of=VoteSession)
        )

    @classmethod
    async def _to_snapshot(cls, session: AsyncSession, row: VoteSession) -> VoteSessionSnapshot:
        (snapshot,) = await cls._snapshots(session, (row,))
        return snapshot

    @staticmethod
    async def _snapshots(session: AsyncSession, rows: Sequence[VoteSession]) -> list[VoteSessionSnapshot]:
        """Hydrate related data in bounded batches, preserving session and ballot order."""
        snapshots: list[VoteSessionSnapshot] = []
        for batch in batched(rows, 500, strict=False):
            ids_by_key = {str(row.id): row.id for row in batch}
            counting_keys = [str(row.id) for row in batch if row.status in (VoteStatus.COUNTING, VoteStatus.REVIEW)]
            locations = await session.execute(
                select(DiscordPost.resource_key, DiscordPost.message_id, DiscordPost.channel_id, Message.guild_id)
                .join(Message, Message.id == DiscordPost.message_id)
                .where(
                    DiscordPost.resource_kind == "vote_session",
                    DiscordPost.resource_key.in_(ids_by_key.keys()),
                    # A deleted card is evidence of an incomplete final count.
                    DiscordPost.suppressed_at.is_(None) | DiscordPost.resource_key.in_(counting_keys),
                )
                .order_by(DiscordPost.message_id)
            )
            messages: defaultdict[int, list[VoteMessage]] = defaultdict(list)
            for key, message_id, channel_id, guild_id in locations:
                messages[ids_by_key[key]].append(VoteMessage(message_id, channel_id, guild_id or 0))

            ballots = (
                await session.execute(
                    select(Vote, VoteSessionOption.choice)
                    .join(
                        VoteSessionOption,
                        (VoteSessionOption.vote_session_id == Vote.vote_session_id)
                        & (VoteSessionOption.identifier == Vote.option_identifier),
                    )
                    .where(Vote.vote_session_id.in_(ids_by_key.values()))
                    .order_by(Vote.id)
                )
            ).all()
            selections: defaultdict[int, list[VoteSelection]] = defaultdict(list)
            signed_votes: defaultdict[int, dict[Voter, float]] = defaultdict(dict)
            names = await account_names(
                session, {vote.account_id for vote, _ in ballots if vote.account_id is not None}
            )
            for vote, choice in ballots:
                voter = Voter(account_id=vote.account_id, discord_user_id=vote.discord_user_id)
                name = None if vote.account_id is None else names.get(vote.account_id)
                selections[vote.vote_session_id].append(
                    VoteSelection(
                        voter, vote.guild_id, vote.option_identifier, vote.emoji, vote.weight, name, tuple(vote.reasons)
                    )
                )
                signed_votes[vote.vote_session_id][voter] = -vote.weight if choice is VoteChoice.DENY else vote.weight
            targets, polls = await PostgresVoteRepository._load_targets(session, batch)
            snapshots.extend(
                VoteSessionSnapshot(
                    id=row.id,
                    author_account_id=row.author_account_id,
                    kind=row.kind,
                    status=row.status,
                    result=row.result,
                    thresholds=row.thresholds,
                    votes=signed_votes[row.id],
                    messages=tuple(messages[row.id]),
                    created_at=row.created_at,
                    closed_at=row.closed_at,
                    menu=VoteMenu(
                        tuple(
                            VoteOption(
                                option.identifier, option.choice, option.label, option.multiplier, option.position
                            )
                            for option in row.options
                        ),
                        tuple(
                            VoteAlias(alias.option_identifier, alias.emoji, alias.guild_id, alias.position)
                            for alias in row.aliases
                        ),
                    ),
                    target=targets.get(row.id),
                    selections=tuple(selections[row.id]),
                    poll=polls.get(row.id),
                    decided_by_staff=row.decided_by_staff,
                    staff_review_at=row.staff_review_at,
                )
                for row in batch
            )
        return snapshots

    @staticmethod
    async def _load_targets(
        session: AsyncSession, rows: Sequence[VoteSession]
    ) -> tuple[dict[int, VoteTarget], dict[int, GenericPoll]]:
        kinds = {row.id: row.kind for row in rows}
        targets: dict[int, VoteTarget] = {}
        polls: dict[int, GenericPoll] = {}
        if build_ids := [key for key, kind in kinds.items() if kind in (VoteKind.BUILD, VoteKind.BUILD_EDIT)]:
            for proposal in await session.scalars(
                select(BuildVoteSession).where(BuildVoteSession.vote_session_id.in_(build_ids))
            ):
                if kinds[proposal.vote_session_id] is VoteKind.BUILD:
                    targets[proposal.vote_session_id] = BuildVoteTarget(
                        proposal.build_id, proposal.reviewed_revision, proposal.submission_id
                    )
                elif proposal.proposal_revision is not None and proposal.proposal_patch is not None:
                    targets[proposal.vote_session_id] = BuildEditVoteTarget(
                        proposal.build_id,
                        proposal.proposal_revision,
                        proposal.proposal_patch,
                        tuple((field, before, after) for field, before, after in proposal.changes),
                        comment=proposal.comment,
                        public_suggestion=proposal.public_suggestion,
                        submission_id=proposal.submission_id,
                    )
        if poll_ids := [key for key, kind in kinds.items() if kind is VoteKind.GENERIC]:
            role_weights: dict[int, list[GenericVoteRoleWeight]] = defaultdict(list)
            for weight in await session.scalars(
                select(GenericVoteRoleWeight)
                .where(GenericVoteRoleWeight.vote_session_id.in_(poll_ids))
                .order_by(GenericVoteRoleWeight.role_id)
            ):
                role_weights[weight.vote_session_id].append(weight)
            for generic in await session.scalars(
                select(GenericVoteSession).where(GenericVoteSession.vote_session_id.in_(poll_ids))
            ):
                polls[generic.vote_session_id] = GenericPoll(
                    generic.question,
                    generic.visibility,
                    generic.deadline,
                    generic.guild_id,
                    generic.scope,
                    generic.voting_ended_at,
                    generic.count_revision,
                    generic.count_attempts,
                    generic.retry_at,
                    tuple(generic.unreadable_cards),
                    generic.publication_channel_id,
                    generic.publication_guild_id,
                    ()
                    if generic.guild_id is None
                    else tuple(
                        RoleWeight(generic.guild_id, VoteKind.GENERIC, weight.role_id, weight.multiplier)
                        for weight in role_weights[generic.vote_session_id]
                    ),
                    generic.multiple_choice,
                    generic.edited_at,
                    generic.description,
                    generic.winner_count,
                    ResultAnnouncement(
                        generic.announce_in_channels, generic.announcement_channel_id, generic.announce_to_author
                    ),
                )
        return targets, polls


def _reviews[S: Select[Any]](statement: S, filters: ReviewFilters) -> S:
    statement = statement.where(VoteSession.kind.in_(filters.vote_kinds))
    if filters.statuses:
        statement = statement.where(VoteSession.status.in_(filters.statuses))
    if filters.not_voted_by is not None:
        ballot = select(Vote.id).where(Vote.vote_session_id == VoteSession.id, Vote.account_id == filters.not_voted_by)
        statement = statement.where(~ballot.exists())
    return statement


def _voter_columns(voter: Voter) -> dict[str, int | None]:
    return {"account_id": voter.account_id, "discord_user_id": voter.discord_user_id}
