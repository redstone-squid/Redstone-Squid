"""Install OpenTelemetry middleware on the Litestar application."""

import logging
from typing import TYPE_CHECKING

import anyio

from squid.core.observability import active_telemetry, record_histogram

if TYPE_CHECKING:
    from litestar import Litestar

    from squid.config import ObservabilityConfig

logger = logging.getLogger(__name__)


def instrument_api_app(app: Litestar, config: ObservabilityConfig) -> None:
    """Wrap the app when process telemetry and ASGI instrumentation are available."""
    if not config.enabled or active_telemetry() is None:
        return

    try:
        from opentelemetry.instrumentation.asgi import (  # pyright: ignore[reportMissingImports]
            OpenTelemetryMiddleware,
        )
    except ModuleNotFoundError as exc:
        if exc.name != "opentelemetry" and not (exc.name or "").startswith("opentelemetry."):
            raise
        logger.warning("OpenTelemetry ASGI instrumentation is unavailable.")
        return

    # OpenTelemetry types ASGI scopes as mappings; Litestar uses the equivalent TypedDicts.
    # Per-message send and receive spans outnumbered the request spans without adding timing we use.
    app.asgi_handler = OpenTelemetryMiddleware(  # type: ignore[bad-assignment]
        app.asgi_handler,
        exclude_spans=["send", "receive"],
    )


async def monitor_event_loop() -> None:
    """Measure scheduling delays separately in each API worker."""
    while True:
        expected = anyio.current_time() + 1
        await anyio.sleep_until(expected)
        record_histogram("squid.api.event_loop_lag_seconds", max(0.0, anyio.current_time() - expected))
