"""Telemetry integration with the optional OpenTelemetry SDK.

The live SDK connects HTTP and SQL spans, correlation IDs in logs, and trace headers passed
to schematic workers. These tests also read exported worker metrics without an external collector."""

import io
import logging
from typing import Any, cast
from uuid import uuid4

import pytest
from litestar import Litestar, get
from litestar.testing import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

pytest.importorskip("opentelemetry.sdk")

from opentelemetry import metrics, propagate, trace  # pyright: ignore[reportMissingImports]
from opentelemetry.exporter.otlp.proto.http import (  # pyright: ignore[reportMissingImports]
    metric_exporter,
    trace_exporter,
)
from opentelemetry.instrumentation.aiohttp_client import (  # pyright: ignore[reportMissingImports]
    AioHttpClientInstrumentor,
)
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor  # pyright: ignore[reportMissingImports]
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor  # pyright: ignore[reportMissingImports]
from opentelemetry.sdk.metrics import MeterProvider  # pyright: ignore[reportMissingImports]
from opentelemetry.sdk.metrics.export import (  # pyright: ignore[reportMissingImports]
    ConsoleMetricExporter,
    HistogramDataPoint,
    InMemoryMetricReader,
    NumberDataPoint,
)
from opentelemetry.sdk.trace import TracerProvider  # pyright: ignore[reportMissingImports]
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # pyright: ignore[reportMissingImports]
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # pyright: ignore[reportMissingImports]
    InMemorySpanExporter,
)
from opentelemetry.trace.status import Status, StatusCode  # pyright: ignore[reportMissingImports]
from pytest_mock import MockerFixture

from squid import observability as startup
from squid.api.observability import instrument_api_app
from squid.config import ObservabilityConfig
from squid.core import observability
from squid.core.observability import (
    TraceContextFilter,
    correlation_id,
    extracted_trace_span,
    trace_context_headers,
    trace_span,
)
from squid.core.worker_context import worker_execution


def test_squid_telemetry_composes_with_a_live_sdk() -> None:
    """Use one instrumented app and provider to check nesting, correlation, and trace propagation."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    previous_active = observability._ACTIVE  # pyright: ignore[reportPrivateUsage]
    observability._ACTIVE = _live_telemetry(provider=provider)  # pyright: ignore[reportPrivateUsage]
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLAlchemyInstrumentor().instrument(engine=engine, tracer_provider=provider, skip_dep_check=True)

    @get(sync_to_thread=False, path="/probe")
    def probe() -> dict[str, int]:
        with engine.connect() as connection:
            return {"value": connection.execute(text("select 1")).scalar_one()}

    @get(sync_to_thread=False, path="/correlation")
    def correlation() -> dict[str, str]:
        return {"error_id": correlation_id()}

    api = Litestar([probe, correlation])
    config = ObservabilityConfig.model_validate({"enabled": True, "endpoint": "http://collector:4318"})
    instrument_api_app(api, config)
    try:
        with TestClient(api) as client:
            assert client.get("/probe").json() == {"value": 1}
            traced_error_id = client.get("/correlation").json()["error_id"]
        command_record = logging.LogRecord("squid.bot", logging.INFO, __file__, 1, "command", (), None)
        worker_record = logging.LogRecord("squid.worker", logging.INFO, __file__, 1, "forwarded", (), None)
        vars(worker_record).update(trace_id="c" * 32, span_id="d" * 16)
        with trace_span(
            "discord.command submit",
            {"squid.command.name": "submit", "squid.surface": "application_command"},
        ):
            TraceContextFilter().filter(command_record)
            assert TraceContextFilter().filter(worker_record)
        tracer = trace.get_tracer("propagation-test")
        with tracer.start_as_current_span("schematic.supervisor"):
            carrier = trace_context_headers()
        with extracted_trace_span(
            "schematic.worker analyze",
            carrier,
            {"squid.schematic.operation": "analyze"},
        ):
            pass
    finally:
        SQLAlchemyInstrumentor().uninstrument()
        engine.dispose()
        provider.shutdown()
        observability._ACTIVE = previous_active  # pyright: ignore[reportPrivateUsage]

    spans = exporter.get_finished_spans()
    server_span = next(span for span in spans if span.name == "GET /probe" and span.kind.name == "SERVER")
    sql_span = next(span for span in spans if span.name.upper().startswith("SELECT"))
    correlation_span = next(span for span in spans if span.name == "GET /correlation" and span.kind.name == "SERVER")
    command_span = next(span for span in spans if span.name == "discord.command submit")
    supervisor_span = next(span for span in spans if span.name == "schematic.supervisor")
    worker_span = next(span for span in spans if span.name == "schematic.worker analyze")
    assert sql_span.context is not None
    assert server_span.context is not None
    assert correlation_span.context is not None
    assert sql_span.context.trace_id == server_span.context.trace_id
    assert sql_span.parent is not None
    assert sql_span.parent.span_id == server_span.context.span_id
    assert traced_error_id == f"{correlation_span.context.trace_id:032x}"
    assert command_span.context is not None
    assert vars(command_record)["trace_id"] == f"{command_span.context.trace_id:032x}"
    assert vars(command_record)["span_id"] == f"{command_span.context.span_id:016x}"
    assert vars(worker_record)["trace_id"] == "c" * 32
    assert vars(worker_record)["span_id"] == "d" * 16
    assert command_span.attributes is not None
    assert "squid.user.id" not in command_span.attributes
    traceparent = carrier["traceparent"]
    assert isinstance(traceparent, str)
    assert traceparent.startswith("00-")
    assert worker_span.parent is not None
    assert supervisor_span.context is not None
    assert worker_span.parent.span_id == supervisor_span.context.span_id


def test_configured_process_traces_claimed_jobs_and_their_queries_only(mocker: MockerFixture) -> None:
    """Empty polls, unowned queries, and pool checkouts leave no spans."""
    exporter = InMemorySpanExporter()
    mocker.patch.object(trace_exporter, "OTLPSpanExporter", return_value=exporter)
    mocker.patch.object(metric_exporter, "OTLPMetricExporter", return_value=ConsoleMetricExporter(out=io.StringIO()))
    mocker.patch.object(trace, "set_tracer_provider")
    mocker.patch.object(metrics, "set_meter_provider")
    config = ObservabilityConfig.model_validate({"enabled": True, "endpoint": "http://collector:4318"})
    handle = startup._configure_otel(config, service_name="test")  # pyright: ignore[reportPrivateUsage]
    engine = create_engine("sqlite://", poolclass=StaticPool)
    try:
        telemetry = observability.active_telemetry()
        assert telemetry is not None
        telemetry.instrument_database(engine)

        def query() -> None:
            with engine.connect() as connection:
                connection.execute(text("select 1"))

        query()
        with worker_execution("test-poll"):
            query()
        with worker_execution("test-queue", uuid4()):
            query()
    finally:
        handle.shutdown()
        SQLAlchemyInstrumentor().uninstrument()
        AioHttpClientInstrumentor().uninstrument()
        HTTPXClientInstrumentor().uninstrument()
        engine.dispose()

    spans = exporter.get_finished_spans()
    assert len(spans) == 2
    job_span = next(span for span in spans if span.name == "squid.job test-queue")
    query_span = next(span for span in spans if span.name.upper().startswith("SELECT"))
    assert query_span.parent is not None
    assert job_span.context is not None
    assert query_span.parent.span_id == job_span.context.span_id


def test_worker_without_trace_header_starts_a_root_span() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    previous_active = observability._ACTIVE  # pyright: ignore[reportPrivateUsage]
    observability._ACTIVE = _live_telemetry(provider=provider)  # pyright: ignore[reportPrivateUsage]
    try:
        with extracted_trace_span(
            "schematic.worker capabilities",
            {},
            {"squid.schematic.operation": "capabilities"},
        ):
            pass
    finally:
        provider.shutdown()
        observability._ACTIVE = previous_active  # pyright: ignore[reportPrivateUsage]

    (span,) = exporter.get_finished_spans()
    assert span.parent is None


def test_worker_metrics_are_recorded_by_the_optional_sdk() -> None:
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=(reader,))
    previous_active = observability._ACTIVE  # pyright: ignore[reportPrivateUsage]
    previous_counters = observability._counters  # pyright: ignore[reportPrivateUsage]
    previous_histograms = observability._histograms  # pyright: ignore[reportPrivateUsage]
    observability._ACTIVE = _live_telemetry(meter_provider=provider)  # pyright: ignore[reportPrivateUsage]
    observability._counters = {}  # pyright: ignore[reportPrivateUsage]
    observability._histograms = {}  # pyright: ignore[reportPrivateUsage]
    try:
        observability.add_counter(
            "squid.schematic.worker.crashes",
            attributes={"squid.worker.exit_code": -9, "squid.worker.failure_reason": "crash"},
        )
        observability.record_histogram(
            "squid.schematic.operation.duration",
            0.25,
            attributes={"squid.schematic.operation": "analyze", "squid.outcome": "error"},
        )
        metrics_data = reader.get_metrics_data()
    finally:
        provider.shutdown()
        observability._ACTIVE = previous_active  # pyright: ignore[reportPrivateUsage]
        observability._counters = previous_counters  # pyright: ignore[reportPrivateUsage]
        observability._histograms = previous_histograms  # pyright: ignore[reportPrivateUsage]

    assert metrics_data is not None
    metrics = {
        metric.name: metric
        for resource_metrics in metrics_data.resource_metrics
        for scope_metrics in resource_metrics.scope_metrics
        for metric in scope_metrics.metrics
    }
    crash_point = metrics["squid.schematic.worker.crashes"].data.data_points[0]
    duration_point = metrics["squid.schematic.operation.duration"].data.data_points[0]
    assert isinstance(crash_point, NumberDataPoint)
    assert isinstance(duration_point, HistogramDataPoint)
    assert crash_point.attributes == {"squid.worker.exit_code": -9, "squid.worker.failure_reason": "crash"}
    assert crash_point.value == 1
    assert duration_point.attributes == {"squid.schematic.operation": "analyze", "squid.outcome": "error"}
    assert duration_point.count == 1


def _live_telemetry(
    *,
    provider: TracerProvider | None = None,
    meter_provider: MeterProvider | None = None,
) -> Any:
    tracer_provider = provider or trace.get_tracer_provider()
    resolved_meter_provider = meter_provider or MeterProvider()
    return observability.Telemetry(
        pid=observability.os.getpid(),
        tracer=cast(Any, tracer_provider.get_tracer("squid")),
        worker_tracer=cast(Any, tracer_provider.get_tracer("squid.worker")),
        meter=cast(Any, resolved_meter_provider.get_meter("squid.test")),
        propagator=cast(Any, propagate),
        current_span=cast(Any, trace.get_current_span),
        error_status=lambda: Status(StatusCode.ERROR),
        instrument_database=lambda _engine: None,
    )
