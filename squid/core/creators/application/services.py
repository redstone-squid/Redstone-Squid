"""Public people: reading their pages, and changing those nobody has claimed.

Every change is a suggestion. Staff settle one by deciding each part of it, and a staff edit is a
suggestion settled as it is filed, so the approved ones are the page's history. Only the owner of a
claimed page edits it, through their account's profile.
"""

import logging
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import replace
from uuid import UUID

from whenever import Instant

from squid.core.actors import Actor
from squid.core.creators.application.ports import (
    ChannelFinder,
    ChannelLookupError,
    CreatorUnitOfWork,
    SuggestionList,
    SuggestionReview,
)
from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.names import CreditedNameCount, CreditedNameOwnership
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.profiles import PublicCreatorProfile
from squid.core.creators.domain.suggestions import (
    CreatorChange,
    SuggestionDecision,
    SuggestionResolved,
    SuggestionStatus,
    owner_answer_due,
)
from squid.core.creators.errors import (
    BothCreatorsClaimedError,
    ChannelNotFoundError,
    ClaimedCreatorError,
    CreatorNotFoundError,
    CreditedNameNotFoundError,
    HandleRemovedError,
    OwnerAnswerPendingError,
    SuggestionNotFoundError,
    TooManySuggestionsError,
)
from squid.core.creators.models import (
    Creator,
    CreatorHandle,
    CreatorSuggestion,
    CreditedNameEntry,
    DroppedHandle,
    SuggestedHandle,
)
from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    ACCOUNT_CLAIM_APPROVE,
    ACCOUNT_CLAIM_LIST,
    ACCOUNT_CLAIM_REJECT,
    ACCOUNT_PROFILE_MODERATE,
    ACCOUNT_SELF_MANAGE,
    ACCOUNT_SELF_READ,
)
from squid.core.unit_of_work import UnitOfWorkFactory

logger = logging.getLogger(__name__)

MAX_PENDING_SUGGESTIONS = 30
"""How many suggestions one member may have waiting, so that one person cannot fill the queue."""


class CreatorService:
    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory[CreatorUnitOfWork],
        actor: Actor,
        channels: ChannelFinder | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._channels = channels
        self._actor = actor
        self._permissions = PermissionService(uow_factory=uow_factory)

    # Reading.

    async def get_public_profile(self, public_id: UUID) -> PublicCreatorProfile | None:
        """Return what a stranger may see of one creator, following merges."""
        async with self._uow_factory() as uow:
            record = await uow.creators.profile(public_id)
            return None if record is None else PublicCreatorProfile.from_record(record)

    async def resolve(self, public_id: UUID) -> UUID:
        """The public ID of the page that `public_id` leads to, whether or not the page is hidden.

        Raises:
            CreatorNotFoundError: No creator, or only one nobody has approved yet, has this ID.
        """
        async with self._uow_factory() as uow:
            creator = await uow.creators.find(public_id)
            if creator is None or creator.provisional:
                raise CreatorNotFoundError(public_id)
            return creator.public_id

    async def with_id(self, platform: Platform, stable_id: str) -> UUID | None:
        """The public ID of the creator who publicly has a platform's permanent ID.

        None also covers IDs that only staff know belong to someone.
        """
        async with self._uow_factory() as uow:
            creator = await uow.creators.with_id(platform, stable_id)
            return None if creator is None else creator.public_id

    async def get_credited_name(self, name: int | str) -> CreditedNameEntry | None:
        """Find a name that published builds credit, by ID or by any spelling of it."""
        async with self._uow_factory() as uow:
            return await uow.creators.get_name(name)

    async def credit_ownership(self, name_id: int) -> CreditedNameOwnership:
        """Report who owns a name's published credits, including those the caller has asked for."""
        async with self._uow_factory() as uow:
            return await uow.creators.credit_ownership(name_id, viewer_account_id=self._actor.linked_account_id)

    async def credit_owners(self, build_id: int) -> dict[int, UUID]:
        """Map each credit position on a build to the public ID of the creator it belongs to.

        Credits of unknown people, and those only a staff-only handle or private identity explains, are absent.
        """
        async with self._uow_factory() as uow:
            return await uow.creators.credit_owners(build_id)

    async def credited_names(self) -> tuple[CreditedNameCount, ...]:
        """Return the names published builds credit the caller under, even when their profile is hidden."""
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, ACCOUNT_SELF_READ, uow=uow)
            creator = await uow.creators.of_account(self._actor.require_account_id())
            return await uow.creators.credited_names(creator.id)

    async def history(self, public_id: UUID, *, selector: PageSelector, page_size: int) -> Page[SuggestionReview]:
        """Page what was approved for a creator, newest first, without what only staff may know."""
        async with self._uow_factory() as uow:
            creator = await uow.creators.find(public_id)
            if creator is None or creator.hidden or creator.provisional:
                raise CreatorNotFoundError(public_id)
            page = await uow.creators.suggestions(
                SuggestionList.HISTORY, creator_id=creator.id, selector=selector, page_size=page_size
            )
            reviews = await uow.creators.review(page.items, private=False)
            # Staff-only handles and erased ones leave entries with nothing to say.
            return page.with_items(
                review
                for review in reviews
                if review.handles or review.removed or review.credits or review.merge or review.suggestion.display_name
            )

    async def own_suggestions(
        self, *, selector: PageSelector, page_size: int, settled: bool = False, suggestion_id: int | None = None
    ) -> Page[SuggestionReview]:
        """Page the caller's suggestions: waiting ones by filing date, or settled ones by decision date."""
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, ACCOUNT_SELF_READ, uow=uow)
            page = await uow.creators.suggestions(
                SuggestionList.MINE,
                account_id=self._actor.require_account_id(),
                settled=settled,
                suggestion_id=suggestion_id,
                selector=selector,
                page_size=page_size,
            )
            return page.with_items(await uow.creators.review(page.items, private=False))

    async def merge_offers(self) -> tuple[SuggestionReview, ...]:
        """Pages someone says are also the caller's, which the caller has not answered yet."""
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, ACCOUNT_SELF_READ, uow=uow)
            creator = await uow.creators.of_account(self._actor.require_account_id())
            waiting = [
                row
                for row in await uow.creators.pending_for(creator.id)
                if row.creator_id == creator.id and row.merge_creator_id is not None and row.owner_agreed_at is None
            ]
            return await uow.creators.review(waiting, private=False)

    async def queue(
        self,
        *,
        selector: PageSelector,
        page_size: int,
        build_id: int | None = None,
        suggestion_id: int | None = None,
    ) -> Page[SuggestionReview]:
        """Page suggestions awaiting staff, oldest first, with who else has each handle and who owns each credit."""
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, ACCOUNT_CLAIM_LIST, uow=uow)
            page = await uow.creators.suggestions(
                SuggestionList.QUEUE,
                build_id=build_id,
                suggestion_id=suggestion_id,
                selector=selector,
                page_size=page_size,
            )
            return page.with_items(await uow.creators.review(page.items, private=True))

    # Changing.

    async def suggest(
        self,
        target: UUID | None,
        change: CreatorChange,
        *,
        build_id: int | None = None,
        decision: SuggestionDecision | None = None,
    ) -> SuggestionReview:
        """File a change to a creator, or a new creator when there is no target.

        With `decision`, settle it at once, which only staff may do. A merge its owner has to answer stays pending.

        Raises:
            ClaimedCreatorError: Only the owner may change a claimed page's name and handles.
            HandleRemovedError: The person asked us not to keep one of the handles.
            ChannelNotFoundError: YouTube has no channel at one of the handles.
        """
        account_id = self._actor.require_account_id()
        found = await self._look_up(change.handles)
        change = replace(change, handles=tuple(found.get(handle, handle) for handle in change.handles))
        async with (
            self._uow_factory() as uow,
            uow.builds.editing(actor=account_id, operation="edit", source="creator_suggestion"),
        ):
            await self._permissions.require(self._actor, ACCOUNT_SELF_MANAGE, uow=uow)
            if decision is not None:
                await self._permissions.require(self._actor, ACCOUNT_CLAIM_APPROVE, uow=uow)
            elif await uow.creators.pending_count(account_id) >= MAX_PENDING_SUGGESTIONS:
                raise TooManySuggestionsError
            suggestion = await self._file(uow, target, change, account_id=account_id, build_id=build_id)
            if decision is not None:
                with suppress(OwnerAnswerPendingError):  # It stays filed for the owner to answer.
                    await self._approve(uow, suggestion, decision, account_id)
            (review,) = await uow.creators.review([suggestion], private=decision is not None)
            await uow.commit()
            return review

    async def claim_name(self, name: int | str) -> SuggestionReview:
        """Ask for every published credit under a name that the caller does not own yet.

        Staff check the request against the caller's linked identities and may approve only some credits.
        """
        async with self._uow_factory() as uow:
            own = (await uow.creators.of_account(self._actor.require_account_id())).public_id
            entry = await uow.creators.get_name(name)
            if entry is None:
                raise CreditedNameNotFoundError(name)
            credits = await uow.creators.published_credits(entry.id)
        return await self.suggest(own, CreatorChange(credit_ids=credits))

    @staticmethod
    async def _file(
        uow: CreatorUnitOfWork, target: UUID | None, change: CreatorChange, *, account_id: int, build_id: int | None
    ) -> CreatorSuggestion:
        change = change.validated()
        creators = uow.creators
        merge = None
        if target is None:
            if change.display_name is None:
                raise ValidationError(tr(t"creators-new-name-required = A new person needs a name."))
            creator = Creator(provisional=True, display_name=change.display_name)
            creators.add(creator)
            await creators.flush()
        else:
            creator = await creators.find(target)
            if creator is None:
                raise CreatorNotFoundError(target)
        if change.merge is not None:
            if change.display_name or change.handles or change.removed_handle_ids or change.credit_ids:
                raise ValidationError(tr(t"creators-merge-alone = Suggest a merge on its own."))
            merge = await creators.find(change.merge)
            if merge is None:
                raise CreatorNotFoundError(change.merge)
            if merge.id == creator.id:
                raise ValidationError(tr(t"creators-already-same = These already lead to the same person."))
            if merge.account_id is not None:
                # The page with an owner is the one that stays.
                creator, merge = merge, creator
            if merge.account_id is not None:
                raise BothCreatorsClaimedError
        if creator.account_id is not None and (change.display_name or change.handles or change.removed_handle_ids):
            raise ClaimedCreatorError
        if change.handles and await creators.removed(change.handles):
            raise HandleRemovedError
        known = await creators.handles(creator.id)
        public = {(row.platform, row.key) for row in known if row.is_public}
        handles = [handle for handle in change.handles if (handle.platform, handle.key) not in public]
        dropped = [row for row in known if row.id in change.removed_handle_ids and row.is_public]
        selected = (
            await creators.select_credits(creator, change.credit_ids, build_id=build_id) if change.credit_ids else {}
        )
        renamed = change.display_name if target is None or change.display_name != creator.display_name else None
        if not (renamed or handles or dropped or selected or merge):
            raise ValidationError(tr(t"creators-nothing-changes = This is already what the page says."))
        suggestion = CreatorSuggestion(
            creator_id=creator.id,
            display_name=renamed,
            handles=[SuggestedHandle(**handle.to_json(), decision=None) for handle in handles],
            removed_handles=[DroppedHandle(**row.handle.to_json(), id=row.id) for row in dropped],
            selected_credits=selected,
            merge_creator_id=None if merge is None else merge.id,
            source=change.source,
            build_id=build_id,
            suggested_by_account_id=account_id,
            owner_agreed_at=Instant.now() if merge is not None and creator.account_id == account_id else None,
        )
        creators.add(suggestion)
        await creators.flush()
        return suggestion

    async def approve(self, suggestion_id: int, decision: SuggestionDecision) -> SuggestionReview:
        """Apply the parts of a pending suggestion that `decision` names, and reject the rest.

        Raises:
            OwnerAnswerPendingError: The owner of the claimed page in a merge still has time to answer.
            CreditOwnedError: A selected credit has an owner and the decision does not reassign it.
            HandleTakenError: Another creator has one of the handles.
            ChannelNotFoundError: YouTube has no channel at one of the handles to keep.
        """
        account_id = self._actor.require_account_id()
        channels: Mapping[Handle, Handle] = {}
        if self._channels is not None and decision.handles:
            # A submission files handles as typed, and YouTube may have failed when this one was suggested.
            async with self._uow_factory() as uow:
                await self._permissions.require(self._actor, ACCOUNT_CLAIM_APPROVE, uow=uow)
                items = (await self._pending(uow, suggestion_id)).handles
            channels = await self._look_up(
                Handle.from_json(item) for index, item in enumerate(items) if index in decision.handles
            )
        async with (
            self._uow_factory() as uow,
            uow.builds.editing(actor=account_id, operation="edit", source="creator_suggestion"),
        ):
            await self._permissions.require(self._actor, ACCOUNT_CLAIM_APPROVE, uow=uow)
            suggestion = await self._pending(uow, suggestion_id)
            suggestion.handles = [
                SuggestedHandle(
                    **channels.get(handle := Handle.from_json(item), handle).to_json(), decision=item["decision"]
                )
                for item in suggestion.handles
            ]
            await self._approve(uow, suggestion, decision, account_id)
            await uow.emit(SuggestionResolved(suggestion.id))
            (review,) = await uow.creators.review([suggestion], private=True)
            await uow.commit()
            return review

    async def reject(self, suggestion_id: int) -> SuggestionReview:
        """Close a suggestion without changing anything. A proposed person nobody else suggested goes with it."""
        account_id = self._actor.require_account_id()
        async with (
            self._uow_factory() as uow,
            uow.builds.editing(actor=account_id, operation="edit", source="creator_suggestion"),
        ):
            await self._permissions.require(self._actor, ACCOUNT_CLAIM_REJECT, uow=uow)
            suggestion = await self._pending(uow, suggestion_id)
            await self._reject(uow, suggestion, account_id)
            await uow.emit(SuggestionResolved(suggestion.id))
            (review,) = await uow.creators.review([suggestion], private=True)
            await uow.commit()
            return review

    async def answer_merge(self, suggestion_id: int, *, same_person: bool) -> SuggestionReview:
        """Say whether another page is also the caller's.

        "No" closes the suggestion. "Yes" settles it when the caller linked an ID that page already had,
        and otherwise lets staff decide.
        """
        account_id = self._actor.require_account_id()
        async with (
            self._uow_factory() as uow,
            uow.builds.editing(actor=account_id, operation="edit", source="creator_suggestion"),
        ):
            await self._permissions.require(self._actor, ACCOUNT_SELF_MANAGE, uow=uow)
            suggestion = await self._pending(uow, suggestion_id)
            own = await uow.creators.of_account(account_id)
            if suggestion.creator_id != own.id or suggestion.merge_creator_id is None:
                raise SuggestionNotFoundError
            if not same_person:
                await self._reject(uow, suggestion, account_id)
            else:
                suggestion.owner_agreed_at = Instant.now()
                if suggestion.from_link:
                    await self._approve(uow, suggestion, SuggestionDecision(), account_id)
            (review,) = await uow.creators.review([suggestion], private=False)
            await uow.commit()
            return review

    async def undo_merge(self, suggestion_id: int) -> SuggestionReview:
        """Return a merged page to its own address, with the handles and credits it came with."""
        account_id = self._actor.require_account_id()
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, ACCOUNT_CLAIM_APPROVE, uow=uow)
            suggestion = await uow.creators.lock_suggestion(suggestion_id)
            if (
                suggestion is None
                or suggestion.status is not SuggestionStatus.APPROVED
                or suggestion.merge_creator_id is None
                or suggestion.undone_at is not None
            ):
                raise SuggestionNotFoundError
            await uow.creators.unmerge(suggestion.merge_creator_id)
            suggestion.undone_at = Instant.now()
            suggestion.undone_by_account_id = account_id
            (review,) = await uow.creators.review([suggestion], private=True)
            await uow.commit()
            return review

    async def set_hidden(self, public_id: UUID, *, hidden: bool) -> None:
        """Hide or show a page nobody has claimed, such as when the person asks."""
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, ACCOUNT_PROFILE_MODERATE, uow=uow)
            creator = await uow.creators.find(public_id)
            if creator is None:
                raise CreatorNotFoundError(public_id)
            if creator.account_id is not None:
                raise ClaimedCreatorError
            creator.hidden = hidden
            await uow.creators.flush()
            await uow.creators.queue_builds(creator.id)
            await uow.commit()

    async def managed_handles(self, public_id: UUID) -> tuple[CreatorHandle, ...]:
        """Every handle of a creator, staff-only ones included, for whoever may hide or forget them."""
        async with self._uow_factory() as uow:
            creator = await self._managed(uow, public_id)
            return await uow.creators.handles(creator.id)

    async def forget_handle(self, public_id: UUID, handle_id: int) -> None:
        """Remove a handle because the person asked, along with every mention of it, and refuse it from now on.

        The owner of a claimed page may do this to theirs, and staff to any unclaimed one.
        """
        async with self._uow_factory() as uow:
            creator = await self._managed(uow, public_id)
            await uow.creators.remove_handles(creator, [handle_id], forget=True)
            await uow.commit()

    async def show_handle(self, public_id: UUID, handle_id: int, *, public: bool) -> None:
        """Choose whether everyone or only staff see a handle. Who may do this is as for `forget_handle`."""
        async with self._uow_factory() as uow:
            creator = await self._managed(uow, public_id)
            handle = next((row for row in await uow.creators.handles(creator.id) if row.id == handle_id), None)
            if handle is None:
                raise CreatorNotFoundError(public_id)
            handle.is_public = public
            await uow.commit()

    async def _look_up(self, handles: Iterable[Handle]) -> dict[Handle, Handle]:
        """Find the channels whose ID or current handle is missing.

        Leaves out those that cannot be looked up now. Ask before opening a transaction, because YouTube can be slow.
        """
        found: dict[Handle, Handle] = {}
        if self._channels is None:
            return found
        for handle in handles:
            if not handle.needs_lookup:
                continue
            try:
                channel = await self._channels.find(handle)
            except ChannelLookupError:
                logger.warning("Kept a YouTube handle without looking up its channel", exc_info=True)
                continue
            if channel is None:
                raise ChannelNotFoundError(handle.value)
            found[handle] = channel.handle
        return found

    async def _managed(self, uow: CreatorUnitOfWork, public_id: UUID) -> Creator:
        """A creator whose handles the caller controls."""
        creator = await uow.creators.find(public_id)
        if creator is None:
            raise CreatorNotFoundError(public_id)
        if creator.account_id is None:
            await self._permissions.require(self._actor, ACCOUNT_CLAIM_APPROVE, uow=uow)
        elif creator.account_id == self._actor.linked_account_id:
            await self._permissions.require(self._actor, ACCOUNT_SELF_MANAGE, uow=uow)
        else:
            raise ClaimedCreatorError
        return creator

    @staticmethod
    async def _pending(uow: CreatorUnitOfWork, suggestion_id: int) -> CreatorSuggestion:
        suggestion = await uow.creators.lock_suggestion(suggestion_id)
        if suggestion is None or suggestion.status is not SuggestionStatus.PENDING or suggestion.creator_id is None:
            raise SuggestionNotFoundError
        return suggestion

    @staticmethod
    async def _approve(
        uow: CreatorUnitOfWork, suggestion: CreatorSuggestion, decision: SuggestionDecision, account_id: int
    ) -> None:
        creators = uow.creators
        assert suggestion.creator_id is not None
        # Someone may have merged the page since; the change then belongs to the page it leads to.
        ids = [await creators.canonical(suggestion.creator_id)]
        if suggestion.merge_creator_id is not None:
            ids.append(await creators.canonical(suggestion.merge_creator_id))
        locked = await creators.lock(ids)
        creator = locked[ids[0]]
        now = Instant.now()
        if creator.account_id is not None and (
            suggestion.display_name or suggestion.handles or suggestion.removed_handles
        ):
            raise ClaimedCreatorError
        if suggestion.merge_creator_id is not None:
            merge = locked[ids[1]]
            if merge.id == creator.id:
                raise ValidationError(tr(t"creators-already-same = These already lead to the same person."))
            if merge.account_id is not None:
                if creator.account_id is not None:
                    raise BothCreatorsClaimedError
                creator, merge = merge, creator
                suggestion.creator_id, suggestion.merge_creator_id = creator.id, merge.id
            due = owner_answer_due(suggestion.created_at)
            if creator.account_id is not None and suggestion.owner_agreed_at is None and now < due:
                raise OwnerAnswerPendingError(due.to_stdlib())
            await creators.merge(merge, creator)
        if suggestion.display_name is not None:
            creator.display_name = suggestion.display_name
        handles: list[SuggestedHandle] = []
        for index, item in enumerate(suggestion.handles):
            visibility = decision.handles.get(index)
            if visibility is not None:
                handle = Handle.from_json(item)
                if await creators.removed([handle]):
                    raise HandleRemovedError
                await creators.add_handle(creator, handle, is_public=visibility == "public")
            handles.append(SuggestedHandle(**Handle.from_json(item).to_json(), decision=visibility or "rejected"))
        suggestion.handles = handles
        if suggestion.removed_handles:
            await creators.remove_handles(creator, [item["id"] for item in suggestion.removed_handles], forget=False)
        if decision.credit_ids:
            await creators.give_credits(
                creator, suggestion.selected_credits, decision.credit_ids, reassign=decision.reassign
            )
            suggestion.approved_credit_ids = sorted(map(str, decision.credit_ids))
        elif suggestion.selected_credits and not (suggestion.display_name or suggestion.handles):
            raise ValidationError(tr(t"creators-select-credits = Select credits from this suggestion."))
        published, creator.provisional = creator.provisional, False
        suggestion.status = SuggestionStatus.APPROVED
        suggestion.resolved_at = now
        suggestion.resolved_by_account_id = account_id
        await creators.flush()
        if published:
            await creators.queue_builds(creator.id)

    @staticmethod
    async def _reject(uow: CreatorUnitOfWork, suggestion: CreatorSuggestion, account_id: int) -> None:
        creators = uow.creators
        suggestion.handles = [
            SuggestedHandle(**Handle.from_json(item).to_json(), decision="rejected") for item in suggestion.handles
        ]
        suggestion.status = SuggestionStatus.REJECTED
        suggestion.resolved_at = Instant.now()
        suggestion.resolved_by_account_id = account_id
        await creators.flush()
        assert suggestion.creator_id is not None
        creator = (await creators.lock([await creators.canonical(suggestion.creator_id)])).popitem()[1]
        if creator.provisional and not await creators.pending_for(creator.id):
            await creators.delete(creator)
