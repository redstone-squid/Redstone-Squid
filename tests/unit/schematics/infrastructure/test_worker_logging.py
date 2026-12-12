# pyright: reportPrivateUsage=false
"""Structured schematic worker logging tests."""

import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any, NoReturn, Protocol

import anyio
import pytest
from pytest_mock import MockerFixture

from squid.config import SchematicConfig
from squid.core.schematics.infrastructure import worker as worker_module
from squid.core.schematics.infrastructure.wire import Frame
from squid.core.schematics.infrastructure.worker import (
    SchematicWorkerPool,
    _record_worker_failure,
    _Worker,
    _worker_log_record,
)


def unowned_worker(config: SchematicConfig | None = None) -> _Worker:
    """A worker for the tests that drive its pump themselves rather than spawning one."""

    def refuse(_pump: Callable[[], Coroutine[Any, Any, None]]) -> NoReturn:
        raise AssertionError("This test must not spawn an unowned stderr pump.")

    return _Worker(config or SchematicConfig(), refuse)


def test_worker_log_record_preserves_child_identity_and_fields() -> None:
    record = _worker_log_record(
        json.dumps(
            {
                "created": 1234.5,
                "levelname": "DEBUG",
                "name": "squid.core.schematics.infrastructure.worker_main",
                "message": "Could not lower worker priority.",
                "pathname": "/worker_main.py",
                "lineno": 70,
                "squid.schematic.operation": "render",
                "exc_info": "Traceback (most recent call last): ...",
            }
        ),
        2718,
    )

    assert record is not None
    assert record.levelno == logging.DEBUG
    assert record.name == "squid.core.schematics.infrastructure.worker_main"
    assert record.getMessage() == "Could not lower worker priority."
    assert record.created == 1234.5
    assert record.exc_text == "Traceback (most recent call last): ..."
    assert getattr(record, "squid.schematic.operation") == "render"
    assert vars(record)["worker_pid"] == 2718


class ChildProcessFactory(Protocol):
    async def __call__(
        self, stderr: bytes = b"", *, returncode: int = 0, stream_limit: int = 65536
    ) -> asyncio.subprocess.Process: ...


@pytest.fixture
async def child_process() -> AsyncIterator[ChildProcessFactory]:
    """Spawn real Python children and reap them after each test, including on cancellation."""
    children: list[asyncio.subprocess.Process] = []

    async def spawn(
        stderr: bytes = b"", *, returncode: int = 0, stream_limit: int = 65536
    ) -> asyncio.subprocess.Process:
        script = f"import sys; sys.stderr.buffer.write({stderr!r}); sys.exit({returncode})"
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            script,
            stderr=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            start_new_session=os.name == "posix",
            limit=stream_limit,
        )
        children.append(process)
        return process

    try:
        yield spawn
    finally:
        with anyio.CancelScope(shield=True), anyio.fail_after(5):
            for process in children:
                if process.returncode is None:
                    process.kill()
                # communicate() would re-raise a stream exception deliberately injected by a test.
                if process.stderr is not None and process.stderr.exception() is not None:
                    await process.wait()
                else:
                    await process.communicate()


def child_record(message: str, *, level: str = "INFO") -> bytes:
    return (json.dumps({"levelname": level, "name": "squid.core.schematics.child", "message": message}) + "\n").encode()


async def test_stderr_pump_reemits_json_and_falls_back_for_native_output(
    child_process: ChildProcessFactory, caplog: pytest.LogCaptureFixture
) -> None:
    process = await child_process(child_record("Structured child record", level="DEBUG") + b"native panic output\n")

    with anyio.fail_after(5), caplog.at_level(logging.DEBUG, logger="squid.core.schematics"):
        await unowned_worker()._pump_stderr(process)

    structured, fallback = caplog.records
    assert (structured.name, structured.levelno, structured.getMessage()) == (
        "squid.core.schematics.child",
        logging.DEBUG,
        "Structured child record",
    )
    assert fallback.levelno == logging.WARNING
    assert fallback.getMessage() == "Schematic worker emitted unstructured stderr: native panic output"
    assert all(vars(record)["worker_pid"] == process.pid for record in caplog.records)


async def test_leaving_the_pool_lifetime_stops_every_stderr_pump(mocker: MockerFixture) -> None:
    """A pump outliving its pool would hold a dead child's pipe open for the whole process.

    The stream here is never fed, so the pump is parked in `readline` and can only end by
    being cancelled -- which is the pool's shutdown doing its job, not the pipe closing.
    """
    process = mocker.Mock(stderr=asyncio.StreamReader(), pid=2718, returncode=None)
    pool = SchematicWorkerPool(SchematicConfig(workers=1))
    worker = pool._workers[0]

    with anyio.fail_after(5):
        async with pool.running():
            pump = worker._start_pump(process)
            assert not pump.finished.is_set()

    assert pump.finished.is_set()


async def test_worker_request_injects_trace_context_into_frame(mocker: MockerFixture) -> None:
    worker = unowned_worker()
    stdout = asyncio.StreamReader()
    stdout.feed_data(Frame({"id": 1, "ok": True, "result": {}}).encode())
    stdin = mocker.Mock()
    stdin.drain = mocker.AsyncMock()
    process = mocker.Mock(stdin=stdin, stdout=stdout)
    mocker.patch.object(worker, "_ensure_started", new=mocker.AsyncMock(return_value=process))
    headers = mocker.patch.object(
        worker_module,
        "trace_context_headers",
        return_value={"traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01"},
    )

    await worker.request("capabilities", {}, (), 1.0)

    headers.assert_called_once_with()
    encoded = stdin.write.call_args.args[0]
    assert b'"trace":{"traceparent":"00-' in encoded
    assert b'"params":{},"traceparent"' not in encoded


def test_attributable_rlimit_exit_records_crash_and_rlimit_metrics(
    mocker: MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    sigxcpu = getattr(signal, "SIGXCPU", None)
    if sigxcpu is None:
        pytest.skip("CPU rlimit signals are POSIX-only")
    add = mocker.patch.object(worker_module, "add_counter")

    with caplog.at_level(logging.WARNING, logger=worker_module.logger.name):
        _record_worker_failure(-sigxcpu, reason="crash")  # pyright: ignore[reportPrivateUsage]

    # Metrics are a no-op without the observability extra, so the logs carry the same facts.
    messages = [record.getMessage() for record in caplog.records]
    assert any("Schematic worker failed (crash)" in message for message in messages)
    assert any("exceeded its cpu limit" in message for message in messages)

    assert add.call_args_list == [
        mocker.call(
            "squid.schematic.worker.crashes",
            attributes={"squid.worker.failure_reason": "crash", "squid.worker.exit_code": -sigxcpu},
        ),
        mocker.call(
            "squid.schematic.worker.rlimit_kills",
            attributes={"squid.worker.rlimit": "cpu", "squid.worker.exit_code": -sigxcpu},
        ),
    ]
