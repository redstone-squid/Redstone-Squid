"""Eager component preparation and wall-time diagnostics, separate from layout work."""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from squid_ui.paths import ComponentPath
from squid_ui.runtime.definition import AnyComponent, Component
from squid_ui.runtime.error_boundary import ErrorBoundary
from squid_ui.runtime.tasks import anyio

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PreparationReport:
    component: AnyComponent
    paths: tuple[ComponentPath, ...]
    elapsed: float
    outcome: Literal["ready", "failed", "cancelled"]
    reused: bool
    error: BaseException | None = None


@dataclass(frozen=True, slots=True)
class PreparationBatch:
    elapsed: float
    components: tuple[PreparationReport, ...]


def needs_load(component: AnyComponent) -> bool:
    """Whether this instance still owes an ``on_load`` before it may render.

    A component that does not override the hook is never deferred, so a tree declaring no
    loads costs no extra pass.
    """
    return not component._loaded and type(component).on_load is not Component.on_load


class ComponentPreparation:
    """Load independent instances concurrently without starting mounted services.

    Reports describe the latest batch, including failures and cancellation. The
    slow threshold only emits diagnostics; it never cancels required loading.
    A failure below an ErrorBoundary goes to that boundary instead of raising.
    """

    def __init__(self, *, slow_threshold: float = 0.25) -> None:
        if slow_threshold < 0:
            message = "slow preparation threshold cannot be negative"
            raise ValueError(message)
        self._closed = False
        self.slow_threshold = slow_threshold
        self.latest = PreparationBatch(0, ())
        self.reports: dict[AnyComponent, PreparationReport] = {}

    def close(self) -> None:
        """Release retained diagnostics and ignore results from in-flight preparation."""
        self._closed = True
        self.reports.clear()
        self.latest = PreparationBatch(0, ())

    def _require_open(self) -> None:
        if self._closed:
            message = "component preparation is closed"
            raise RuntimeError(message)

    async def prepare(self, placements: Mapping[ComponentPath, AnyComponent]) -> PreparationBatch:
        self._require_open()
        paths: dict[AnyComponent, list[ComponentPath]] = {}
        for path, component in placements.items():
            paths.setdefault(component, []).append(path)
        # Before any load starts: one failing switches its boundary to the fallback, hiding it from siblings.
        boundaries = {component: ErrorBoundary.enclosing(component) for component in paths}
        reports: dict[AnyComponent, PreparationReport] = {}
        started = perf_counter()

        async def load(component: AnyComponent, locations: Sequence[ComponentPath]) -> None:
            began = perf_counter()
            reused = component._loaded
            outcome: Literal["ready", "failed", "cancelled"] = "ready"
            failure: BaseException | None = None
            boundary = boundaries[component]
            try:
                self._require_open()
                if not reused:
                    await component.on_load()
                    self._require_open()
                    component._loaded = True
            except Exception as error:
                failure = error
                outcome = "failed"
                if boundary is None or self._closed:
                    raise
                boundary.catch(error)
            except BaseException as error:
                failure = error
                outcome = "cancelled" if isinstance(error, anyio.get_cancelled_exc_class()) else "failed"
                raise
            finally:
                elapsed = perf_counter() - began
                reports[component] = PreparationReport(component, tuple(locations), elapsed, outcome, reused, failure)
                if not reused and elapsed >= self.slow_threshold:
                    _logger.warning(
                        "Component preparation took %.3fs: %s at %s (%s)",
                        elapsed,
                        type(component).__name__,
                        ", ".join(map(str, locations)),
                        outcome,
                    )

        try:
            if len(paths) == 1:
                component, locations = next(iter(paths.items()))
                await load(component, locations)
            else:
                async with anyio.create_task_group() as tasks:
                    for component, locations in paths.items():
                        tasks.start_soon(load, component, locations)
        finally:
            batch = PreparationBatch(
                perf_counter() - started, tuple(reports[component] for component in paths if component in reports)
            )
            if not self._closed:
                self.reports.update(reports)
                self.latest = batch
        return batch
