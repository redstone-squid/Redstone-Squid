"""The record watchdog tracks real work and returns timeouts to the queue."""

import anyio
import pytest
from pytest_mock import MockerFixture

from squid.core.records.application.computation import progress
from squid.core.records.application.computation.progress import monitor_record_rebuild, record_rebuild_checkpoint
from squid.core.records.domain import BuildKind


async def test_watchdog_cancels_stalled_async_work(mocker: MockerFixture) -> None:
    clock = mocker.patch.object(progress, "monotonic", return_value=0)
    gauge = mocker.patch.object(progress, "record_gauge")

    async def stalled_rebuild() -> None:
        async with monitor_record_rebuild(BuildKind.DOOR):
            clock.return_value = 901
            await anyio.sleep_forever()

    with anyio.fail_after(2), pytest.raises(TimeoutError, match="stopped making progress while capturing inputs"):
        await stalled_rebuild()

    attributes = {"squid.build.kind": "door"}
    gauge.assert_any_call("squid.records.active_rebuild_progress_age", 901, attributes=attributes)
    gauge.assert_called_with("squid.records.active_rebuild_progress_age", 0, attributes=attributes)


async def test_thread_checkpoints_extend_idle_time_but_respect_runtime_deadline(mocker: MockerFixture) -> None:
    clock = mocker.patch.object(progress, "monotonic", return_value=0)
    mocker.patch.object(progress, "_RUN_TIMEOUT", 1_000)

    async def rebuild_with_checkpoints() -> None:
        async with monitor_record_rebuild(BuildKind.DOOR):
            clock.return_value = 800
            await anyio.to_thread.run_sync(record_rebuild_checkpoint, "ranking categories")
            clock.return_value = 900
            await anyio.to_thread.run_sync(record_rebuild_checkpoint, "ranking categories")
            clock.return_value = 1_000
            await anyio.to_thread.run_sync(record_rebuild_checkpoint, "ranking categories")

    with pytest.raises(TimeoutError, match="exceeded its runtime deadline while ranking categories"):
        await rebuild_with_checkpoints()


async def test_monitor_preserves_publication_errors() -> None:
    failure = ValueError("publication failed")
    with pytest.raises(ValueError, match="publication failed") as raised:
        async with monitor_record_rebuild(BuildKind.DOOR):
            raise failure
    assert raised.value is failure
