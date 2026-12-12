"""Application edit semantics, with transaction rollback and commit ambiguity."""

from dataclasses import dataclass, field, replace
from functools import partial
from types import TracebackType
from typing import override
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel, ConfigDict, JsonValue
from whenever import Instant

from squid.core.actors import ActingContext, Actor, UserActor
from squid.core.edits.application import EditExecutor
from squid.core.edits.domain import (
    EditCommand,
    EditCommitUncertainError,
    EditExpiredError,
    EditOutcome,
    EditTarget,
    EditValues,
    LatestRevision,
    OperationReuseError,
    PreparedEdit,
    Revision,
    RevisionConflictError,
)
from squid.core.edits.fields import Aggregate, FieldCommand
from squid.core.errors import AuthorizationError, ErrorCode, InvalidStateError, ValidationError
from tests.support.unit_of_work import CommittedState, FakeUnitOfWork

TARGET = EditTarget("example", "1")
ACTOR = UserActor(account_id=7)


@dataclass
class Store:
    values: EditValues = field(default_factory=lambda: EditValues.of({"name": "Original", "enabled": True}))
    revision: int = 1
    allowed: bool = True
    outcomes: dict[UUID, EditOutcome] = field(default_factory=dict)

    async def lock_operation(self, operation_id: UUID) -> None:
        pass

    async def outcome(self, operation_id: UUID) -> EditOutcome | None:
        return self.outcomes.get(operation_id)

    async def record(self, outcome: EditOutcome) -> None:
        self.outcomes[outcome.operation_id] = outcome


class Work(FakeUnitOfWork[Store]):
    @property
    def edits(self) -> Store:
        return self.state


class Values(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str
    enabled: bool


class Handler(FieldCommand[Work, Store, Values]):
    def __init__(self) -> None:
        async def load(uow: Work, command: EditCommand) -> Store:
            return uow.state

        async def flush(uow: Work, root: Store, expected: Revision) -> Revision:
            root.revision += 1
            return Revision(TARGET, root.revision)

        async def authorize(uow: Work, actor: Actor, root: Store) -> None:
            if not root.allowed or actor.linked_account_id != 7:
                raise AuthorizationError

        super().__init__(Aggregate(TARGET, load, lambda root: root.revision, flush), Values, authorize)

    @override
    async def capture(self, uow: Work, root: Store, command: EditCommand) -> Values:
        return Values.model_validate(root.values.unpack())

    @override
    async def write(self, uow: Work, root: Store, before: Values, after: Values) -> None:
        root.values = EditValues.of(after.model_dump(mode="json"))


def command(name: str = "Changed", revision: int = 1) -> EditCommand:
    return EditCommand("example", (Revision(TARGET, revision),), EditValues.of({"name": name}))


async def test_normalized_edit_replay_undo_and_redo_use_the_same_handler() -> None:
    state = CommittedState(Store())
    executor = EditExecutor(partial(Work, state, context=ActingContext.direct(ACTOR)), {"example": Handler()})
    edit = command("  Changed  ")
    result = await executor.execute(edit)
    assert result.receipt is not None
    assert result.receipt.after.unpack()["name"] == "Changed"
    assert result.receipt.revisions == (Revision(TARGET, 2),)
    replay = await executor.execute(edit)
    assert replay.replayed
    assert replay.outcome == result.outcome
    assert replay.receipt is None
    assert state.value.revision == 2
    restored = await executor.execute(result.receipt.undo(result.receipt.revisions))
    assert restored.receipt is not None
    assert state.value.values.unpack()["name"] == "Original"
    assert state.value.revision == 3
    await executor.execute(result.receipt.redo(restored.receipt.revisions))
    assert state.value.values.unpack()["name"] == "Changed"
    assert state.value.revision == 4


async def test_noops_authorization_unknown_fields_and_stale_versions() -> None:
    state = CommittedState(Store())
    executor = EditExecutor(partial(Work, state, context=ActingContext.direct(ACTOR)), {"example": Handler()})
    assert not (await executor.execute(command("Original"))).outcome.changed
    assert state.value.revision == 1
    with pytest.raises(ValidationError):
        await executor.execute(replace(command(), values=EditValues.of({"password": "secret"})))
    state.value.allowed = False
    with pytest.raises(AuthorizationError):
        await executor.execute(command())
    state.value.allowed = True
    state.value.revision = 3  # Another writer changed a value away and back.
    with pytest.raises(RevisionConflictError):
        await executor.execute(command())
    assert state.value.values.unpack()["name"] == "Original"
    assert len(state.value.outcomes) == 1


@pytest.mark.parametrize("committed", [False, True])
async def test_retrying_an_uncertain_commit_applies_the_edit_once(committed: bool) -> None:
    class FailingWork(Work):
        @override
        async def commit(self) -> None:
            if committed:
                await super().commit()
            raise ConnectionError("lost commit acknowledgement")

    state = CommittedState(Store())
    failing = EditExecutor(partial(FailingWork, state, context=ActingContext.direct(ACTOR)), {"example": Handler()})
    edit = command()
    with pytest.raises(EditCommitUncertainError):
        await failing.execute(edit)
    executor = EditExecutor(partial(Work, state, context=ActingContext.direct(ACTOR)), {"example": Handler()})
    retried = await executor.execute(edit)
    assert retried.replayed == committed
    assert state.value.revision == 2
    assert len(state.value.outcomes) == 1


async def test_operation_reuse_and_expired_attempts_cannot_write() -> None:
    state = CommittedState(Store())

    def executor(*, context: ActingContext) -> EditExecutor[Work]:
        return EditExecutor(partial(Work, state, context=context), {"example": Handler()})

    edit = command()
    await executor(context=ActingContext.direct(ACTOR)).execute(edit)
    with pytest.raises(OperationReuseError) as conflict:
        await executor(context=ActingContext.direct(ACTOR)).execute(
            replace(edit, values=EditValues.of({"name": "Other"}))
        )
    assert conflict.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    with pytest.raises(OperationReuseError):
        await executor(context=ActingContext.direct(UserActor(account_id=8))).execute(edit)
    expired = replace(command(revision=2), issued_at=Instant.now().subtract(hours=25))
    with pytest.raises(EditExpiredError):
        await executor(context=ActingContext.direct(ACTOR)).execute(expired)
    assert state.value.revision == 2


def test_value_projection_has_no_mutable_aliases() -> None:
    items: list[JsonValue] = ["before"]
    values: dict[str, JsonValue] = {"links": items}
    snapshot = EditValues.of(values)
    items.append("after")
    decoded = snapshot.unpack()
    decoded["links"] = []
    assert snapshot.unpack() == {"links": ["before"]}


async def test_acknowledged_commit_survives_transaction_cleanup_failure() -> None:
    class CloseFailure(Work):
        @override
        async def __aexit__(
            self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
        ) -> None:
            raise ConnectionError("session close failed")

    state = CommittedState(Store())
    executor = EditExecutor(partial(CloseFailure, state, context=ActingContext.direct(ACTOR)), {"example": Handler()})
    edit = command()
    result = await executor.execute(edit)
    assert result.receipt is not None
    assert result.outcome.revisions == (Revision(TARGET, 2),)
    replay = await executor.execute(edit)
    assert replay.replayed
    assert state.value.revision == 2


async def test_unconditional_edits_capture_latest_state_and_replay_without_reapplying() -> None:
    state = CommittedState(Store())
    executor = EditExecutor(partial(Work, state, context=ActingContext.direct(ACTOR)), {"example": Handler()})
    await executor.execute(command("First"))
    edit = EditCommand("example", (LatestRevision(TARGET),), EditValues.of({"enabled": False}))
    result = await executor.execute(edit)
    assert result.receipt is not None
    assert result.receipt.before.unpack()["name"] == "First"
    assert result.receipt.after.unpack() == {"name": "First", "enabled": False}
    assert result.outcome.revisions == (Revision(TARGET, 3),)
    replay = await executor.execute(edit)
    assert replay.replayed
    assert state.value.revision == 3
    noop = await executor.execute(EditCommand("example", (LatestRevision(TARGET),), EditValues.of({"enabled": False})))
    assert not noop.outcome.changed
    assert noop.outcome.revisions == (Revision(TARGET, 3),)
    await executor.execute(command("Later", revision=3))
    with pytest.raises(RevisionConflictError):
        await executor.execute(result.receipt.undo(result.receipt.revisions))


def test_unconditional_undo_is_rejected() -> None:
    with pytest.raises(ValidationError):
        EditCommand("example", (LatestRevision(TARGET),), EditValues.of({}), purpose="undo")


class ReportingHandler:
    """Prepare an edit without checking revisions, reporting a fixed current revision."""

    def __init__(self, revisions: tuple[Revision, ...]) -> None:
        self.revisions = revisions
        self.applied = False

    async def prepare(self, uow: Work, command: EditCommand) -> PreparedEdit:
        return PreparedEdit(EditValues.of({}), command.values, revisions=self.revisions)

    async def apply(self, uow: Work, command: EditCommand, prepared: PreparedEdit) -> tuple[Revision, ...]:
        self.applied = True
        return tuple(Revision(version.target, version.value + 1) for version in prepared.revisions)


async def test_executor_checks_reported_revisions_before_applying() -> None:
    state = CommittedState(Store())
    edit = EditCommand("example", (Revision(TARGET, 1),), EditValues.of({"name": "Changed"}))

    stale = ReportingHandler((Revision(TARGET, 2),))
    with pytest.raises(RevisionConflictError):
        await EditExecutor(partial(Work, state, context=ActingContext.direct(ACTOR)), {"example": stale}).execute(edit)
    assert not stale.applied

    missing = ReportingHandler(())
    with pytest.raises(InvalidStateError):
        await EditExecutor(partial(Work, state, context=ActingContext.direct(ACTOR)), {"example": missing}).execute(
            edit
        )
    assert not missing.applied
    assert not state.value.outcomes


async def test_replay_preserves_the_credential_and_impersonation_boundary() -> None:
    state = CommittedState(Store())

    def executor(*, context: ActingContext) -> EditExecutor[Work]:
        return EditExecutor(partial(Work, state, context=context), {"example": Handler()})

    edit = command()
    actor = replace(ACTOR, credential_id="api-key:42", credential_scopes=frozenset({"build.**"}))
    operator = UserActor(account_id=13)
    context = ActingContext(operator, actor, uuid4())
    await executor(context=context).execute(edit)
    retry = replace(context, invocation_id=uuid4())
    assert (await executor(context=retry).execute(edit)).replayed

    for changed in (
        replace(context, session_id=uuid4()),
        replace(context, operator=UserActor(account_id=42)),
        replace(context, effective=replace(actor, credential_scopes=frozenset())),
        replace(context, effective=replace(actor, credential_id="api-key:other")),
        ActingContext.direct(ACTOR),
    ):
        with pytest.raises(OperationReuseError):
            await executor(context=changed).execute(edit)
    assert state.value.revision == 2


async def test_a_receipt_cannot_replay_its_values_onto_another_target() -> None:
    state = CommittedState(Store())
    executor = EditExecutor(partial(Work, state, context=ActingContext.direct(ACTOR)), {"example": Handler()})
    receipt = (await executor.execute(command())).receipt
    assert receipt is not None
    other = Revision(EditTarget("example", "2"), 2)

    with pytest.raises(ValidationError, match="original edit targets"):
        receipt.undo((other,))
    with pytest.raises(ValidationError, match="original edit targets"):
        receipt.redo((*receipt.revisions, other))
