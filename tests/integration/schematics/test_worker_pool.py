"""Native schematic analysis and subprocess recovery.

Check fingerprint semantics used by duplicate detection, error propagation, and the ability
to serve another request after a worker crashes.
"""

import functools
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import pytest

from squid.config import SchematicConfig
from squid.core.schematics.domain.doors.detection import ControlUse
from squid.core.schematics.domain.models import FingerprintPreset, SchematicFormat, SchematicLimits
from squid.core.schematics.errors import (
    AmbiguousSimulationInputError,
    InvalidSchematicError,
    SchematicWorkerCrashedError,
)
from squid.core.schematics.infrastructure.worker import SchematicWorkerPool

pytestmark = [pytest.mark.schematic, pytest.mark.asyncio]


def owned_pool(test: Callable[..., Awaitable[None]]) -> Callable[..., Awaitable[None]]:
    """Keep pool startup, the test, and shutdown in the same pytest task.

    The pool owns an AnyIO task group, whose cancel scope must exit in the task that entered it.
    """
    signature = inspect.signature(test)
    parameters = [parameter for name, parameter in signature.parameters.items() if name != "pool"]

    @functools.wraps(test)
    async def run(*args: Any, **kwargs: Any) -> None:
        worker_pool = SchematicWorkerPool(SchematicConfig(workers=1, restart_backoff_seconds=0.05))
        async with worker_pool.running():
            kwargs["pool"] = worker_pool
            await test(*args, **kwargs)

    run.__signature__ = signature.replace(parameters=parameters)  # type: ignore[attr-defined]
    return run


@owned_pool
async def test_worker_reads_native_formats(
    pool: SchematicWorkerPool,
    native_format_inputs: dict[SchematicFormat, bytes],
) -> None:
    for source_format, data in native_format_inputs.items():
        analysis = await pool.analyze(data, limits=SchematicLimits(), source_format=source_format)
        assert analysis.metrics.source_format is source_format


@owned_pool
async def test_shape_separates_builds_that_structural_lumps_together(
    pool: SchematicWorkerPool, periodic_door: Callable[..., bytes]
) -> None:
    """The structural fingerprint is coarse: this added glass block changes only the shape comparison."""
    original, altered = periodic_door(), periodic_door(extra_block=True)

    structural = await pool.compare(original, altered, preset=FingerprintPreset.STRUCTURAL)
    shape = await pool.compare(original, altered, preset=FingerprintPreset.SHAPE)

    assert structural.identical is True
    assert shape.identical is False
    assert shape.footprint_distance > 0


@owned_pool
async def test_a_door_is_timed_by_the_blocks_of_its_hallway(
    pool: SchematicWorkerPool, framed_piston_door: bytes
) -> None:
    """One sticky piston takes 1.5 redstone ticks each way, whichever way the lever is found."""
    lever = (-10, 1, 0)
    door = await pool.detect_door(framed_piston_door, source_format=SchematicFormat.LITEMATIC)
    chosen = await pool.detect_door(framed_piston_door, source_format=SchematicFormat.LITEMATIC, control=lever)

    assert door.cycle is not None
    assert door.cycle.uses[0] == ControlUse(0, lever)
    assert (door.cycle.opening_time, door.cycle.closing_time) == (3, 3)
    assert chosen.cycle == door.cycle
    with pytest.raises(AmbiguousSimulationInputError):
        await pool.detect_door(framed_piston_door, source_format=SchematicFormat.LITEMATIC, control=(-5, 2, 0))


@owned_pool
async def test_export_round_trips_the_build(pool: SchematicWorkerPool, periodic_door: Callable[..., bytes]) -> None:
    target = SchematicFormat.SPONGE_SCHEM
    original = periodic_door()
    converted, losses = await pool.convert(original, target=target)

    before = await pool.analyze(original, limits=SchematicLimits())
    after = await pool.analyze(converted, limits=SchematicLimits(), source_format=target)

    assert losses == ()
    assert after.metrics.block_count == before.metrics.block_count
    assert after.metrics.dimensions == before.metrics.dimensions


@owned_pool
async def test_corrupt_bytes_come_back_as_a_typed_error_and_the_pool_keeps_serving(
    pool: SchematicWorkerPool, periodic_door: Callable[..., bytes]
) -> None:
    with pytest.raises(InvalidSchematicError):
        await pool.analyze(b"\x1f\x8bnot really a schematic", limits=SchematicLimits())

    assert (await pool.analyze(periodic_door(), limits=SchematicLimits())).metrics.block_count == 24


@owned_pool
async def test_a_worker_killed_mid_request_is_replaced_and_the_bot_survives(
    pool: SchematicWorkerPool, periodic_door: Callable[..., bytes], slow_schematic: bytes
) -> None:
    """Kill a busy worker, then check the failed request and a new request on its replacement."""
    await pool.capabilities()
    process = pool._workers[0]._process
    assert process is not None

    finished = anyio.Event()
    failures: list[Exception] = []

    async def analyze() -> None:
        try:
            await pool.analyze(slow_schematic, limits=SchematicLimits(), with_lattice=True)
        except Exception as error:
            failures.append(error)
        finally:
            finished.set()

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(analyze)
        await anyio.sleep(0.2)
        process.kill()
        await finished.wait()

    assert len(failures) == 1
    assert isinstance(failures[0], SchematicWorkerCrashedError)

    assert (await pool.analyze(periodic_door(), limits=SchematicLimits())).metrics.block_count == 24
