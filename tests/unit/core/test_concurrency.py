"""Structured fan-out helper tests."""

import anyio
import pytest

from squid.core.concurrency import (
    TaskFailure,
    TaskSuccess,
    run_all,
    run_all_settled,
    settle_all,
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
