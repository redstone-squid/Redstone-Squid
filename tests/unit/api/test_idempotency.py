"""HTTP idempotency contract tests."""

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from functools import partial
from typing import cast, override
from uuid import UUID, uuid4

import pytest
from anyio import create_task_group
from litestar import Response, post
from litestar.di import NamedDependency, Provide
from litestar.testing import TestClient
from litestar.types import ASGIApp, Message, Receive, ReceiveMessage, Scope, Send
from whenever import Instant

from squid.api.idempotency import (
    CompleteIdempotentResponseMiddleware,
    IdempotencyReservationState,
    edit_operation_id,
    reserve_edit_before_request,
)
from squid.core.actors import ActingContext, UserActor
from squid.core.edits.application import EditExecutor
from squid.core.errors import ErrorCode
from squid.core.idempotency import IdempotencyService, PendingRequest, StoredResponse
from squid.core.idempotency.application import IdempotencyRepository
from squid.core.idempotency.domain import ExistingRequest, IdempotencyInProgressError, Reservation, UnsafeHttpMethod
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import CommittedState, PublishingFakeUnitOfWork
from tests.unit.api.fakes import (
    TEST_SYNERGY_SECRET,
    TEST_UUID,
    MockAccountManager,
    build_app,
)
from tests.unit.edits.test_executor import ACTOR, Handler, Store, Work, command


class MemoryIdempotencyRepository(IdempotencyRepository):
    """Reserve and replay by caller/key; expiration and purging are intentionally not modeled."""

    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ExistingRequest] = {}
        self.pending: dict[object, tuple[str, str]] = {}

    @override
    async def reserve(
        self,
        *,
        caller: str,
        key: str,
        fingerprint: bytes,
        method: UnsafeHttpMethod,
        route: str,
        expires_at: Instant,
        now: Instant,
    ) -> Reservation:
        del method, route, expires_at, now
        identity = (caller, key)
        if existing := self.records.get(identity):
            return existing
        request = PendingRequest(uuid4())
        self.records[identity] = ExistingRequest(fingerprint, None, request)
        self.pending[request.request_id] = identity
        return request

    @override
    async def complete(self, request: PendingRequest, response: StoredResponse, *, now: Instant) -> StoredResponse:
        del now
        identity = self.pending[request.request_id]
        existing = self.records[identity]
        if existing.response is not None:
            return existing.response
        self.records[identity] = ExistingRequest(existing.fingerprint, response)
        return response

    @override
    async def purge_expired(self, *, now: Instant) -> int:
        del now
        return 0


class MemoryIdempotencyUnitOfWork(PublishingFakeUnitOfWork[MemoryIdempotencyRepository]):
    @property
    def idempotency(self) -> MemoryIdempotencyRepository:
        return self.state


class CountingAccounts(MockAccountManager):
    """Counts verification codes issued, to prove a replay never mints a second one."""

    def __init__(self) -> None:
        self.calls = 0

    @override
    async def generate_verification_code(self, minecraft_uuid: UUID) -> int:
        self.calls += 1
        return 100_000 + self.calls


class CompletionRecorder:
    """Pause completion between entry and persistence to exercise cancellation at that boundary."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.responses: list[StoredResponse] = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()

    async def complete(self, _request: PendingRequest, response: StoredResponse) -> StoredResponse:
        self.started.set()
        await self.release.wait()
        if self.error is not None:
            raise self.error
        self.responses.append(response)
        return response


async def run_completion_middleware(
    app: ASGIApp,
    recorder: CompletionRecorder,
    *,
    sent: list[Message] | None = None,
) -> list[Message]:
    # Inject an existing reservation so these checks isolate response completion from authentication.
    if sent is None:
        sent = []
    scope = cast(
        Scope,
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/mutation",
            "raw_path": b"/mutation",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 1),
            "server": ("test", 80),
            "state": {
                "squid_idempotency": IdempotencyReservationState(
                    cast(IdempotencyService, recorder),
                    PendingRequest(uuid4()),
                )
            },
        },
    )

    async def receive() -> ReceiveMessage:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await CompleteIdempotentResponseMiddleware(app)(scope, receive, send)
    return sent


@pytest.fixture
def idempotent_client() -> Iterator[tuple[TestClient, CountingAccounts]]:
    accounts = CountingAccounts()
    repository = MemoryIdempotencyRepository()
    service = IdempotencyService(
        uow_factory=lambda: MemoryIdempotencyUnitOfWork(repository), actor=TEST_WORKER.effective
    )
    app, database = build_app(idempotency=service, accounts=accounts)
    with TestClient(app) as client:
        client.headers.update({"Authorization": TEST_SYNERGY_SECRET})
        yield client, accounts
    assert database.closed


def test_replays_completed_response_without_repeating_mutation(
    idempotent_client: tuple[TestClient, CountingAccounts],
) -> None:
    client, accounts = idempotent_client
    headers = {"Idempotency-Key": "verification-request"}

    first = client.post("/v1/verify", json={"uuid": str(TEST_UUID)}, headers=headers)
    replay = client.post("/v1/verify", json={"uuid": str(TEST_UUID)}, headers=headers)

    assert first.status_code == replay.status_code == 201
    assert first.content == replay.content == b"100001"
    assert first.headers["content-type"] == replay.headers["content-type"]
    assert accounts.calls == 1


def test_reusing_key_for_different_payload_returns_conflict(
    idempotent_client: tuple[TestClient, CountingAccounts],
) -> None:
    client, accounts = idempotent_client
    headers = {"Idempotency-Key": "verification-request"}

    first = client.post("/v1/verify", json={"uuid": str(TEST_UUID)}, headers=headers)
    conflict = client.post(
        "/v1/verify",
        json={"uuid": "22222222-2222-2222-2222-222222222222"},
        headers=headers,
    )

    assert first.status_code == 201
    assert conflict.status_code == 409
    assert conflict.json()["code"] == ErrorCode.IDEMPOTENCY_CONFLICT
    assert accounts.calls == 1


@pytest.mark.asyncio
async def test_pending_key_blocks_concurrent_duplicate_but_is_scoped_per_caller() -> None:
    """Check the pending-request rule with sequential calls, without simulating a database race."""
    repository = MemoryIdempotencyRepository()

    async def reserve_for(caller: str) -> PendingRequest | StoredResponse:
        context = ActingContext.direct(UserActor(account_id=int(caller.split(":")[1])))
        service = IdempotencyService(
            uow_factory=lambda: MemoryIdempotencyUnitOfWork(repository, context=context), actor=context.effective
        )
        return await service.reserve(
            caller=caller,
            key="concurrent-request",
            fingerprint=b"same-request",
            method=UnsafeHttpMethod.POST,
            route="/v1/builds",
        )

    first = await reserve_for("account:1")
    with pytest.raises(IdempotencyInProgressError):
        await reserve_for("account:1")
    other_caller = await reserve_for("account:2")

    assert isinstance(first, PendingRequest)
    assert isinstance(other_caller, PendingRequest)
    assert first.request_id != other_caller.request_id


@pytest.mark.asyncio
async def test_cancellation_after_handler_success_does_not_interrupt_completion() -> None:
    async def app(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok", "more_body": False})

    recorder = CompletionRecorder()
    recorder.release.clear()
    async with create_task_group() as tasks:
        tasks.start_soon(run_completion_middleware, app, recorder)
        # Cancel only once persistence has begun, while the completion coroutine is blocked.
        await recorder.started.wait()
        tasks.cancel_scope.cancel()
        recorder.release.set()

    assert recorder.responses == [StoredResponse(200, (), b"ok")]


def test_lost_edit_response_reuses_the_original_outcome_and_checks_if_match() -> None:
    repository = MemoryIdempotencyRepository()
    service = IdempotencyService(
        uow_factory=lambda: MemoryIdempotencyUnitOfWork(repository), actor=TEST_WORKER.effective
    )
    app, _database = build_app(idempotency=service)
    state = CommittedState(Store())
    executor = EditExecutor(partial(Work, state, context=ActingContext.direct(ACTOR)), {"example": Handler()})
    attempts = []

    @post(
        "/v1/recoverable-edit",
        before_request=reserve_edit_before_request,
        status_code=200,
        dependencies={"operation_id": Provide(edit_operation_id, sync_to_thread=False)},
    )
    async def mutate(operation_id: NamedDependency[UUID]) -> Response:
        attempts.append(operation_id)
        result = await executor.execute(replace(command(), operation_id=operation_id))
        if len(attempts) == 1:
            return Response({"error": "response rendering failed after commit"}, status_code=503)
        return Response({"revision": result.outcome.revisions[0].value})

    app.register(mutate)
    headers = {"Authorization": TEST_SYNERGY_SECRET, "Idempotency-Key": "edit-one", "If-Match": '"example-1-r1"'}
    with TestClient(app) as client:
        failed = client.post("/v1/recoverable-edit", headers=headers)
        recovered = client.post("/v1/recoverable-edit", headers=headers)
        replayed = client.post("/v1/recoverable-edit", headers=headers)
        changed = client.post("/v1/recoverable-edit", headers=headers | {"If-Match": '"example-1-r2"'})
    assert failed.status_code == 503
    assert recovered.status_code == replayed.status_code == 200
    assert recovered.json() == replayed.json() == {"revision": 2}
    assert changed.status_code == 409
    assert len(attempts) == 2
    assert attempts[0] == attempts[1]
    assert state.value.revision == 2
    assert len(state.value.outcomes) == 1
