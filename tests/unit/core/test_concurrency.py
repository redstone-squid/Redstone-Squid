"""Structured fan-out helper tests."""

import anyio
import pytest

from squid.core.concurrency import (
    TaskFailure,
    TaskSuccess,
    run_all,
    run_all_awaitables,
    run_all_settled,
    settle_all,
    task_group,
)


async def test_run_all_returns_results_in_argument_order() -> None:
    completed: list[int] = []
    completion_events = [anyio.Event() for _ in range(4)]

    async def make(value: int) -> int:
        if value < 3:
            await completion_events[value + 1].wait()
        completed.append(value)
        completion_events[value].set()
        return value

    with anyio.fail_after(5):
        results = await run_all([lambda: make(1), lambda: make(2), lambda: make(3)])

    assert completed == [3, 2, 1]
    assert results == [1, 2, 3]


async def test_run_all_handles_an_empty_batch() -> None:
    assert await run_all([]) == []


async def test_run_all_cancels_siblings_on_the_first_failure() -> None:
    """Wait for sibling cancellation before propagating the failure."""
    sibling_cancelled = False
    started = anyio.Event()

    async def failing() -> None:
        await started.wait()
        msg = "boom"
        raise RuntimeError(msg)

    async def sibling() -> None:
        nonlocal sibling_cancelled
        started.set()
        try:
            await anyio.sleep(30)
        except anyio.get_cancelled_exc_class():
            sibling_cancelled = True
            raise

    # Unwrapped, not an ExceptionGroup: call sites classify by type, and an
    # ``except RuntimeError`` upstream has to keep matching.
    with anyio.fail_after(5), pytest.raises(RuntimeError):
        await run_all([lambda: failing(), lambda: sibling()])

    assert sibling_cancelled


async def test_run_all_groups_simultaneous_failures() -> None:
    async def failing(error: Exception) -> None:
        raise error

    with pytest.raises(BaseExceptionGroup) as caught:
        await run_all([lambda: failing(RuntimeError("first")), lambda: failing(ValueError("second"))])

    assert [type(error) for error in caught.value.exceptions] == [RuntimeError, ValueError]


async def test_run_all_preserves_a_lone_failures_cause() -> None:
    """Unwrapping must not rewrite the chain the operation raised its error with."""

    async def failing() -> None:
        cause = ValueError("root")
        msg = "wrapped"
        raise RuntimeError(msg) from cause

    with pytest.raises(RuntimeError) as caught:
        await run_all([failing])

    assert isinstance(caught.value.__cause__, ValueError)
    assert not isinstance(caught.value.__context__, BaseExceptionGroup)


async def test_run_all_respects_the_concurrency_limit() -> None:
    in_flight = 0
    peak = 0

    async def work() -> None:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await anyio.sleep(0)
        in_flight -= 1

    await run_all([work] * 12, limit=3)

    assert peak == 3


async def test_settle_all_runs_every_branch_despite_a_failure() -> None:
    """Best-effort fan-out: one denied channel must not skip the others."""
    completed: set[int] = set()

    def make(number: int):
        async def work() -> int:
            if number == 1:
                msg = "denied"
                raise PermissionError(msg)
            await anyio.sleep(0)
            completed.add(number)
            return number

        return work

    outcomes = await settle_all([make(n) for n in range(4)], limit=2)

    assert completed == {0, 2, 3}
    assert isinstance(outcomes[1], TaskFailure)
    assert isinstance(outcomes[1].error, PermissionError)
    assert [outcomes[0], outcomes[2], outcomes[3]] == [TaskSuccess(0), TaskSuccess(2), TaskSuccess(3)]


async def test_settle_all_still_propagates_cancellation() -> None:
    """Capturing Exception must not swallow the caller's cancellation."""
    started = anyio.Event()

    async def work() -> None:
        started.set()
        await anyio.sleep(30)

    with anyio.move_on_after(0.5) as scope:
        async with anyio.create_task_group() as tg:
            tg.start_soon(lambda: settle_all([work]))
            await started.wait()
            tg.cancel_scope.cancel()

    assert scope.cancelled_caught is False


async def test_run_all_awaitables_awaits_every_coroutine() -> None:
    """Eagerly-built coroutines must all be awaited, or Python warns about the rest."""

    async def value(number: int) -> int:
        return number

    assert await run_all_awaitables([value(1), value(2), value(3)]) == [1, 2, 3]


async def test_run_all_settled_finishes_every_operation_before_raising() -> None:
    """Allow every branch to finish its work before propagating a failure."""
    finished: list[int] = []
    started = anyio.Event()

    async def failing() -> None:
        started.set()
        msg = "boom"
        raise RuntimeError(msg)

    async def sibling(number: int) -> None:
        await started.wait()
        await anyio.sleep(0)
        finished.append(number)

    with anyio.fail_after(5), pytest.raises(RuntimeError):
        await run_all_settled([lambda: failing(), lambda: sibling(1), lambda: sibling(2)])

    assert sorted(finished) == [1, 2]


async def test_run_all_settled_returns_results_in_argument_order() -> None:
    completed: list[int] = []
    completion_events = [anyio.Event() for _ in range(3)]

    async def make(value: int) -> int:
        if value == 1:
            await completion_events[2].wait()
        completed.append(value)
        completion_events[value].set()
        return value

    with anyio.fail_after(5):
        results = await run_all_settled([lambda: make(1), lambda: make(2)])

    assert completed == [2, 1]
    assert results == [1, 2]


async def test_run_all_settled_groups_several_failures() -> None:
    async def failing(error: Exception) -> None:
        raise error

    with pytest.raises(BaseExceptionGroup) as caught:
        await run_all_settled([lambda: failing(RuntimeError("first")), lambda: failing(ValueError("second"))])

    assert [type(error) for error in caught.value.exceptions] == [RuntimeError, ValueError]


async def test_task_group_raises_a_lone_child_failure_unwrapped() -> None:
    """A supervised child's failure has to stay matchable by its own type."""

    child_started = anyio.Event()

    async def child() -> None:
        child_started.set()
        msg = "boom"
        raise RuntimeError(msg)

    async def supervise() -> None:
        async with task_group() as tasks:
            tasks.start_soon(child)
            await child_started.wait()

    with anyio.fail_after(5), pytest.raises(RuntimeError):
        await supervise()


async def test_task_group_passes_a_body_failure_through_untouched() -> None:
    """The body's own error must arrive as itself, chain intact."""
    cause = ValueError("root")
    raised = RuntimeError("wrapped")
    raised.__cause__ = cause

    async def child() -> None:
        await anyio.sleep(30)

    async def supervise() -> None:
        async with task_group() as tasks:
            tasks.start_soon(child)
            raise raised

    with pytest.raises(RuntimeError) as caught:
        await supervise()

    assert caught.value is raised
    assert caught.value.__cause__ is cause


async def test_task_group_groups_several_child_failures() -> None:
    async def child(error: Exception) -> None:
        raise error

    async def supervise() -> None:
        async with task_group() as tasks:
            tasks.start_soon(child, RuntimeError("first"))
            tasks.start_soon(child, ValueError("second"))

    with pytest.raises(BaseExceptionGroup) as caught:
        await supervise()

    assert [type(error) for error in caught.value.exceptions] == [RuntimeError, ValueError]


async def test_returned_exception_is_data_in_both_settled_helpers() -> None:
    value = ValueError("data")

    async def operation() -> ValueError:
        return value

    assert await settle_all([operation]) == [TaskSuccess(value)]
    assert await run_all_settled([operation]) == [value]


@pytest.mark.parametrize("settled", [False, True])
async def test_independently_cancelled_operation_stops_siblings(settled: bool) -> None:
    started = anyio.Event()
    stopped = anyio.Event()
    cancellation = anyio.get_cancelled_exc_class()()

    async def cancelled() -> None:
        await started.wait()
        raise cancellation

    async def sibling() -> None:
        try:
            started.set()
            await anyio.sleep_forever()
        finally:
            stopped.set()

    run_batch = settle_all if settled else run_all
    with anyio.fail_after(2), pytest.raises(anyio.get_cancelled_exc_class()) as caught:
        await run_batch([cancelled, sibling])

    assert caught.value is cancellation
    assert stopped.is_set()
