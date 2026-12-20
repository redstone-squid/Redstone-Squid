from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from typing import cast
from uuid import UUID

import pytest
from whenever import Instant

from squid.core.actors import ActingContext, Actor, AnonymousActor, UserActor
from squid.core.builds.form import CheckedInFormManifestRegistry, SubmissionOrigin
from squid.core.errors import InvalidStateError, JSONValue
from squid.core.pagination import ChronologicalSort, Page, PageSelector, offset_page
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.domain import Decision, PermissionCheck, Reason
from squid.core.permissions.errors import PermissionDeniedError, require_check
from squid.core.submissions.application import (
    AppliedDraftChange,
    AppliedDraftUpgrade,
    FixedAccountDraftCapacity,
    StoredDraft,
    SubmissionDraftService,
)
from squid.core.submissions.application.drafts import DraftAccess, DraftRole, DraftViewer
from squid.core.submissions.domain import (
    DraftChange,
    DraftChangeKey,
    DraftRevisionConflictError,
    DraftSnapshot,
    DraftStatus,
    FieldOperation,
    FieldOperationKind,
)
from squid.core.submissions.domain.build_edit import DraftEditSource
from squid.core.submissions.errors import (
    DraftAccessDeniedError,
    DraftCapacityExceededError,
    DraftEditorLimitError,
    DraftSchemaUnsupportedError,
    DraftStateConflictError,
    DraftValidationError,
)
from tests.support.draft_uow import DraftScope

FORM_CAPABILITIES = frozenset({"repeatable_text", "typed_credits", "release_claims"})

DRAFT_ID = UUID("00000000-0000-4000-8000-000000000101")
INSTALLATION_ID = UUID("00000000-0000-4000-8000-000000000103")
OPERATION_ID = UUID("00000000-0000-4000-8000-000000000102")
NOW = Instant.parse_iso("2026-08-11T00:00:00Z")
"""Shared fixture and service clock, keeping seven-day expiry independent of the calendar.

Tests of expiry deliberately move the service clock beyond this instant.
"""


class FakeDraftRepository:
    """Model ownership, revisions and replay in memory.

    Capacity counts active-status rows until expire_due marks them expired; no database
    locking or concurrent transaction behavior is modeled.
    """

    def __init__(self) -> None:
        self.drafts: dict[UUID, StoredDraft] = {}
        self.actors: list[int | None] = []
        self.replays: dict[tuple[UUID, str], AppliedDraftChange] = {}

    async def list_attention(self, *, selector: PageSelector, page_size: int, now: Instant) -> Page[StoredDraft]:
        return offset_page((), offset=selector.offset, page_size=page_size)

    async def capacity_used(self, account_id: int, *, now: Instant) -> int:
        return sum(
            draft.snapshot.owner_account_id == account_id and not draft.inferred
            for draft in self.active_drafts(account_id, now)
        )

    def active_drafts(self, account_id: int, now: Instant) -> tuple[StoredDraft, ...]:
        return tuple(
            draft
            for draft in self.drafts.values()
            if account_id in draft.account_ids
            and draft.snapshot.status in {DraftStatus.EDITING, DraftStatus.PROCESSING, DraftStatus.NEEDS_ATTENTION}
            and not draft.expired_at(now)
        )

    async def list_active_for_account(
        self, account_id: int, *, now: Instant, selector: PageSelector, page_size: int
    ) -> Page[StoredDraft]:
        return (selector.sort or ChronologicalSort.NEWEST).page(
            self.active_drafts(account_id, now),
            selector=selector,
            page_size=page_size,
            identifier=lambda draft: draft.snapshot.id,
            created_at=lambda draft: draft.updated_at,
            id_type=UUID,
        )

    async def create(self, draft: StoredDraft, *, capacity: int = 10) -> StoredDraft:
        if draft.snapshot.id in self.drafts:
            return self.drafts[draft.snapshot.id]
        count = sum(
            existing.inferred == draft.inferred
            and (draft.inferred or existing.snapshot.owner_account_id == draft.snapshot.owner_account_id)
            and existing.snapshot.status in {DraftStatus.EDITING, DraftStatus.PROCESSING, DraftStatus.NEEDS_ATTENTION}
            for existing in self.drafts.values()
        )
        if count >= capacity:
            raise DraftCapacityExceededError(capacity)
        self.drafts[draft.snapshot.id] = draft
        return draft

    async def get(self, draft_id: UUID) -> StoredDraft | None:
        return self.drafts.get(draft_id)

    async def replayed_change(
        self,
        draft_id: UUID,
        account_id: int,
        change: DraftChange,
        *,
        actor_account_id: int | None = None,
    ) -> AppliedDraftChange | None:
        replay = self.replays.get((draft_id, change.idempotency_key))
        if replay is not None and replay.draft.snapshot.owner_account_id != account_id:
            raise DraftAccessDeniedError
        return replay

    async def apply_change(
        self,
        draft_id: UUID,
        account_id: int,
        change: DraftChange,
        *,
        updated_at: Instant,
        expires_at: Instant | None,
        actor_account_id: int | None = None,
    ) -> AppliedDraftChange:
        self.actors.append(actor_account_id)
        current = self.drafts[draft_id]
        if current.snapshot.owner_account_id != account_id:
            raise DraftAccessDeniedError
        updated = replace(
            current,
            snapshot=current.snapshot.apply(change),
            updated_at=updated_at,
            expires_at=expires_at,
        )
        self.drafts[draft_id] = updated
        result = AppliedDraftChange(updated)
        self.replays[(draft_id, change.idempotency_key)] = AppliedDraftChange(updated, replayed=True)
        return result

    async def upgrade_manifest(
        self,
        draft_id: UUID,
        account_id: int,
        *,
        expected_revision: int,
        target_schema_revision: int,
        answers: Mapping[str, JSONValue],
        updated_at: Instant,
        expires_at: Instant | None,
    ) -> AppliedDraftUpgrade:
        current = self.drafts[draft_id]
        assert current.snapshot.owner_account_id == account_id
        if current.snapshot.schema_revision == target_schema_revision:
            return AppliedDraftUpgrade(current, replayed=True)
        if current.snapshot.revision != expected_revision:
            raise DraftRevisionConflictError(expected=expected_revision, current=current.snapshot.revision)
        updated = replace(
            current,
            snapshot=replace(
                current.snapshot,
                schema_revision=target_schema_revision,
                revision=current.snapshot.revision + 1,
                answers=answers,
            ),
            updated_at=updated_at,
            expires_at=expires_at,
        )
        self.drafts[draft_id] = updated
        return AppliedDraftUpgrade(updated)

    async def add_editor(self, draft_id: UUID, account_id: int, *, limit: int) -> StoredDraft:
        current = self.drafts[draft_id]
        if account_id not in current.editor_account_ids and len(current.editor_account_ids) >= limit:
            raise DraftEditorLimitError(limit)
        self.drafts[draft_id] = replace(current, editor_account_ids=current.editor_account_ids | {account_id})
        return self.drafts[draft_id]

    async def remove_editor(self, draft_id: UUID, account_id: int) -> StoredDraft:
        current = self.drafts[draft_id]
        self.drafts[draft_id] = replace(current, editor_account_ids=current.editor_account_ids - {account_id})
        return self.drafts[draft_id]

    async def delete_owned(self, draft_id: UUID, account_id: int) -> bool:
        current = self.drafts.get(draft_id)
        if current is None or current.snapshot.owner_account_id != account_id:
            return False
        del self.drafts[draft_id]
        return True

    async def expire_due(self, *, now: Instant, limit: int = 100) -> int:
        due = [
            draft_id
            for draft_id, draft in self.drafts.items()
            if draft.snapshot.status in {DraftStatus.EDITING, DraftStatus.PROCESSING, DraftStatus.NEEDS_ATTENTION}
            and draft.expires_at is not None
            and draft.expires_at <= now
        ][:limit]
        for draft_id in due:
            current = self.drafts[draft_id]
            self.drafts[draft_id] = replace(
                current,
                snapshot=replace(current.snapshot, status=DraftStatus.EXPIRED),
                updated_at=now,
            )
        return len(due)


def _change(base_revision: int = 0) -> DraftChange:
    return DraftChange(
        base_revision=base_revision,
        client_instance_id="fabric:device-1",
        idempotency_key=DraftChangeKey("operation-0001"),
        operations=(FieldOperation(OPERATION_ID, "display_name", FieldOperationKind.SET, "My build"),),
    )


@pytest.mark.asyncio
async def test_create_pins_schema_and_enforces_renderer_capabilities() -> None:
    repository = FakeDraftRepository()
    service = partial(
        SubmissionDraftService,
        CheckedInFormManifestRegistry(),
        now=lambda: NOW,
        uow_factory=partial(DraftScope, repository),
    )

    with pytest.raises(DraftSchemaUnsupportedError):
        await service(actor=UserActor(account_id=7)).create(
            await service(actor=UserActor(account_id=7)).compose(
                owner_account_id=7,
                category="door",
                origin=SubmissionOrigin.FABRIC,
                client_capabilities=frozenset(),
                locale="en",
                now=NOW,
                draft_id=DRAFT_ID,
            )
        )

    draft = await service(actor=UserActor(account_id=7)).create(
        await service(actor=UserActor(account_id=7)).compose(
            owner_account_id=7,
            category="other",
            origin=SubmissionOrigin.FABRIC,
            client_capabilities=FORM_CAPABILITIES,
            locale="en",
            now=NOW,
            draft_id=DRAFT_ID,
        )
    )

    assert draft.snapshot.schema_id == "build_submission.v1"
    assert draft.snapshot.schema_revision == 25
    assert draft.expires_at == NOW.add(days=7, days_assumed_24h_ok=True)


@pytest.mark.asyncio
async def test_capacity_and_single_owner_are_enforced() -> None:
    repository = FakeDraftRepository()
    service = partial(
        SubmissionDraftService,
        CheckedInFormManifestRegistry(),
        FixedAccountDraftCapacity(1),
        now=lambda: NOW,
        uow_factory=partial(DraftScope, repository),
    )
    await service(actor=UserActor(account_id=7)).create(
        await service(actor=UserActor(account_id=7)).compose(
            owner_account_id=7,
            category="other",
            origin=SubmissionOrigin.WEB,
            client_capabilities=FORM_CAPABILITIES,
            locale="en",
            now=NOW,
            draft_id=DRAFT_ID,
        )
    )

    with pytest.raises(DraftCapacityExceededError):
        await service(actor=UserActor(account_id=7)).create(
            await service(actor=UserActor(account_id=7)).compose(
                owner_account_id=7,
                category="other",
                origin=SubmissionOrigin.WEB,
                client_capabilities=FORM_CAPABILITIES,
                locale="en",
                now=NOW,
            )
        )
    with pytest.raises(DraftAccessDeniedError):
        await service(actor=UserActor(account_id=8)).get_owned(DRAFT_ID)

    with pytest.raises(DraftAccessDeniedError):
        await service(actor=UserActor(account_id=8)).delete(DRAFT_ID)
    await service(actor=UserActor(account_id=7)).delete(DRAFT_ID)
    assert DRAFT_ID not in repository.drafts


@pytest.mark.asyncio
async def test_change_is_idempotent_even_after_revision_advances() -> None:
    repository = FakeDraftRepository()
    service = partial(
        SubmissionDraftService,
        CheckedInFormManifestRegistry(),
        now=lambda: NOW,
        uow_factory=partial(DraftScope, repository),
    )
    await service(actor=UserActor(account_id=7)).create(
        await service(actor=UserActor(account_id=7)).compose(
            owner_account_id=7,
            category="other",
            origin=SubmissionOrigin.WEB,
            client_capabilities=FORM_CAPABILITIES,
            locale="en",
            now=NOW,
            draft_id=DRAFT_ID,
        )
    )

    first = await service(actor=UserActor(account_id=7)).apply_change(DRAFT_ID, _change(), locale="en", now=NOW)
    replay = await service(actor=UserActor(account_id=7)).apply_change(DRAFT_ID, _change(), locale="en", now=NOW)

    assert first.replayed is False
    assert replay.replayed is True
    assert replay.draft.snapshot.revision == 1


@pytest.mark.asyncio
async def test_expired_draft_is_inaccessible_even_to_replayed_mutations() -> None:
    repository = FakeDraftRepository()
    service = partial(
        SubmissionDraftService,
        CheckedInFormManifestRegistry(),
        now=lambda: NOW.add(days=8, days_assumed_24h_ok=True),
        uow_factory=partial(DraftScope, repository),
    )
    expired = StoredDraft(
        snapshot=DraftSnapshot(
            id=DRAFT_ID,
            owner_account_id=7,
            schema_id="build_submission.v1",
            schema_revision=2,
            category="other",
        ),
        origin=SubmissionOrigin.WEB,
        created_at=NOW,
        updated_at=NOW,
        expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
    )
    repository.drafts[DRAFT_ID] = expired
    repository.replays[(DRAFT_ID, "operation-0001")] = AppliedDraftChange(expired, replayed=True)

    with pytest.raises(DraftStateConflictError) as access_error:
        await service(actor=UserActor(account_id=7)).get_owned(DRAFT_ID)
    with pytest.raises(DraftStateConflictError):
        await service(actor=UserActor(account_id=7)).apply_change(DRAFT_ID, _change(), locale="en")
    with pytest.raises(DraftStateConflictError):
        await service(actor=UserActor(account_id=7)).validate_for_finalization(DRAFT_ID, locale="en")
    with pytest.raises(DraftStateConflictError):
        await service(actor=UserActor(account_id=7)).delete(DRAFT_ID)

    assert access_error.value.public_context == {"status": "expired", "operation": "access"}


@pytest.mark.asyncio
async def test_manifest_upgrade_preserves_answers_and_is_idempotent_by_target_revision() -> None:
    repository = FakeDraftRepository()
    service = partial(
        SubmissionDraftService,
        CheckedInFormManifestRegistry(),
        now=lambda: NOW,
        uow_factory=partial(DraftScope, repository),
    )
    created = await service(actor=UserActor(account_id=7)).create(
        await service(actor=UserActor(account_id=7)).compose(
            owner_account_id=7,
            category="other",
            origin=SubmissionOrigin.PAPER,
            client_capabilities=FORM_CAPABILITIES,
            locale="en",
            source_installation_id=INSTALLATION_ID,
            now=NOW,
            draft_id=DRAFT_ID,
        )
    )
    repository.drafts[DRAFT_ID] = replace(
        created,
        snapshot=replace(
            created.snapshot,
            schema_revision=2,
            answers={
                "completion": "Built at spawn",
                "ai_generated": False,
                "sponsor_attribution": False,
            },
        ),
    )

    upgraded = await service(actor=UserActor(account_id=7)).upgrade_manifest(
        DRAFT_ID, expected_revision=0, target_revision=3, locale="en"
    )
    replayed = await service(actor=UserActor(account_id=7)).upgrade_manifest(
        DRAFT_ID, expected_revision=0, target_revision=3, locale="en"
    )

    assert upgraded.draft.snapshot.schema_revision == 3
    assert upgraded.draft.snapshot.revision == 1
    assert upgraded.draft.snapshot.answers == {
        "completion": "Built at spawn",
        "ai_generated": False,
        "sponsor_attribution": False,
    }
    assert not upgraded.replayed
    assert replayed.replayed
    assert replayed.draft == upgraded.draft


async def test_manifest_upgrade_failure_does_not_touch_the_draft() -> None:
    repository = FakeDraftRepository()
    service = partial(
        SubmissionDraftService,
        CheckedInFormManifestRegistry(),
        now=lambda: NOW,
        uow_factory=partial(DraftScope, repository),
    )
    created = await service(actor=UserActor(account_id=7)).create(
        await service(actor=UserActor(account_id=7)).compose(
            owner_account_id=7,
            category="other",
            origin=SubmissionOrigin.WEB,
            client_capabilities=FORM_CAPABILITIES,
            locale="en",
            now=NOW,
            draft_id=DRAFT_ID,
        )
    )
    before = replace(
        created,
        snapshot=replace(created.snapshot, schema_revision=2, answers={"unknown_answer": True}),
    )
    repository.drafts[DRAFT_ID] = before

    with pytest.raises(DraftValidationError):
        await service(actor=UserActor(account_id=7)).upgrade_manifest(
            DRAFT_ID, expected_revision=0, target_revision=3, locale="en"
        )

    assert repository.drafts[DRAFT_ID] == before


async def test_draft_access_requires_actor_even_when_account_owns_the_draft() -> None:
    service = partial(
        SubmissionDraftService,
        CheckedInFormManifestRegistry(),
        now=lambda: NOW,
        uow_factory=partial(DraftScope, FakeDraftRepository()),
    )
    draft = await service(actor=UserActor(account_id=7)).create(
        await service(actor=UserActor(account_id=7)).compose(
            owner_account_id=7,
            category="other",
            origin=SubmissionOrigin.WEB,
            client_capabilities=FORM_CAPABILITIES,
            locale="en",
            draft_id=DRAFT_ID,
        )
    )
    assert await service(actor=UserActor(account_id=7)).get_accessible(DRAFT_ID) == draft
    # A dynamically typed caller must not restore the old implicit account-to-actor conversion.
    with pytest.raises(InvalidStateError, match="requires an Actor"):
        await service(actor=cast(Actor, 7)).get_accessible(DRAFT_ID)
    with pytest.raises(DraftAccessDeniedError) as missing_account:
        await service(actor=AnonymousActor()).get_accessible(DRAFT_ID)
    assert missing_account.value.public_context == {"reason": "missing_account"}
    assert missing_account.value.public_detail() == "No linked account was found for this request."

    with pytest.raises(DraftAccessDeniedError) as unconfigured:
        await service(actor=UserActor(account_id=8, is_bot_owner=True)).get_accessible(DRAFT_ID)
    assert unconfigured.value.public_context == {"reason": "permissions_unconfigured"}
    assert unconfigured.value.public_detail() == (
        "Staff access to submission drafts is not configured for this service. Contact the service operator."
    )


class _NoStaff:
    async def require(self, subject: Actor, *nodes: object, uow: PermissionUnitOfWork | None = None) -> None:
        require_check(
            PermissionCheck(tuple(Decision(str(node), allowed=False, reason=Reason.DEFAULT) for node in nodes))
        )


async def _service_with_draft(repository: FakeDraftRepository, *, owner: int = 7) -> partial[SubmissionDraftService]:
    service = partial(
        SubmissionDraftService,
        CheckedInFormManifestRegistry(),
        now=lambda: NOW,
        permissions=_NoStaff(),
        uow_factory=partial(DraftScope, repository),
    )
    await service(actor=UserActor(account_id=owner)).create(
        await service(actor=UserActor(account_id=owner)).compose(
            owner_account_id=owner,
            category="other",
            origin=SubmissionOrigin.WEB,
            client_capabilities=FORM_CAPABILITIES,
            locale="en",
            draft_id=DRAFT_ID,
        )
    )
    return service


def _as(account_id: int) -> ActingContext:
    return ActingContext.direct(UserActor(account_id=account_id))


async def test_editors_change_answers_but_only_the_owner_submits_and_discards() -> None:
    repository = FakeDraftRepository()
    service = await _service_with_draft(repository)
    with pytest.raises(PermissionDeniedError):
        await service(actor=_as(8).effective).get_accessible(DRAFT_ID)

    shared = await service(actor=_as(7).effective).add_editor(DRAFT_ID, 8)

    assert shared.editor_account_ids == {8}
    assert shared.viewer(8) == DraftViewer(DraftRole.EDITOR, can_edit=True, can_discard=False)
    assert [draft.snapshot.id for draft in (await service(actor=_as(8).effective).list_active()).items] == [DRAFT_ID]
    changed = await service(actor=_as(8).effective).apply_change(DRAFT_ID, _change(), locale="en")
    assert changed.draft.snapshot.owner_account_id == 7
    assert repository.actors == [8]
    with pytest.raises(DraftAccessDeniedError) as denied:
        await service(actor=_as(8).effective).get_accessible(DRAFT_ID, access=DraftAccess.OWNER_OR_STAFF)
    assert denied.value.public_context == {"reason": "owner_required"}
    with pytest.raises(DraftAccessDeniedError):
        await service(actor=_as(8).effective).delete(DRAFT_ID)
    with pytest.raises(DraftAccessDeniedError):
        await service(actor=_as(8).effective).add_editor(DRAFT_ID, 9)


async def test_owner_manages_editors_and_editors_can_only_leave() -> None:
    repository = FakeDraftRepository()
    service = await _service_with_draft(repository)
    await service(actor=_as(7).effective).add_editor(DRAFT_ID, 8)
    await service(actor=_as(7).effective).add_editor(DRAFT_ID, 9)

    assert (await service(actor=_as(7).effective).add_editor(DRAFT_ID, 7)).editor_account_ids == {8, 9}
    with pytest.raises(DraftAccessDeniedError):
        await service(actor=_as(8).effective).remove_editor(DRAFT_ID, 9)
    assert (await service(actor=_as(8).effective).remove_editor(DRAFT_ID, 8)).editor_account_ids == {9}
    assert (await service(actor=_as(7).effective).remove_editor(DRAFT_ID, 9)).editor_account_ids == frozenset()
    with pytest.raises(PermissionDeniedError):
        await service(actor=_as(9).effective).get_accessible(DRAFT_ID)


def test_rebase_keeps_my_changes_unless_the_build_changed_the_same_field() -> None:
    base = DraftEditSource(1, 1, {"title": "Door", "description": "Old", "speed": 4, "notes": "x"})
    newer = DraftEditSource(1, 2, {"title": "Door", "description": "Theirs", "speed": 5, "notes": "x"})
    mine: dict[str, JSONValue] = {"title": "Better door", "description": "Mine", "speed": 4}

    assert base.rebase(mine, newer) == {"title": "Better door", "description": "Theirs", "speed": 5}
