"""Measure flying machines with the `fmdb` command of Flying Machine DB.

It is AGPL-3.0, so it stays a separate program. https://github.com/KK-mp4/fmdb
"""

import os
import shutil
import signal
import subprocess
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from squid.core.schematics.domain.flight import EngineFlight, FlightDetection, MovementMode
from squid.core.schematics.domain.models import SchematicFormat
from squid.core.schematics.errors import InvalidSchematicError, SchematicSupportUnavailableError

_READABLE = {SchematicFormat.LITEMATIC, SchematicFormat.SPONGE_SCHEM, SchematicFormat.LEGACY_SCHEMATIC}
_JOBS = 2
"""Engine processes at a time. Each schematic worker can start this many."""


class _FmdbRecord(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)


class _Mode(_FmdbRecord):
    x: int
    y: int
    z: int
    cycle_gt: Annotated[int, Field(strict=False)]
    """FMDB writes very long cycles as strings."""
    minimal_push_limit: int
    pinhole_size: int

    def to_domain(self) -> MovementMode:
        return MovementMode((self.x, self.y, self.z), self.cycle_gt, self.minimal_push_limit, self.pinhole_size)


class _EngineResult(_FmdbRecord):
    revision: str
    modes: list[_Mode]
    errors: list[str]

    @property
    def skipped(self) -> bool:
        """Whether the engine never ran, because the machine is too new for it or needs blocks it lacks."""
        return any(error.startswith("Skipped:") for error in self.errors)


class _Report(_FmdbRecord):
    accepted: bool
    error: str = ""
    movement_modes: list[_Mode] = []
    engine_results: dict[str, _EngineResult] = {}


def detect_flight(
    data: bytes, *, source_format: SchematicFormat, scratch: Path, helper: str, timeout_seconds: float
) -> FlightDetection:
    """Start the machine in every engine that supports it and watch for movement that repeats.

    Large machines can need minutes, so give up with a reason after `timeout_seconds`.
    `helper` unpacks some engines into `scratch` and runs them from there, so it must allow executables.
    """
    if shutil.which(helper) is None:
        msg = f"Required executable was not found: {helper}"
        raise SchematicSupportUnavailableError(
            msg, developer_action="Deploy the runtime-video worker image, or install fmdb on PATH."
        )
    if source_format not in _READABLE:
        return FlightDetection(reason="FMDB cannot read this file format.")
    source = scratch / f"machine.{source_format.value}"
    source.write_bytes(data)
    # FMDB reads options from a JSON file beside the schematic. Optimizing takes most of its time.
    source.with_suffix(".json").write_text('{"optimize": false}')
    with subprocess.Popen(
        [helper, "analyze", str(source), "--jobs", str(_JOBS)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "TMPDIR": str(scratch)},
        # Its own process group, so that a timeout also stops the engines it started.
        start_new_session=True,
    ) as process:
        try:
            output, log = process.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)  # pyrefly: ignore[missing-attribute]
            return FlightDetection(reason="The machine took too long to simulate.")
    try:
        report = _Report.model_validate_json(output)
    except ValidationError as exc:
        msg = "FMDB did not return a flight report."
        raise InvalidSchematicError(
            msg, context={"exit_code": process.returncode, "log": log[-4096:], "validation_error": str(exc)}
        ) from exc
    if not report.accepted:
        return FlightDetection(reason=report.error)
    return FlightDetection(
        modes=tuple(mode.to_domain() for mode in report.movement_modes),
        engines=tuple(
            EngineFlight(engine, run.revision, tuple(mode.to_domain() for mode in run.modes))
            for engine, run in report.engine_results.items()
            if not run.skipped
        ),
    )
