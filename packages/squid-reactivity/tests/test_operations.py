import asyncio

import anyio
import pytest

from squid_reactivity import Reactive, state, transaction
from squid_reactivity.diagnostics import EventLedger, OperationEventSnapshot, ResourceEventSnapshot, observe_events
from squid_reactivity.operations import Cancelled, Failed, Pending, PreparedRead, ProgressReporter, Succeeded, operation
from squid_reactivity.resources import resource
from squid_reactivity.transactions import Origin, TransactionContext, current_origin


class Owner:
    def __init__(self) -> None:
        self.invalidations = 0
        self.calls = 0

    def invalidate(self) -> None:
        self.invalidations += 1

    @operation(initial="starting")
    async def work(self, progress: ProgressReporter[str]) -> int:
        self.calls += 1
        progress.report("working")
        return 42


async def test_operation_reports_progress_and_succeeds_once() -> None:
    owner = Owner()
    execution = owner.work.start()

    assert execution.status == Pending("starting")
    assert await execution == 42
    assert execution.status == Succeeded(42)
    assert await execution == 42
    assert owner.calls == 1
    assert owner.invalidations == 0


async def test_consumer_retries_a_read_abandoned_by_its_prefetch_owner() -> None:
    started, joining = anyio.Event(), anyio.Event()
    calls = 0

    async def load() -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            await anyio.sleep_forever()
        return calls

    read = PreparedRead(load)
    results: list[int] = []

    async def consume() -> None:
        joining.set()
        results.append(await read())

    with anyio.fail_after(3):
        async with anyio.create_task_group() as consumers:
            with read.reserve() as fetch:
                assert fetch is not None
                async with anyio.create_task_group() as workers:
                    workers.start_soon(fetch)
                    await started.wait()
                    consumers.start_soon(consume)
                    await joining.wait()
                    workers.cancel_scope.cancel()

    assert results == [2]


async def test_operation_joins_one_in_flight_attempt() -> None:
    started = asyncio.Event()
    resume = asyncio.Event()

    class SlowOwner(Owner):
        @operation(initial=None)
        async def slow(self, progress: ProgressReporter[None]) -> str:
            self.calls += 1
            started.set()
            await resume.wait()
            return "done"

    owner = SlowOwner()
    execution = owner.slow.start()
    values: list[str] = []

    async def run() -> None:
        values.append(await execution)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(run)
        await started.wait()
        tasks.start_soon(run)
        resume.set()

    assert values == ["done", "done"]
    assert owner.calls == 1


async def test_operation_failure_is_terminal() -> None:
    class FailingOwner(Owner):
        @operation(initial="starting")
        async def failing(self, progress: ProgressReporter[str]) -> None:
            progress.report("almost")
            raise ValueError("nope")

    owner = FailingOwner()
    execution = owner.failing.start()

    with pytest.raises(ValueError, match="nope"):
        await execution
    match execution.status:
        case Failed(error=error, progress="almost"):
            assert str(error) == "nope"
        case status:
            pytest.fail(f"unexpected operation status: {status!r}")
    with pytest.raises(ValueError, match="nope"):
        await execution


async def test_operation_cancellation_is_terminal() -> None:
    class CancelledOwner(Owner):
        @operation(initial="waiting")
        async def waiting(self, progress: ProgressReporter[str]) -> None:
            await anyio.sleep_forever()

    owner = CancelledOwner()
    execution = owner.waiting.start()

    with anyio.move_on_after(0.01):
        await execution

    assert execution.status == Cancelled("waiting")
    with pytest.raises(asyncio.CancelledError):
        await execution


async def test_each_start_has_fresh_identity_and_retry_state() -> None:
    owner = Owner()
    first = owner.work.start()
    second = owner.work.start()

    assert first.context.execution_id != second.context.execution_id
    assert await first == 42
    assert await second == 42
    assert owner.calls == 2


async def test_operation_start_and_terminal_state_form_causal_ledger_nodes() -> None:
    owner = Owner()
    ledger = EventLedger()
    with observe_events(ledger):
        action = TransactionContext.create("publish")
        execution = owner.work.start(caused_by=action)
        await execution

        events = [event for event in ledger.events if isinstance(event, OperationEventSnapshot)]
        assert [event.status for event in events] == ["started", "succeeded"]
        assert {event.execution_id for event in events} == {str(execution.context.execution_id)}
        assert events[0].cause == action.causal_ref()
        assert events[0].root_transaction_id == str(action.root_transaction_id)


async def test_operation_completion_publishes_state_as_a_fresh_caused_action() -> None:
    class StatefulOwner(Reactive):
        value: int = state(0)

        @operation(initial=None)
        async def work(self, progress: ProgressReporter[None]) -> int:
            return 42

    owner = StatefulOwner()
    ledger = EventLedger()
    with observe_events(ledger):
        execution = owner.work.start()
        result = await execution
        with execution.start_transaction("publish result"):
            owner.value = result

        assert owner.value == 42
        result = ledger.results[0]
        assert result.cause == execution.context.causal_ref()
        assert result.root_transaction_id == result.transaction_id


async def test_action_operation_response_and_resource_generation_form_one_graph() -> None:
    class GraphOwner(Reactive):
        value: int = state(0)

        @operation(initial=None)
        async def fetch(self, progress: ProgressReporter[None]) -> int:
            return 42

        @resource
        async def rendered(self) -> str:
            return str(self.value)

    owner = GraphOwner()
    root = TransactionContext.create("click")
    ledger = EventLedger(limit=20)
    with observe_events(ledger):
        with transaction(transaction_context=root):
            execution = owner.fetch.start(caused_by=root)
        result = await execution
        with execution.start_transaction("publish response") as response:
            owner.value = result
            owner.rendered.invalidate()
        assert await owner.rendered == "42"

        operation_event = next(event for event in ledger.events if isinstance(event, OperationEventSnapshot))
        resource_event = next(event for event in ledger.events if isinstance(event, ResourceEventSnapshot))
        response_outcome = next(result for result in ledger.results if result.name == "publish response")
        assert operation_event.cause == root.causal_ref()
        assert response_outcome.cause == execution.context.causal_ref()
        assert resource_event.cause is not None and resource_event.cause.identity == str(response.transaction_id)
        assert {
            operation_event.root_transaction_id,
            response_outcome.root_transaction_id,
            resource_event.root_transaction_id,
        } == {str(root.transaction_id)}


async def test_operation_origin_is_explicit_even_inside_an_unrelated_transaction() -> None:
    owner = Owner()
    origin = TransactionContext.create("original request")
    with transaction("unrelated"):
        detached = owner.work.start()
        linked = owner.work.start(caused_by=origin)
    assert detached.context.cause is None
    assert detached.context.root_transaction_id is None
    assert linked.context.cause == origin.causal_ref()
    assert linked.context.root_transaction_id == origin.root_transaction_id
    assert await linked == 42


async def test_loader_origin_is_scoped_to_the_execution() -> None:
    root = TransactionContext.create("click")

    class Loader:
        @operation(initial=None)
        async def fetch(self, progress: ProgressReporter[None]) -> TransactionContext:
            with transaction("publish") as tx:
                return tx.context

    execution = Loader().fetch.start(caused_by=root.as_origin())
    with root.as_origin().activate():
        published = await execution
        assert published.cause == execution.context.causal_ref()
        assert published.root_transaction_id == root.transaction_id
        assert current_origin() == root.as_origin()
    assert current_origin() == Origin()
