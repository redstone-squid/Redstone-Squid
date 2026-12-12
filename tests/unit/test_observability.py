"""Optional process-local observability setup tests."""

import logging
from collections.abc import Iterator
from typing import Any

import pytest
from pytest_mock import MockerFixture

from squid import observability as startup
from squid.config import ObservabilityConfig
from squid.core import observability
from squid.observability import ObservabilityHandle, configure_observability


@pytest.fixture(autouse=True)
def _reset_observability_state() -> Iterator[None]:
    """Isolate module caches between tests without installing a real telemetry SDK."""
    previous_pid = startup._configured_pid  # pyright: ignore[reportPrivateUsage]
    previous_handle = startup._configured_handle  # pyright: ignore[reportPrivateUsage]
    previous_active = observability._ACTIVE  # pyright: ignore[reportPrivateUsage]
    previous_counters = observability._counters  # pyright: ignore[reportPrivateUsage]
    previous_histograms = observability._histograms  # pyright: ignore[reportPrivateUsage]
    previous_gauges = observability._gauges  # pyright: ignore[reportPrivateUsage]
    startup._configured_pid = None  # pyright: ignore[reportPrivateUsage]
    startup._configured_handle = None  # pyright: ignore[reportPrivateUsage]
    observability._ACTIVE = None  # pyright: ignore[reportPrivateUsage]
    observability._counters = {}  # pyright: ignore[reportPrivateUsage]
    observability._histograms = {}  # pyright: ignore[reportPrivateUsage]
    observability._gauges = {}  # pyright: ignore[reportPrivateUsage]
    yield
    startup._configured_pid = previous_pid  # pyright: ignore[reportPrivateUsage]
    startup._configured_handle = previous_handle  # pyright: ignore[reportPrivateUsage]
    observability._ACTIVE = previous_active  # pyright: ignore[reportPrivateUsage]
    observability._counters = previous_counters  # pyright: ignore[reportPrivateUsage]
    observability._histograms = previous_histograms  # pyright: ignore[reportPrivateUsage]
    observability._gauges = previous_gauges  # pyright: ignore[reportPrivateUsage]


def enabled_config() -> ObservabilityConfig:
    return ObservabilityConfig.model_validate({"enabled": True, "endpoint": "http://collector:4318"})


def test_disabled_configuration_does_not_probe_optional_dependency(mocker: MockerFixture) -> None:
    configure_sdk = mocker.patch.object(startup, "_configure_otel")

    handle = configure_observability(ObservabilityConfig(), service_name="bot")
    handle.shutdown()

    configure_sdk.assert_not_called()


def test_enabled_configuration_is_process_idempotent(mocker: MockerFixture) -> None:
    shutdown = mocker.Mock()
    configured = ObservabilityHandle(shutdown)
    configure_sdk = mocker.patch.object(startup, "_configure_otel", return_value=configured)

    first = configure_observability(enabled_config(), service_name="api")
    second = configure_observability(enabled_config(), service_name="api")
    first.shutdown()
    second.shutdown()

    assert first is second
    configure_sdk.assert_called_once_with(enabled_config(), service_name="api")
    shutdown.assert_called_once_with()


def test_shutdown_clears_active_telemetry_and_metric_caches(mocker: MockerFixture) -> None:
    telemetry = _fake_telemetry(mocker)
    counter = mocker.Mock()
    telemetry.activate()
    observability._counters["counter"] = counter  # pyright: ignore[reportPrivateUsage]
    observability._histograms["histogram"] = mocker.Mock()  # pyright: ignore[reportPrivateUsage]
    observability._gauges["gauge"] = mocker.Mock()  # pyright: ignore[reportPrivateUsage]

    handle = ObservabilityHandle(telemetry.deactivate)
    handle.shutdown()
    observability.add_counter("counter")

    assert observability._ACTIVE is None  # pyright: ignore[reportPrivateUsage]
    assert observability._counters == {}  # pyright: ignore[reportPrivateUsage]
    assert observability._histograms == {}  # pyright: ignore[reportPrivateUsage]
    assert observability._gauges == {}  # pyright: ignore[reportPrivateUsage]
    counter.add.assert_not_called()


def test_correlation_scope_stamps_logs_preserves_existing_ids_and_unbinds() -> None:
    record = logging.LogRecord("squid.test", logging.INFO, __file__, 1, "message", (), None)
    forwarded = _correlated_record("worker message", correlation="already-set")

    with observability.correlation_scope() as outer:
        with observability.correlation_scope() as inner:
            assert inner == outer
            assert observability.correlation_id() == outer
        assert observability.correlation_id() == outer
        observability.TraceContextFilter().filter(record)
        observability.TraceContextFilter().filter(forwarded)

    assert vars(record)["request_id"] == outer
    assert vars(forwarded)["request_id"] == "already-set"
    assert observability.correlation_id() != outer


def test_correlated_log_buffer_keeps_the_most_recent_records_per_correlation() -> None:
    buffer = observability.CorrelatedLogBuffer(max_records=2)
    buffer.setFormatter(logging.Formatter("%(message)s"))

    for index in range(3):
        buffer.handle(_correlated_record(f"first-{index}", correlation="one"))
    buffer.handle(_correlated_record("other", correlation="two"))
    buffer.handle(logging.LogRecord("squid.test", logging.INFO, __file__, 1, "loose", (), None))

    assert buffer.drain("one") == ("first-1", "first-2")
    assert buffer.drain("two") == ("other",)
    assert buffer.drain("one") == ()
    assert buffer.drain("two") == ()


def _correlated_record(message: str, *, correlation: str) -> logging.LogRecord:
    record = logging.LogRecord("squid.test", logging.INFO, __file__, 1, message, (), None)
    record.request_id = correlation
    return record


def _fake_telemetry(mocker: MockerFixture, *, pid: int | None = None) -> Any:
    return observability.Telemetry(
        pid=observability.os.getpid() if pid is None else pid,
        tracer=mocker.Mock(),
        worker_tracer=mocker.Mock(),
        meter=mocker.Mock(),
        propagator=mocker.Mock(),
        current_span=mocker.Mock(),
        error_status=mocker.Mock(),
        instrument_database=mocker.Mock(),
    )
