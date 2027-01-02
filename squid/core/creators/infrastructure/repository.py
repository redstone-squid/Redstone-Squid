"""Store creators, their handles and the suggestions that change them, in the caller's transaction."""

import hashlib
import hmac
import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Sequence

from sqlalchemy import ColumnElement, Text, and_, case, func, or_, select, text, tuple_, type_coerce, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.models import Account, AccountIdentity
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import Credit
from squid.core.builds.infrastructure.repository import PostgresBuildRepository
from squid.core.builds.models import Build, BuildCredit
from squid.core.creators.application.ports import (
    CreatorRef,
    ReviewedCredit,
    ReviewedHandle,
    SuggestionList,
    SuggestionReview,
)
from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.names import (
    CreditedNameCount,
    CreditedNameOwner,
    CreditedNameOwnership,
    UnlinkedCredit,
    fold_creator_name,
)
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.profiles import MAX_DISPLAY_NAME_LENGTH, CreatorProfileRecord, PublicHandle
from squid.core.creators.domain.suggestions import SuggestionStatus, owner_answer_due
from squid.core.creators.errors import CreatorNotFoundError, CreditOwnedError, HandleTakenError
from squid.core.creators.infrastructure.attribution import attributed_credits, creator_public_ids, credit_creators
from squid.core.creators.infrastructure.names import creator_cards, history_actors
from squid.core.creators.models import (
    Creator,
    CreatorHandle,
    CreatorSuggestion,
    CreditedNameEntry,
    RemovedHandle,
    SelectedCredit,
    SuggestedHandle,
)
from squid.core.errors import ConflictError, InvalidStateError, ValidationError
from squid.core.i18n import tr
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder


def handle_digests(pepper: str | None, handles: Iterable[Handle]) -> set[str]:
    """Digests that recognise these handles again without keeping them. Each covers one way to write a handle."""
    if pepper is None:
        msg = "Creator handles require a configured pepper."
        raise InvalidStateError(msg)
    return {
        hmac.digest(pepper.encode(), f"creator-handle:{handle.platform}:{key}".encode(), hashlib.sha256).hex()
        for handle in handles
        for key in {handle.key, Handle(handle.platform, handle.value).key}
    }


_provider = type_coerce(AccountIdentity.provider, Text)
"""Compared as text because handles are on more platforms than people can sign in with."""


class PostgresCreatorRepository:
    def __init__(self, active_session: Callable[[], AsyncSession], pepper: str | None) -> None:
        self._active_session = active_session
        self._pepper = pepper

    # Credited names and who owns the credits under them.

    async def get_name(self, name: int | str) -> CreditedNameEntry | None:
        entry = CreditedNameEntry
        found = entry.id == name if isinstance(name, int) else entry.normalized_name == fold_creator_name(name)
        return await self._active_session().scalar(
            select(entry).where(
                found,
                select(BuildCredit.id)
                .join(Build, Build.id == BuildCredit.build_id)
                .where(BuildCredit.name_id == entry.id, Build.submission_status == BuildStatus.APPROVED)
                .exists(),
            )
        )

    async def credit_ownership(self, name_id: int, *, viewer_account_id: int | None) -> CreditedNameOwnership:
        """Report who owns the approved credits under a name, and what the viewer has asked for."""
        session = self._active_session()
        owners = credit_creators()
        rows = await session.execute(
            select(
                BuildCredit.id,
                BuildCredit.build_id,
                BuildCredit.role,
                owners.c.creator_id,
                case((owners.c.published, owners.c.creator_id)),
            )
            .join(Build, Build.id == BuildCredit.build_id)
            .outerjoin(
                owners, (owners.c.build_id == BuildCredit.build_id) & (owners.c.position == BuildCredit.position)
            )
            .where(BuildCredit.name_id == name_id, Build.submission_status == BuildStatus.APPROVED)
            .order_by(BuildCredit.build_id.desc(), BuildCredit.position)
        )
        builds_by_owner: dict[int, set[int]] = {}
        unlinked: list[UnlinkedCredit] = []
        unattributed: set[int] = set()
        for credit_id, build_id, role, owner, published in rows:
            if published is not None:
                builds_by_owner.setdefault(published, set()).add(build_id)
            else:
                unattributed.add(build_id)
            if owner is None:
                unlinked.append(UnlinkedCredit(credit_id, build_id, role))
        cards = await creator_cards(session, Creator.id.in_(builds_by_owner)) if builds_by_owner else {}
        named = [
            CreditedNameOwner(card.creator.public_id, card.name, card.avatar_url, len(builds_by_owner[creator_id]))
            for creator_id, card in cards.items()
            if card.name is not None
        ]
        pending: frozenset[uuid.UUID] = frozenset()
        if viewer_account_id is not None:
            selections = await session.scalars(
                select(CreatorSuggestion.selected_credits).where(
                    CreatorSuggestion.suggested_by_account_id == viewer_account_id,
                    CreatorSuggestion.status == SuggestionStatus.PENDING,
                )
            )
            pending = frozenset(uuid.UUID(key) for selected in selections for key in selected)
        return CreditedNameOwnership(
            tuple(sorted(named, key=lambda owner: (-owner.build_count, str(owner.creator_id)))),
            tuple(unlinked),
            len(unattributed),
            pending,
        )

    async def published_credits(self, name_id: int) -> tuple[uuid.UUID, ...]:
        rows = await self._active_session().scalars(
            select(BuildCredit.id)
            .join(Build, Build.id == BuildCredit.build_id)
            .where(BuildCredit.name_id == name_id, Build.submission_status == BuildStatus.APPROVED)
        )
        return tuple(rows)

    async def credited_names(self, creator_id: int) -> tuple[CreditedNameCount, ...]:
        attributed = attributed_credits()
        rows = await self._active_session().execute(
            select(attributed.c.name, func.count(func.distinct(attributed.c.build_id)))
            .join(Build, Build.id == attributed.c.build_id)
            .where(attributed.c.creator_id == creator_id, Build.submission_status == BuildStatus.APPROVED)
            .group_by(attributed.c.name)
            .order_by(attributed.c.name)
        )
        return tuple(CreditedNameCount(name=name, build_count=count) for name, count in rows)

    async def credit_owners(self, build_id: int) -> dict[int, uuid.UUID]:
        """Map credit positions to public creator IDs, using the shared attribution rule."""
        attributed = attributed_credits()
        rows = await self._active_session().execute(
            select(attributed.c.position, attributed.c.public_id).where(attributed.c.build_id == build_id)
        )
        return {position: public_id for position, public_id in rows}

    # Creators.

    async def find(self, public_id: uuid.UUID) -> Creator | None:
        ids = creator_public_ids()
        return await self._active_session().scalar(
            select(Creator).join(ids, ids.c.creator_id == Creator.id).where(ids.c.public_id == public_id)
        )

    async def canonical(self, creator_id: int) -> int:
        """The creator this one leads to after merges, which is itself when nobody merged it."""
        found = await self._active_session().scalar(
            select(func.coalesce(Creator.canonical_id, Creator.id)).where(Creator.id == creator_id)
        )
        if found is None:
            raise CreatorNotFoundError
        return found

    async def of_account(self, account_id: int) -> Creator:
        creator = await self._active_session().scalar(select(Creator).where(Creator.account_id == account_id))
        if creator is None:
            raise CreatorNotFoundError
        return creator

    async def profile(self, public_id: uuid.UUID) -> CreatorProfileRecord | None:
        """Load a creator's page, identities, handles and credited names, following merges.

        Visibility has not been applied. Use PublicCreatorProfile.from_record before exposing the
        result publicly.
        """
        session = self._active_session()
        creator = await self.find(public_id)
        if creator is None or creator.provisional:
            return None
        identities: Sequence[AccountIdentity] = ()
        joined_at = None
        if creator.account_id is not None:
            joined_at = await session.scalar(select(Account.created_at).where(Account.id == creator.account_id))
            identities = (
                await session.scalars(
                    select(AccountIdentity)
                    .where(AccountIdentity.account_id == creator.account_id)
                    .order_by(AccountIdentity.provider, AccountIdentity.id)
                )
            ).all()
        return CreatorProfileRecord(
            public_id=public_id,
            profile=creator,
            identities=tuple(identities),
            handles=await self.handles(creator.id),
            aliases=await self.credited_names(creator.id),
            joined_at=joined_at,
            canonical_public_id=creator.public_id,
        )

    async def lock(self, creator_ids: Collection[int]) -> dict[int, Creator]:
        rows = await self._active_session().scalars(
            select(Creator)
            .where(Creator.id.in_(creator_ids), Creator.merged_into_id.is_(None))
            .order_by(Creator.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        found = {creator.id: creator for creator in rows}
        if found.keys() != set(creator_ids):
            raise CreatorNotFoundError
        return found

    def add(self, row: Creator | CreatorSuggestion) -> None:
        self._active_session().add(row)

    async def flush(self) -> None:
        await self._active_session().flush()

    async def delete(self, creator: Creator) -> None:
        session = self._active_session()
        await session.execute(
            update(BuildCredit)
            .where(BuildCredit.creator_id == creator.id)
            .values(creator_id=None, creator_source="automatic")
        )
        await session.delete(creator)
        await session.flush()

    async def queue_builds(self, creator_id: int) -> None:
        await self._active_session().execute(
            text("""SELECT public.upsert_search_projection_request('build', target.build_id::text, 'upsert')
            FROM (SELECT DISTINCT build_id FROM public.credit_creators() WHERE creator_id = :creator
                ORDER BY build_id) target"""),
            {"creator": creator_id},
        )

    async def merge(self, absorbed: Creator, survivor: Creator) -> None:
        """Lead the absorbed creator, and everyone merged into it, to the survivor. Both are locked and unmerged."""
        session = self._active_session()
        await session.execute(
            update(Creator).where(Creator.canonical_id == absorbed.id).values(canonical_id=survivor.id)
        )
        absorbed.merged_into_id = absorbed.canonical_id = survivor.id
        survivor.provisional = survivor.provisional and absorbed.provisional
        await session.flush()
        await self.queue_builds(survivor.id)

    async def unmerge(self, creator_id: int) -> None:
        """Undo one merge, returning the creator and everyone merged into it to their own page."""
        session = self._active_session()
        creator = await session.get(Creator, creator_id, with_for_update=True, populate_existing=True)
        if creator is None or creator.canonical_id is None:
            raise CreatorNotFoundError
        former = creator.canonical_id
        creator.merged_into_id = creator.canonical_id = None
        await session.flush()
        await session.execute(
            text("""
                WITH RECURSIVE below AS (
                    SELECT id FROM creators WHERE merged_into_id = :creator
                    UNION ALL
                    SELECT c.id FROM creators c JOIN below b ON c.merged_into_id = b.id
                )
                UPDATE creators SET canonical_id = :creator WHERE id IN (SELECT id FROM below)
            """),
            {"creator": creator_id},
        )
        await self.queue_builds(creator_id)
        await self.queue_builds(former)

    # Handles.

    async def handles(self, creator_id: int) -> tuple[CreatorHandle, ...]:
        rows = await self._active_session().scalars(
            select(CreatorHandle)
            .join(Creator, Creator.id == CreatorHandle.creator_id)
            .where(or_(Creator.id == creator_id, Creator.canonical_id == creator_id))
            .order_by(CreatorHandle.position, CreatorHandle.id)
        )
        return tuple(rows)

    async def removed(self, handles: Iterable[Handle]) -> bool:
        digests = handle_digests(self._pepper, handles)
        query = select(RemovedHandle.digest).where(RemovedHandle.digest.in_(digests)).limit(1)
        return await self._active_session().scalar(query) is not None

    async def add_handle(self, creator: Creator, handle: Handle, *, is_public: bool) -> None:
        session = self._active_session()
        holders = [holder for holder in (await self._holders([handle]))[handle] if holder != creator.id]
        if handle.stable_id is not None and holders:
            cards = await creator_cards(session, Creator.id.in_(holders[:1]), private=True)
            name = next((card.name for card in cards.values() if card.name), str(holders[0]))
            raise HandleTakenError(handle.value, name)
        if handle.stable_id is not None and creator.account_id is not None:
            linked = await session.scalar(
                select(AccountIdentity.id).where(
                    _provider == handle.platform, AccountIdentity.subject == handle.stable_id
                )
            )
            if linked is not None:
                return
        matches = [
            row
            for row in await self.handles(creator.id)
            if row.platform == handle.platform and row.key in {handle.key, Handle(handle.platform, handle.value).key}
        ]
        # A channel may be here twice, by its ID and by its handle.
        known = next((row for row in matches if row.key == handle.key), matches[0] if matches else None)
        for row in matches:
            if row is not known:
                await session.delete(row)
        if known is None:
            session.add(CreatorHandle.from_handle(creator.id, handle, is_public=is_public))
        else:
            known.is_public = is_public
            if handle.stable_id is not None:
                known.value, known.stable_id, known.key = handle.value, handle.stable_id, handle.key
        await session.flush()

    async def remove_handles(self, creator: Creator, handle_ids: Collection[int], *, forget: bool) -> None:
        session = self._active_session()
        gone = [row for row in await self.handles(creator.id) if row.id in handle_ids]
        for row in gone:
            await session.delete(row)
        await session.flush()
        if forget and gone:
            await self.forget(creator.id, [row.handle for row in gone])

    async def forget(self, creator_id: int, handles: Collection[Handle]) -> None:
        """Erase handles from a creator's suggestions and refuse them from now on."""
        session = self._active_session()
        digests = handle_digests(self._pepper, handles)
        await session.execute(
            insert(RemovedHandle).values([{"digest": digest} for digest in sorted(digests)]).on_conflict_do_nothing()
        )
        group = select(Creator.id).where(or_(Creator.id == creator_id, Creator.canonical_id == creator_id))
        for suggestion in await session.scalars(
            select(CreatorSuggestion).where(CreatorSuggestion.creator_id.in_(group)).with_for_update()
        ):
            suggestion.handles = [
                item
                for item in suggestion.handles
                if digests.isdisjoint(handle_digests(self._pepper, [Handle.from_json(item)]))
            ]
            suggestion.removed_handles = [
                item
                for item in suggestion.removed_handles
                if digests.isdisjoint(handle_digests(self._pepper, [Handle.from_json(item)]))
            ]
        await session.flush()

    async def with_id(self, platform: Platform, stable_id: str) -> Creator | None:
        """The visible creator who publicly has this permanent ID, linked identities first."""
        session = self._active_session()
        listed = (~Creator.hidden, ~Creator.provisional)
        linked = await session.scalar(
            select(Creator)
            .join(AccountIdentity, AccountIdentity.account_id == Creator.account_id)
            .where(
                _provider == platform,
                AccountIdentity.subject == stable_id,
                AccountIdentity.is_public,
                *listed,
            )
        )
        if linked is not None:
            return linked
        known = (
            select(CreatorHandle.creator_id)
            .where(CreatorHandle.platform == platform, CreatorHandle.stable_id == stable_id, CreatorHandle.is_public)
            .scalar_subquery()
        )
        holder = select(func.coalesce(Creator.canonical_id, Creator.id)).where(Creator.id == known).scalar_subquery()
        return await session.scalar(select(Creator).where(Creator.id == holder, *listed))

    async def _holders(self, handles: Collection[Handle]) -> dict[Handle, list[int]]:
        """Who has each handle, linked identities first. A username also matches: it is a hint, not proof."""
        found: dict[Handle, list[int]] = {handle: [] for handle in handles}
        if not handles:
            return found
        session = self._active_session()
        by_key: defaultdict[tuple[str, str], list[Handle]] = defaultdict(list)
        for handle in handles:
            for key in {handle.key, Handle(handle.platform, handle.value).key}:
                by_key[handle.platform.value, key].append(handle)
        identity = AccountIdentity
        name = func.coalesce(identity.username, identity.display_name)
        linked = (
            select(Creator.id, _provider, identity.subject, func.lower(name))
            .join(identity, identity.account_id == Creator.account_id)
            .where(
                or_(
                    tuple_(_provider, identity.subject).in_(by_key),
                    tuple_(_provider, func.lower(name)).in_(by_key),
                )
            )
            .order_by(identity.id)
        )
        others = (
            select(
                func.coalesce(Creator.canonical_id, Creator.id),
                CreatorHandle.platform,
                CreatorHandle.key,
                func.lower(CreatorHandle.value),
            )
            .join(Creator, Creator.id == CreatorHandle.creator_id)
            .where(
                or_(
                    tuple_(CreatorHandle.platform, CreatorHandle.key).in_(by_key),
                    tuple_(CreatorHandle.platform, func.lower(CreatorHandle.value)).in_(by_key),
                )
            )
            .order_by(CreatorHandle.id)
        )
        for query in (linked, others):
            for creator_id, platform, *keys in await session.execute(query):
                for handle in {match for key in keys if key for match in by_key.get((str(platform), key), ())}:
                    if creator_id not in found[handle]:
                        found[handle].append(creator_id)
        return found

    # Credits.

    async def select_credits(
        self, creator: Creator, credit_ids: Collection[uuid.UUID], *, build_id: int | None
    ) -> dict[str, SelectedCredit]:
        owners = credit_creators()
        rows = await self._active_session().execute(
            select(BuildCredit.id, BuildCredit.build_id, BuildCredit.name, owners.c.creator_id)
            .join(Build, Build.id == BuildCredit.build_id)
            .outerjoin(
                owners, (owners.c.build_id == BuildCredit.build_id) & (owners.c.position == BuildCredit.position)
            )
            .where(
                BuildCredit.id.in_(credit_ids),
                or_(Build.submission_status == BuildStatus.APPROVED, Build.id == build_id),
                or_(owners.c.creator_id.is_(None), owners.c.creator_id != creator.id),
                BuildCredit.name_id.is_not(None),
            )
            .order_by(BuildCredit.build_id, BuildCredit.position)
        )
        return {
            str(row.id): SelectedCredit(build_id=row.build_id, name=row.name, creator_id=row.creator_id) for row in rows
        }

    async def file_credit_details(self, build_id: int, credits: Sequence[Credit], *, account_id: int) -> None:
        detailed = [(position, credit, credit.details) for position, credit in enumerate(credits) if credit.details]
        if not detailed:
            return
        session = self._active_session()
        owners = credit_creators()
        stored = {
            row.position: row
            for row in await session.execute(
                select(
                    BuildCredit.position,
                    BuildCredit.id,
                    func.coalesce(BuildCredit.proposed_creator_id, owners.c.creator_id).label("creator_id"),
                )
                .outerjoin(
                    owners, (owners.c.build_id == BuildCredit.build_id) & (owners.c.position == BuildCredit.position)
                )
                .where(BuildCredit.build_id == build_id)
            )
        }
        filed = [
            [item["value"] for item in row.handles]
            for row in await session.scalars(
                select(CreatorSuggestion).where(
                    CreatorSuggestion.build_id == build_id, CreatorSuggestion.suggested_by_account_id == account_id
                )
            )
        ]
        for position, credit, details in detailed:
            handles = {Handle.parse(row.text, row.platform): None for row in details.handles}
            kept = [handle for handle in handles if not await self.removed([handle])]
            owner = stored[position].creator_id
            creator = None if owner is None else await session.get_one(Creator, await self.canonical(owner))
            for handle in kept:
                if creator is None and handle.stable_id is not None:
                    creator = await self.with_id(handle.platform, handle.stable_id)
            if creator is not None:
                known = {(row.platform, row.key) for row in await self.handles(creator.id) if row.is_public}
                kept = (
                    []
                    if creator.account_id is not None
                    else [handle for handle in kept if (handle.platform, handle.key) not in known]
                )
            # Redoing an edit files nothing twice.
            if (not kept and (creator is None or owner is not None)) or [handle.value for handle in kept] in filed:
                continue
            if creator is None:
                creator = Creator(provisional=True, display_name=credit.name[:MAX_DISPLAY_NAME_LENGTH])
                self.add(creator)
                await self.flush()
            selected = (
                await self.select_credits(creator, [stored[position].id], build_id=build_id) if owner is None else {}
            )
            self.add(
                CreatorSuggestion(
                    creator_id=creator.id,
                    display_name=creator.display_name if creator.provisional else None,
                    handles=[SuggestedHandle(**handle.to_json(), decision=None) for handle in kept],
                    selected_credits=selected,
                    source=details.source,
                    build_id=build_id,
                    suggested_by_account_id=account_id,
                )
            )
        await self.flush()

    async def give_credits(
        self,
        creator: Creator,
        selected: dict[str, SelectedCredit],
        credit_ids: Collection[uuid.UUID],
        *,
        reassign: bool,
    ) -> None:
        """Give the creator some of the selected credits.

        Taking a credit from someone else needs `reassign`. If anyone else changed a credit's owner
        since it was selected, the whole decision fails.
        """
        session = self._active_session()
        if not all(str(key) in selected for key in credit_ids):
            raise ValidationError(tr(t"creators-select-credits = Select credits from this suggestion."))
        rows = (
            await session.scalars(
                select(BuildCredit)
                .where(BuildCredit.id.in_(credit_ids))
                .order_by(BuildCredit.build_id, BuildCredit.id)
                .with_for_update()
            )
        ).all()
        owners = await self._current_owners(credit_ids)
        before = {item["creator_id"] for item in selected.values() if item["creator_id"] is not None}
        canonical = {
            key: value
            for key, value in await session.execute(
                select(Creator.id, func.coalesce(Creator.canonical_id, Creator.id)).where(Creator.id.in_(before))
            )
        }
        for row in rows:
            owner = owners[row.id]
            filed = selected[str(row.id)]["creator_id"]
            if owner != creator.id and owner != (None if filed is None else canonical.get(filed)):
                raise ConflictError(
                    tr(t"creators-credits-changed = The selected credits changed since this was suggested.")
                )
            if owner is not None and owner != creator.id and not reassign:
                cards = await creator_cards(session, Creator.id == owner, private=True)
                raise CreditOwnedError(row.name, cards[owner].name if owner in cards else None)
        if len(rows) != len(set(credit_ids)):
            raise ConflictError(
                tr(t"creators-credits-changed = The selected credits changed since this was suggested.")
            )
        for row in rows:
            row.creator_id, row.creator_source = creator.id, "reviewed"
        await session.flush()

    async def _current_owners(self, credit_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int | None]:
        owners = credit_creators()
        rows = await self._active_session().execute(
            select(BuildCredit.id, owners.c.creator_id)
            .select_from(BuildCredit)
            .outerjoin(
                owners, (owners.c.build_id == BuildCredit.build_id) & (owners.c.position == BuildCredit.position)
            )
            .where(BuildCredit.id.in_(credit_ids))
        )
        return {credit_id: owner for credit_id, owner in rows}

    # Suggestions.

    async def lock_suggestion(self, suggestion_id: int) -> CreatorSuggestion | None:
        return await self._active_session().get(
            CreatorSuggestion, suggestion_id, with_for_update=True, populate_existing=True
        )

    async def pending_count(self, account_id: int) -> int:
        query = select(func.count()).where(
            CreatorSuggestion.suggested_by_account_id == account_id,
            CreatorSuggestion.status == SuggestionStatus.PENDING,
        )
        return await self._active_session().scalar(query) or 0

    async def pending_for(self, creator_id: int) -> Sequence[CreatorSuggestion]:
        """Pending suggestions about a creator or anyone merged into it."""
        rows = await self._active_session().scalars(
            select(CreatorSuggestion)
            .where(
                CreatorSuggestion.status == SuggestionStatus.PENDING,
                or_(self._about(creator_id), CreatorSuggestion.merge_creator_id == creator_id),
            )
            .order_by(CreatorSuggestion.id)
        )
        return rows.all()

    @staticmethod
    def _about(creator_id: int) -> ColumnElement[bool]:
        return CreatorSuggestion.creator_id.in_(
            select(Creator.id).where(or_(Creator.id == creator_id, Creator.canonical_id == creator_id))
        )

    async def suggestions(
        self,
        kind: SuggestionList,
        *,
        selector: PageSelector,
        page_size: int,
        account_id: int | None = None,
        creator_id: int | None = None,
        build_id: int | None = None,
        suggestion_id: int | None = None,
        settled: bool = False,
    ) -> Page[CreatorSuggestion]:
        row = CreatorSuggestion
        pending = row.status == SuggestionStatus.PENDING
        match kind:
            case SuggestionList.QUEUE:
                conditions = [pending, ~row.from_link]
            case SuggestionList.MINE:
                conditions = [row.suggested_by_account_id == account_id, ~pending if settled else pending]
            case SuggestionList.HISTORY:
                assert creator_id is not None
                conditions = [row.status == SuggestionStatus.APPROVED, self._about(creator_id)]
        if build_id is not None:
            conditions.append(row.build_id == build_id)
        if suggestion_id is not None:
            conditions.append(row.id == suggestion_id)
        dated = row.resolved_at if settled or kind is SuggestionList.HISTORY else row.created_at
        order = KeysetOrder(f"suggestions_{kind}_{settled}", dated, row.id, descending=kind is not SuggestionList.QUEUE)
        return await order.page(
            self._active_session(),
            select(row).where(and_(*conditions)),
            selector,
            page_size=page_size,
            count=select(func.count()).select_from(row).where(and_(*conditions)),
        )

    async def review(self, suggestions: Sequence[CreatorSuggestion], *, private: bool) -> tuple[SuggestionReview, ...]:
        """Describe suggestions in order. Without `private`, leave out what only staff may know."""
        session = self._active_session()
        selected = {uuid.UUID(key): item for row in suggestions for key, item in row.selected_credits.items()}
        owners = await self._current_owners(selected) if private and selected else {}
        asked = {row.id: [Handle.from_json(item) for item in row.handles] for row in suggestions if row.handles}
        holders = await self._holders({handle for handles in asked.values() for handle in handles}) if private else {}
        named = {
            *(row.creator_id for row in suggestions),
            *(row.merge_creator_id for row in suggestions),
            *owners.values(),
            *(creator_id for found in holders.values() for creator_id in found),
        } - {None}
        refs = await self._refs([creator_id for creator_id in named if creator_id is not None], private=private)
        builds = {
            build.id: build
            for build in await PostgresBuildRepository(self._active_session).get_many(
                sorted({item["build_id"] for item in selected.values()})
            )
        }
        people = {
            account_id
            for row in suggestions
            for account_id in (row.suggested_by_account_id, row.resolved_by_account_id)
            if account_id is not None
        }
        actors = await history_actors(session, people, private=private)
        suggesters = {row.suggested_by_account_id for row in suggestions} - {None}
        evidence: defaultdict[int, list[PublicHandle]] = defaultdict(list)
        if private and suggesters:
            for identity in await session.scalars(
                select(AccountIdentity).where(AccountIdentity.account_id.in_(suggesters)).order_by(AccountIdentity.id)
            ):
                evidence[identity.account_id].append(
                    PublicHandle(Platform(identity.provider), identity.private_name or identity.subject, verified=True)
                )
        claimed = {
            creator_id: account_id
            for creator_id, account_id in await session.execute(
                select(Creator.id, Creator.account_id).where(Creator.id.in_(named), Creator.account_id.is_not(None))
            )
        }

        def credit(key: str, item: SelectedCredit) -> ReviewedCredit:
            build = builds.get(item["build_id"])
            name = None if build is None else build.catalogue_name
            owner = owners.get(uuid.UUID(key))
            return ReviewedCredit(
                uuid.UUID(key),
                item["build_id"],
                item["name"],
                name,
                None if build is None or name is None else name.distinct(build.display_name),
                None if owner is None else refs.get(owner),
            )

        def review(row: CreatorSuggestion) -> SuggestionReview:
            mine = row.creator_id in claimed and claimed[row.creator_id] == row.suggested_by_account_id
            awaiting = row.merge_creator_id is not None and row.creator_id in claimed and row.owner_agreed_at is None
            quotes_private = any(item["decision"] == "staff" for item in row.handles)
            return SuggestionReview(
                row,
                "" if quotes_private and not private else row.source,
                refs.get(row.creator_id or 0),
                refs.get(row.merge_creator_id or 0),
                actors.get(row.suggested_by_account_id or 0),
                actors.get(row.resolved_by_account_id or 0),
                tuple(evidence[row.suggested_by_account_id]) if mine and row.suggested_by_account_id else (),
                tuple(
                    ReviewedHandle(
                        PublicHandle(handle.platform, handle.value, handle.url),
                        item["decision"],
                        tuple(
                            refs[creator_id]
                            for creator_id in holders.get(handle, ())
                            if creator_id != row.creator_id and creator_id in refs
                        ),
                    )
                    for handle, item in zip(asked.get(row.id, ()), row.handles, strict=True)
                    if private or item["decision"] != "staff" or row.status is SuggestionStatus.PENDING
                ),
                tuple(
                    PublicHandle(handle.platform, handle.value, handle.url)
                    for handle in map(Handle.from_json, row.removed_handles)
                ),
                tuple(credit(key, item) for key, item in row.selected_credits.items()),
                owner_answer_due(row.created_at) if awaiting else None,
            )

        return tuple(map(review, suggestions))

    async def _refs(self, creator_ids: Collection[int], *, private: bool) -> dict[int, CreatorRef]:
        """Name creators by ID, following merges, so that a merged one shows its own name."""
        if not creator_ids:
            return {}
        session = self._active_session()
        cards = await creator_cards(session, Creator.id.in_(creator_ids), private=private)
        merged = [
            creator
            for creator in await session.scalars(
                select(Creator).where(Creator.id.in_(creator_ids), Creator.canonical_id.is_not(None))
            )
            if private or not creator.hidden
        ]
        credits = credit_creators() if private else attributed_credits()
        counts = {
            creator_id: count
            for creator_id, count in await session.execute(
                select(credits.c.creator_id, func.count(func.distinct(credits.c.build_id)))
                .join(Build, Build.id == credits.c.build_id)
                .where(credits.c.creator_id.in_(creator_ids), Build.submission_status == BuildStatus.APPROVED)
                .group_by(credits.c.creator_id)
            )
        }
        return {
            **{
                creator.id: CreatorRef(
                    creator.public_id, creator.display_name, None, claimed=False, provisional=False, build_count=0
                )
                for creator in merged
            },
            **{
                creator_id: CreatorRef(
                    card.creator.public_id,
                    card.name,
                    card.avatar_url,
                    card.creator.account_id is not None,
                    card.creator.provisional,
                    counts.get(creator_id, 0),
                )
                for creator_id, card in cards.items()
            },
        }


async def offer_linked_page(session: AsyncSession, account_id: int, platform: Platform, stable_id: str) -> None:
    """Give a newly linked ID to its account, and offer the account the rest of the page that had it.

    Staff already agreed the ID belongs to that page, so the owner's answer settles the offer.
    """
    handle = await session.scalar(
        select(CreatorHandle)
        .where(CreatorHandle.platform == platform, CreatorHandle.stable_id == stable_id)
        .with_for_update()
    )
    if handle is None:
        return
    page = await session.get_one(Creator, handle.creator_id)
    if page.canonical_id is not None:
        page = await session.get_one(Creator, page.canonical_id)
    await session.delete(handle)
    await session.flush()
    own = (await session.scalars(select(Creator).where(Creator.account_id == account_id))).one()
    if page.account_id is None and not page.provisional:
        session.add(
            CreatorSuggestion(
                creator_id=own.id,
                merge_creator_id=page.id,
                suggested_by_account_id=account_id,
                source=handle.value,
                from_link=True,
            )
        )
        await session.flush()
