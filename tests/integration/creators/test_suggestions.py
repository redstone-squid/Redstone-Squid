"""What suggestions do to creators once staff settle them."""

from functools import partial
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.infrastructure.repository import PostgresAccountRepository
from squid.core.accounts.models import Account
from squid.core.builds.domain.credits import Credit, CreditDetails, CreditedName, HandleText
from squid.core.builds.models import OtherBuild
from squid.core.creators.application.ports import SuggestionReview
from squid.core.creators.application.services import CreatorService
from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.suggestions import CreatorChange, SuggestionDecision
from squid.core.creators.errors import CreatorNotFoundError, HandleRemovedError, OwnerAnswerPendingError
from squid.core.creators.models import Creator
from squid.core.pagination import FIRST_PAGE
from tests.support.creator_credits import creator_of, creator_service, publish_credits
from tests.support.database import TEST_WORKER, record_queries

CHANNEL = Handle.parse("https://www.youtube.com/@redstoner")
DISCORD = Handle.parse("123456789012345678", Platform.DISCORD)


@pytest.fixture
async def creators(migrated_session_factory: async_sessionmaker[AsyncSession]) -> CreatorService:
    async with migrated_session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        await creator_of(session, account.id)
        account_id = account.id
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="pepper")
    return creator_service(factory, account_id)


async def _new_person(creators: CreatorService, name: str, *handles: Handle, credits: tuple[UUID, ...] = ()) -> UUID:
    """Suggest someone and approve all of it, showing everyone every handle but the Discord ID."""
    change = CreatorChange(display_name=name, handles=handles, credit_ids=credits, source="Their video says so")
    review = await creators.suggest(None, change)
    shown = {
        index: "staff" if handle.platform is Platform.DISCORD else "public" for index, handle in enumerate(handles)
    }
    review = await creators.approve(review.suggestion.id, SuggestionDecision(shown, credits))  # type: ignore[arg-type]
    return _creator_id(review)


def _creator_id(review: SuggestionReview) -> UUID:
    assert review.creator is not None
    return review.creator.id


async def test_a_new_person_is_public_only_once_approved(
    creators: CreatorService, migrated_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    (credit,) = await publish_credits(migrated_session_factory, ["Redstoner"])
    change = CreatorChange("Redstoner", (CHANNEL, DISCORD), credit_ids=(credit.id,), source="Their video")
    filed = await creators.suggest(None, change)
    (review,) = (await creators.queue(selector=FIRST_PAGE, page_size=5)).items
    public_id = _creator_id(review)
    assert filed.creator is None, "a proposed person has no address until staff approve them"
    with pytest.raises(CreatorNotFoundError):
        await creators.resolve(public_id)

    await creators.approve(review.suggestion.id, SuggestionDecision({0: "public", 1: "staff"}, credit_ids=(credit.id,)))
    profile = await creators.get_public_profile(public_id)
    assert profile is not None
    assert not profile.claimed
    assert [(handle.platform, handle.value) for handle in profile.handles] == [(Platform.YOUTUBE, "@redstoner")]
    assert await creators.credit_owners(credit.build_id) == {0: public_id}
    assert await creators.with_id(Platform.DISCORD, "123456789012345678") is None

    (entry,) = (await creators.history(public_id, selector=FIRST_PAGE, page_size=5)).items
    assert [row.handle.platform for row in entry.handles] == [Platform.YOUTUBE]


async def test_rejecting_a_new_person_deletes_them(
    creators: CreatorService, migrated_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    review = await creators.suggest(None, CreatorChange(display_name="Nobody"))
    rejected = await creators.reject(review.suggestion.id)
    assert rejected.suggestion.creator_id is None or rejected.creator is None
    async with migrated_session_factory() as session:
        assert await session.scalar(select(Creator).where(Creator.provisional)) is None
    assert not (await creators.queue(selector=FIRST_PAGE, page_size=5)).items
    (own,) = (await creators.own_suggestions(selector=FIRST_PAGE, page_size=5, settled=True)).items
    assert own.subject == "Nobody"


async def test_merging_moves_everything_and_undoing_returns_it(
    creators: CreatorService, migrated_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    first, second = await publish_credits(migrated_session_factory, ["Red", "Redstoner"])
    kept = await _new_person(creators, "Red", credits=(first.id,))
    absorbed = await _new_person(creators, "Redstoner", CHANNEL, credits=(second.id,))

    merge = await creators.suggest(kept, CreatorChange(merge=absorbed, source="Same channel"))
    await creators.approve(merge.suggestion.id, SuggestionDecision())
    assert await creators.resolve(absorbed) == kept
    profile = await creators.get_public_profile(absorbed)
    assert profile is not None
    assert [alias.name for alias in profile.aliases] == ["Red", "Redstoner"]
    assert len(profile.handles) == 1
    assert await creators.credit_owners(first.build_id) == {0: kept, 1: kept}

    await creators.undo_merge(merge.suggestion.id)
    assert await creators.credit_owners(first.build_id) == {0: kept, 1: absorbed}
    profile = await creators.get_public_profile(absorbed)
    assert profile is not None
    assert len(profile.handles) == 1


async def test_the_owner_answers_a_merge_before_staff_decide(
    creators: CreatorService, migrated_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with migrated_session_factory.begin() as session:
        owner = Account()
        session.add(owner)
        await session.flush()
        own_page = (await creator_of(session, owner.id)).public_id
        owner_id = owner.id
    page = await _new_person(creators, "Redstoner", CHANNEL)
    merge = await creators.suggest(page, CreatorChange(merge=own_page, source="They said so"))
    assert _creator_id(merge) == own_page
    with pytest.raises(OwnerAnswerPendingError):
        await creators.approve(merge.suggestion.id, SuggestionDecision())

    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="pepper")
    as_owner = creator_service(factory, owner_id)
    (offer,) = await as_owner.merge_offers()
    await as_owner.answer_merge(offer.suggestion.id, same_person=True)
    await creators.approve(merge.suggestion.id, SuggestionDecision())
    assert await creators.resolve(page) == own_page


async def test_a_forgotten_handle_leaves_no_trace_and_cannot_return(creators: CreatorService) -> None:
    public_id = await _new_person(creators, "Redstoner", CHANNEL)
    profile = await creators.get_public_profile(public_id)
    assert profile is not None
    handle_id = profile.handles[0].id
    assert handle_id is not None
    await creators.forget_handle(public_id, handle_id)

    history = (await creators.history(public_id, selector=FIRST_PAGE, page_size=5)).items
    assert all(not entry.handles for entry in history)
    with pytest.raises(HandleRemovedError):
        await creators.suggest(public_id, CreatorChange(handles=(CHANNEL,), source="Their video"))


async def test_the_queue_reads_any_number_of_suggestions_at_one_cost(
    creators: CreatorService, migrated_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async def cost() -> int:
        with record_queries(migrated_session_factory) as statements:
            await creators.queue(selector=FIRST_PAGE, page_size=25)
        return len(statements)

    async def suggest(name: str) -> None:
        handle = Handle.parse(name, Platform.YOUTUBE)
        (credit,) = await publish_credits(migrated_session_factory, [name])
        change = CreatorChange(display_name=name, handles=(handle,), credit_ids=(credit.id,), source="Their video")
        await creators.suggest(None, change)

    await suggest("Builder0")
    one = await cost()
    for index in range(1, 4):
        await suggest(f"Builder{index}")
    assert await cost() == one


async def test_details_on_a_submitted_build_wait_for_staff_and_leave_with_it(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        account_id = account.id
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="pepper")
    details = CreditDetails((HandleText("youtube.com/@redstoner"),), "Their video")
    async with (
        factory() as uow,
        uow.builds.editing(actor=account_id, source="submission_finalization", operation="create"),
    ):
        build = OtherBuild(submitter_account_id=account_id, ai_generated=False)
        build.credits = credits = [Credit(who=CreditedName("Redstoner"), details=details)]
        await uow.builds.save(build)
        for _ in range(2):
            await uow.creators.file_credit_details(build.id, credits, account_id=account_id)
        await uow.commit()
    creators = creator_service(factory, account_id)
    (review,) = (await creators.queue(selector=FIRST_PAGE, page_size=5, build_id=build.id)).items
    assert [row.handle.value for row in review.handles] == ["@redstoner"]
    assert [credit.credited_as for credit in review.credits] == ["Redstoner"]
    assert review.source == "Their video"

    async with factory() as uow, uow.builds.editing(actor=account_id, source="test", operation="moderation"):
        stored = await uow.builds.get_for_update(build.id)
        assert stored is not None
        await uow.builds.reject(stored)
        await uow.commit()
    async with migrated_session_factory() as session:
        assert await session.scalar(select(Creator).where(Creator.provisional)) is None
    assert not (await creators.queue(selector=FIRST_PAGE, page_size=5)).items


async def test_linking_an_id_offers_its_page_to_the_account(
    creators: CreatorService, migrated_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    page = await _new_person(creators, "Redstoner", CHANNEL, DISCORD)
    async with migrated_session_factory.begin() as session:
        owner = Account()
        session.add(owner)
        await session.flush()
        own_page = (await creator_of(session, owner.id)).public_id
        owner_id = owner.id
        accounts = PostgresAccountRepository(lambda: session, "pepper")
        assert await accounts.link_browser_identity(owner_id, IdentityProvider.DISCORD, "123456789012345678")

    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="pepper")
    as_owner = creator_service(factory, owner_id)
    assert await as_owner.resolve(page) == page, "linking alone gives only the ID"
    (offer,) = await as_owner.merge_offers()
    await as_owner.answer_merge(offer.suggestion.id, same_person=True)
    assert await as_owner.resolve(page) == own_page
    profile = await as_owner.get_public_profile(own_page)
    assert profile is not None
    assert Platform.YOUTUBE in {handle.platform for handle in profile.handles}
