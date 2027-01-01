"""Any opening has an answer, and saving one publishes the same answer."""

from dataclasses import replace
from functools import partial

import anyio
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import UserActor, WorkerActor
from squid.core.builds.application.queries import ExpandableSummary
from squid.core.builds.domain import BuildStatus, DoorOpeningFilter
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Door
from squid.core.cache import TtlCache
from squid.core.permissions.application.services import PermissionService
from squid.core.records.application import RecordComputationService, RecordService
from squid.core.records.application.doors.any_opening import NoHolderReason, OpeningRecordQuery, OpeningRecordService
from squid.core.records.application.queries import PublicRecordQueryService
from squid.core.records.application.read_models import RecordListFilters
from squid.core.records.domain import RecordCriterion
from squid.core.records.errors import NoMatchingRecordCategoryError
from squid.core.tags.domain import RecordOperator, TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition
from tests.integration.records.test_live import document
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.public_builds import public_builds


async def test_an_unsaved_opening_is_answered_then_saved(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        woven = TagDefinition(
            stable_key="woven",
            display_name="Woven",
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.PATTERN,
            restriction_type=None,
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )
        full_trapdoor = TagDefinition(
            stable_key="full_trapdoor",
            display_name="Full Trapdoor",
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.RESTRICTION,
            restriction_type="wiring-placement",
            record_operator=RecordOperator.PRESENT,
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )
        session.add_all([account, woven, full_trapdoor])
        await session.flush()

        def expandable(volume: str, height: str = "3") -> Door:
            source = document()
            variant = source.branches[0].model_copy(
                update={"volume": volume, "opening_height": height, "build_dimensions": None}
            )
            return Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                scaling=ExpandableDoor(source.model_copy(update={"branches": (variant,)})),
            )

        doors = [
            expandable("10n"),
            expandable("20n"),
            Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=6,
                door_height=3,
                width=5,
                height=5,
                depth=1,
            ),
            expandable("10n", height="5"),
        ]
        for door in doors:
            door.tags.append(TagAssignment(woven))
        doors[-1].orientation = "Skydoor"
        doors[-1].tags.append(TagAssignment(full_trapdoor))
        session.add_all(doors)
        await session.flush()
        small, large, fixed, trapdoor = (door.id for door in doors)

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    computation = partial(RecordComputationService, uow_factory=factory, compute_limiter=anyio.CapacityLimiter(1))
    worker = computation(actor=WorkerActor(worker_name="test-worker"))
    await worker.rebuild(kinds=(BuildKind.DOOR,))
    openings = OpeningRecordService(
        public_builds(factory),
        uow_factory=factory,
        lookups=anyio.CapacityLimiter(1),
        comparisons=TtlCache(),
        sizes=TtlCache(),
    )

    query = OpeningRecordQuery((7, 3, 1), ("woven",))
    detail = await openings.get(query)
    assert detail.record_id is None
    assert detail.catalogue_name.inline == "Smallest 7x3 Woven Door"
    assert [build.id for build in detail.holders] == [small]
    scaling = detail.holders[0].scaling
    assert isinstance(scaling, ExpandableSummary)
    assert scaling.at is not None
    assert scaling.at.volume == 70
    assert [build.id for build in detail.runners_up] == [large]
    # Every width an expandable door reaches is worked out, and the fixed door keeps its own.
    sizes = {each.opening: each for each in (await openings.sizes(query)).sizes}
    assert sizes[7, 3, 1].volume == 70
    assert [(size.record_id is not None, size.holders[0].build_id) for size in (sizes[6, 3, 1], sizes[8, 3, 1])] == [
        (True, fixed),
        (False, small),
    ]
    assert {height for _, height, _ in sizes} == {3}
    assert [span.catalogue_name.inline for span in detail.multi_size_records] == ["Smallest 3 high Woven Door"]

    filters = RecordListFilters(edition="Java", door_opening=DoorOpeningFilter.parse("7x3"))
    (listed,) = (await openings.listing(filters)).items
    assert (listed.category, listed.holders) == (detail.category, detail.holders)
    # A trapdoor competes with skydoors too, but its restriction shows only as the door type.
    five_high = replace(filters, door_opening=DoorOpeningFilter.parse("7x5"))
    trapdoors = (await openings.listing(five_high)).items
    assert [
        (each.category.door_orientation, each.category.restriction_slug, each.holders[0].id) for each in trapdoors
    ] == [
        ("Skydoor", (), trapdoor),
        ("Trapdoor", (), trapdoor),
    ]
    named = await openings.get(OpeningRecordQuery((7, 5, 1), ("woven",), door_type="Trapdoor"))
    assert (named.category, named.catalogue_name) == (trapdoors[1].category, trapdoors[1].catalogue_name)
    unreachable = OpeningRecordQuery((7, 4, 1), ("woven",))
    assert (await openings.get(unreachable)).no_holder is NoHolderReason.NO_DOOR
    unmeasured = OpeningRecordQuery((7, 3, 1), ("woven",), criterion=RecordCriterion.FIRST)
    assert (await openings.get(unmeasured)).no_holder is NoHolderReason.UNKNOWN_MEASUREMENT

    actor = UserActor(account_id=1)
    records = RecordService(
        computation(actor=actor), permissions=PermissionService(uow_factory=factory), uow_factory=factory, actor=actor
    )
    with pytest.raises(NoMatchingRecordCategoryError):
        await records.save_opening(unreachable)
    record_id = await records.save_opening(query)
    saved = await openings.get(query)
    assert (saved.record_id, saved.published) == (record_id, False)
    await worker.process_queue()
    published = await openings.get(query)
    assert (published.record_id, published.published) == (record_id, True)
    assert (await openings.listing(filters)).items == ()
    record = await PublicRecordQueryService(public_builds(factory), uow_factory=factory).get(record_id)
    assert record is not None
    assert record.catalogue_name == detail.catalogue_name
    (holder,) = record.holder_builds
    assert (holder.id, holder.scaling) == (small, scaling)
