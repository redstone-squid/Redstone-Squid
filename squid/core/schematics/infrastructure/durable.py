"""Send schematic operations from application processes to the background worker.

QueuedSchematicAnalyzer stores input bytes and submits a database job through SchematicJobService.
SchematicJobRunner, running in the background worker process, loads those inputs and calls its
native analyzer. In production that analyzer is SchematicWorkerPool, which executes each operation
in a child process. The runner stores the result for the client to retrieve by polling.

The database job survives a client disconnect. The native subprocess boundary separately contains
engine crashes and enforces operation deadlines; the queue and the pool have different lifetimes.
"""

import asyncio
import dataclasses
import hashlib
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

import anyio
from anyio.abc import TaskGroup

from squid.config import SchematicConfig
from squid.core.actors import ActingContext, Actor
from squid.core.artifacts import ArtifactStore
from squid.core.concurrency import run_all, run_all_settled
from squid.core.errors import DatabaseUnavailableError, InfrastructureError, SquidError
from squid.core.schematics.application.commands import RenderRequest
from squid.core.schematics.application.jobs import (
    ClaimedSchematicJob,
    SchematicJobErrorKind,
    SchematicJobOperation,
    SchematicJobService,
    SchematicJobSnapshot,
)
from squid.core.schematics.application.ports import SchematicAnalyzer
from squid.core.schematics.application.video import SchematicVideoRenderer, VideoRenderRequest
from squid.core.schematics.domain.doors.detection import DoorDetection
from squid.core.schematics.domain.flight import FlightDetection, Launch
from squid.core.schematics.domain.models import (
    AnalyzerCapabilities,
    AutostackLattice,
    FingerprintPreset,
    SchematicAnalysis,
    SchematicComparison,
    SchematicFormat,
    SchematicLimits,
    VersionLossEntry,
)
from squid.core.schematics.domain.values import Vector3, VerifiedResourcePack
from squid.core.schematics.errors import (
    AmbiguousSimulationInputError,
    InvalidSchematicError,
    SchematicSupportUnavailableError,
    SchematicTimeoutError,
    SchematicTooLargeError,
    SchematicWorkerCrashedError,
)
from squid.core.schematics.infrastructure import wire
from squid.core.schematics.infrastructure.worker import current_schematic_job_id
from squid.core.worker_context import worker_execution

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _JobResponse:
    result: Mapping[str, Any]
    payload: bytes | None


class QueuedSchematicAnalyzer:
    """Submit requests to the durable queue and poll for their results.

    Each request stores its inputs before submitting a job. The wait timeout starts after submission,
    so it excludes input uploads. Timing out or cancelling the client stops the wait but does not
    cancel the durable job; a worker can still complete it later.
    """

    def __init__(
        self,
        jobs: SchematicJobService,
        artifacts: ArtifactStore,
        config: SchematicConfig,
    ) -> None:
        self._jobs = jobs
        self._artifacts = artifacts
        self._config = config

    async def capabilities(self) -> AnalyzerCapabilities:
        if not self._config.enabled:
            return AnalyzerCapabilities(available=False, unavailable_reason="Schematic support is disabled.")
        try:
            response = await self._request(
                "capabilities", {}, (), timeout_seconds=self._config.job_wait_timeout_seconds
            )
        except SquidError as error:
            return AnalyzerCapabilities(available=False, unavailable_reason=error.public_detail())
        return wire.decode_capabilities(response.result["capabilities"])

    async def analyze(
        self,
        data: bytes,
        *,
        limits: SchematicLimits,
        with_lattice: bool = False,
        source_format: SchematicFormat | None = None,
    ) -> SchematicAnalysis:
        self._require_enabled()
        response = await self._request(
            "analyze",
            {
                "limits": dataclasses.asdict(limits),
                "with_lattice": with_lattice,
                "source_format": source_format.value if source_format is not None else None,
                "lattice_max_block_count": self._config.lattice_max_block_count,
            },
            (data,),
            timeout_seconds=self._config.job_wait_timeout_seconds,
        )
        return wire.decode_analysis(response.result["analysis"])

    async def convert(
        self,
        data: bytes,
        *,
        target: SchematicFormat,
        data_version: int | None = None,
    ) -> tuple[bytes, tuple[VersionLossEntry, ...]]:
        self._require_enabled()
        response = await self._request(
            "convert",
            {"target": target.value, "data_version": data_version},
            (data,),
            timeout_seconds=self._config.job_wait_timeout_seconds,
        )
        return response.payload or b"", wire.decode_losses(response.result["losses"])

    async def compare(
        self,
        left: bytes,
        right: bytes,
        *,
        preset: FingerprintPreset,
        timeout_seconds: float | None = None,
    ) -> SchematicComparison:
        self._require_enabled()
        wait_timeout = min(
            self._config.job_wait_timeout_seconds,
            timeout_seconds if timeout_seconds is not None else self._config.job_wait_timeout_seconds,
        )
        response = await self._request(
            "compare",
            {"preset": preset.value, "timeout_seconds": timeout_seconds},
            (left, right),
            timeout_seconds=wait_timeout,
        )
        return wire.decode_comparison(response.result["comparison"])

    async def render(
        self, data: bytes, *, request: RenderRequest, resource_pack: VerifiedResourcePack | None = None
    ) -> bytes:
        self._require_enabled()
        inputs = (data,) if resource_pack is None else (data, resource_pack.data)
        pack_metadata = wire.encode_resource_pack(resource_pack) if resource_pack is not None else None
        response = await self._request(
            "render",
            {"request": wire.encode_render_request(request), "resource_pack": pack_metadata},
            inputs,
            timeout_seconds=self._config.job_wait_timeout_seconds,
        )
        return response.payload or b""

    async def render_video(
        self, data: bytes, *, request: VideoRenderRequest, resource_pack: VerifiedResourcePack
    ) -> bytes:
        self._require_enabled()
        response = await self._request(
            "render_video",
            {"request": request.model_dump(mode="json"), "resource_pack": wire.encode_resource_pack(resource_pack)},
            (data, resource_pack.data),
            timeout_seconds=self._config.job_wait_timeout_seconds,
        )
        return response.payload or b""

    async def detect_door(
        self, data: bytes, *, source_format: SchematicFormat, control: Vector3 | None = None
    ) -> DoorDetection:
        self._require_enabled()
        response = await self._request(
            "detect_door",
            {"source_format": source_format.value, "control": control},
            (data,),
            timeout_seconds=self._config.job_wait_timeout_seconds,
        )
        return wire.decode_door(response.result["door"])

    async def detect_flight(
        self, data: bytes, *, source_format: SchematicFormat, launches: tuple[Launch, ...] = ()
    ) -> FlightDetection:
        self._require_enabled()
        response = await self._request(
            "detect_flight",
            {"source_format": source_format.value, "launches": wire.encode_launches(launches)},
            (data,),
            timeout_seconds=self._config.job_wait_timeout_seconds,
        )
        return wire.decode_flight(response.result["flight"])

    async def autostack(self, data: bytes, *, lattice: AutostackLattice, counts: tuple[int, ...]) -> bytes:
        self._require_enabled()
        response = await self._request(
            "autostack",
            {"lattice": wire.encode_lattice(lattice), "counts": list(counts)},
            (data,),
            timeout_seconds=self._config.job_wait_timeout_seconds,
        )
        return response.payload or b""

    async def aclose(self) -> None:
        """The queued client owns no process-local resources."""

    async def _request(
        self,
        operation: SchematicJobOperation,
        params: Mapping[str, Any],
        payloads: Sequence[bytes],
        *,
        timeout_seconds: float,
    ) -> _JobResponse:
        input_keys = tuple(await run_all([partial(self._stage_input, payload) for payload in payloads]))
        job_id = await self._jobs.submit(operation, params, input_keys)
        try:
            async with asyncio.timeout(timeout_seconds):
                while True:
                    snapshot = await self._jobs.get(job_id)
                    if snapshot is None:
                        msg = "The schematic job result disappeared before it was collected."
                        raise InfrastructureError(msg, resource="schematic", context={"job_id": job_id})
                    if snapshot.dead_at is not None:
                        raise _job_failure(operation, timeout_seconds, snapshot)
                    if snapshot.completed_at is not None:
                        payload = await self._load_result(snapshot)
                        return _JobResponse(snapshot.result or {}, payload)
                    await asyncio.sleep(self._config.job_poll_interval_seconds)
        except TimeoutError:
            raise SchematicTimeoutError(operation=operation, timeout_seconds=timeout_seconds) from None

    async def _stage_input(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        key = f"schematics/{digest[:2]}/{digest}"
        metadata = await self._artifacts.put(key, data, content_type="application/octet-stream")
        if metadata.byte_size != len(data) or metadata.sha256 not in (None, digest):
            msg = "Object storage did not confirm a staged schematic job input."
            raise InfrastructureError(msg, resource="schematic", context={"sha256": digest})
        return key

    async def _load_result(self, snapshot: SchematicJobSnapshot) -> bytes | None:
        if snapshot.result_object_key is None:
            return None
        payload = await self._artifacts.get(
            snapshot.result_object_key,
            max_bytes=self._config.max_job_artifact_bytes,
        )
        if payload is None:
            msg = "The schematic worker completed without a readable result artifact."
            raise InfrastructureError(msg, resource="schematic", context={"job_id": snapshot.id})
        return payload

    def _require_enabled(self) -> None:
        if not self._config.enabled:
            raise SchematicSupportUnavailableError(developer_action="Enable schematic support in configuration.")


class SchematicJobRunner:
    """Execute claimed jobs with the worker process's native analyzer.

    Each job is its own invocation, run by the runner `attempts` opens; without
    `attempts`, jobs run as this runner.
    """

    def __init__(
        self,
        jobs: SchematicJobService,
        artifacts: ArtifactStore,
        analyzer: SchematicAnalyzer,
        config: SchematicConfig,
        *,
        attempts: Callable[[ActingContext], SchematicJobRunner] | None = None,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._attempts = attempts or (lambda _attempt: self)
        self._jobs = jobs
        self._artifacts = artifacts
        self._analyzer = analyzer
        self._config = config

    async def process_batch(self, *, limit: int = 8, renders: bool | None = None) -> None:
        """Claim jobs and let each finish recording its own outcome before reporting batch failures.

        A batch lasts as long as its slowest job. The worker runs renders and other operations as
        separate batches, chosen by `renders`, so a client waiting on a quick operation is not
        held up by a video.
        """
        self._actor.require_worker()
        jobs = await self._jobs.claim(limit=limit, renders=renders)
        # Jobs are independent. Let each record its outcome even if another job's handler
        # fails; cancelling it here would leave its claim reserved until the lease expires.
        await run_all_settled([partial(self._process, job) for job in jobs])

    async def cleanup(self) -> None:
        self._actor.require_worker()
        await self._jobs.cleanup(self._artifacts.delete)

    async def _process(self, job: ClaimedSchematicJob) -> None:
        with worker_execution("schematic-jobs", job.claim_token) as attempt:
            runner = self._attempts(attempt)
            token = current_schematic_job_id.set(job.id)
            try:
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(runner._renew_claim, job, tasks)
                    await runner._process_claimed(job)
                    tasks.cancel_scope.cancel()
            finally:
                current_schematic_job_id.reset(token)

    async def _renew_claim(self, job: ClaimedSchematicJob, tasks: TaskGroup) -> None:
        while True:
            await anyio.sleep(30)
            try:
                held = await self._jobs.renew(job)
            except Exception:
                # The lease outlasts several missed renewals, and the claim token still guards the result.
                logger.warning("Could not renew schematic job #%s; retrying", job.id, exc_info=True)
                continue
            if not held:
                tasks.cancel_scope.cancel()
                return

    async def _process_claimed(self, job: ClaimedSchematicJob) -> None:
        result_object_key: str | None = None
        try:
            inputs = await run_all([partial(self._load_input, job, key) for key in job.input_keys])
            result, output = await self._execute(job, inputs)
            if output is not None:
                # Include the claim token so an old worker cannot overwrite or delete a newer
                # worker's output after the job has been reclaimed.
                result_object_key = f"schematic-jobs/results/{job.id}/{job.claim_token}"
                if not await self._jobs.register_result_object(job, result_object_key):
                    return
                content_type = {"render": "image/png", "render_video": "video/mp4"}.get(
                    job.operation, "application/octet-stream"
                )
                await self._artifacts.put(result_object_key, output, content_type=content_type)
            applied = await self._jobs.complete(job, result, result_object_key)
            if not applied and result_object_key is not None:
                await self._artifacts.delete(result_object_key)
        except Exception as error:
            kind, context, terminal = _classify_error(error)
            dead = await self._jobs.fail(job, error, error_kind=kind, error_context=context, terminal=terminal)
            logger.warning(
                "Schematic job #%s (%s) failed: kind=%s, terminal=%s: %s\nRenderer diagnostics: %s",
                job.id,
                job.operation,
                kind,
                dead,
                error,
                context.get("renderer_log", "not available"),
                extra={"squid.schematic.job_id": job.id, "squid.schematic.operation": job.operation},
                exc_info=True,
            )

    async def _load_input(self, job: ClaimedSchematicJob, key: str) -> bytes:
        payload = await self._artifacts.get(key, max_bytes=self._config.max_job_artifact_bytes)
        if payload is None:
            msg = "A schematic job input artifact is missing."
            raise InfrastructureError(msg, resource="schematic", context={"job_id": job.id, "object_key": key})
        return payload

    async def _execute(
        self,
        job: ClaimedSchematicJob,
        inputs: Sequence[bytes],
    ) -> tuple[Mapping[str, Any], bytes | None]:
        params = job.params
        operation = wire.validate_durable_request_payloads(job.operation, inputs)
        if operation == "capabilities":
            return {"capabilities": wire.encode_capabilities(await self._analyzer.capabilities())}, None
        if operation == "analyze":
            limits, with_lattice, source_format, _ = wire.decode_analyze_params(params)
            analysis = await self._analyzer.analyze(
                inputs[0],
                limits=limits,
                with_lattice=with_lattice,
                source_format=source_format,
            )
            return {"analysis": wire.encode_analysis(analysis)}, None
        if operation == "convert":
            target, data_version = wire.decode_convert_params(params)
            converted, losses = await self._analyzer.convert(
                inputs[0],
                target=target,
                data_version=data_version,
            )
            return {"losses": wire.encode_losses(losses)}, converted
        if operation == "compare":
            comparison = await self._analyzer.compare(
                inputs[0],
                inputs[1],
                preset=wire.decode_compare_params(params),
                timeout_seconds=wire.decode_optional_timeout(params.get("timeout_seconds")),
            )
            return {"comparison": wire.encode_comparison(comparison)}, None
        if operation == "render":
            pack_metadata = params.get("resource_pack")
            expected_inputs = 2 if pack_metadata is not None else 1
            if len(inputs) != expected_inputs:
                msg = "Durable render resource-pack metadata does not match its staged inputs."
                raise InvalidSchematicError(msg)
            pack = wire.decode_resource_pack(pack_metadata, inputs[1]) if pack_metadata is not None else None
            rendered = await self._analyzer.render(
                inputs[0],
                request=wire.decode_render_request(params.get("request")),
                resource_pack=pack,
            )
            return {}, rendered
        if operation == "render_video":
            if not isinstance(self._analyzer, SchematicVideoRenderer):
                raise SchematicSupportUnavailableError
            if len(inputs) != 2:
                msg = "Video rendering requires a staged resource pack."
                raise InvalidSchematicError(msg)
            rendered = await self._analyzer.render_video(
                inputs[0],
                request=wire.decode_video_request(params.get("request")),
                resource_pack=wire.decode_resource_pack(params.get("resource_pack"), inputs[1]),
            )
            return {}, rendered
        if operation == "detect_door":
            door = await self._analyzer.detect_door(
                inputs[0],
                source_format=SchematicFormat(params["source_format"]),
                control=wire.decode_control(params.get("control")),
            )
            return {"door": wire.encode_door(door)}, None
        if operation == "detect_flight":
            flight = await self._analyzer.detect_flight(
                inputs[0],
                source_format=SchematicFormat(params["source_format"]),
                launches=wire.decode_launches(params.get("launches", [])),
            )
            return {"flight": wire.encode_flight(flight)}, None
        if operation == "autostack":
            lattice, counts = wire.decode_autostack_params(params)
            output = await self._analyzer.autostack(
                inputs[0],
                lattice=lattice,
                counts=counts,
            )
            return {}, output
        msg = f"Unsupported schematic job operation {operation}."
        raise InvalidSchematicError(msg)


def _classify_error(error: Exception) -> tuple[SchematicJobErrorKind, Mapping[str, Any], bool]:
    """Return the stored error kind, context, and whether retries must stop.

    Known application errors are terminal, including native timeouts and crashes. Database outages
    and unexpected exceptions remain retryable within the queue's configured attempt limit.
    """
    context = dict(error.context) if isinstance(error, SquidError) else {}
    if isinstance(error, SchematicTooLargeError):
        return "too_large", context, True
    if isinstance(error, AmbiguousSimulationInputError):
        return "ambiguous_simulation_input", wire.encode_simulation_input_error(error), True
    if isinstance(error, InvalidSchematicError):
        return "invalid", context, True
    if isinstance(error, SchematicSupportUnavailableError):
        return "unavailable", context, True
    if isinstance(error, SchematicTimeoutError):
        return "timeout", context, True
    if isinstance(error, SchematicWorkerCrashedError):
        return "crashed", context, True
    if isinstance(error, SquidError) and not isinstance(error, DatabaseUnavailableError):
        return "internal", context, True
    return "internal", context, False


def _job_failure(
    operation: SchematicJobOperation,
    timeout_seconds: float,
    snapshot: SchematicJobSnapshot,
) -> Exception:
    context = snapshot.error_context
    if snapshot.error_kind == "too_large":
        return SchematicTooLargeError(
            actual=int(context.get("actual", 0)),
            limit=int(context.get("limit", 0)),
            measure=str(context.get("measure", "size")),
        )
    # Older workers stored this subclass under its generic base kind, but retained both
    # coordinate fields. Recover those rows without changing ordinary invalid schematics.
    if snapshot.error_kind == "ambiguous_simulation_input" or (
        snapshot.error_kind == "invalid" and "input_candidates" in context and "rejected" in context
    ):
        return wire.decode_simulation_input_error(context).with_context(
            context={"job_id": snapshot.id, "operation": operation}
        )
    if snapshot.error_kind == "invalid":
        return InvalidSchematicError(snapshot.last_error, context={**context, "job_id": snapshot.id})
    if snapshot.error_kind == "unavailable":
        return SchematicSupportUnavailableError(snapshot.last_error, context={"job_id": snapshot.id})
    if snapshot.error_kind == "timeout":
        return SchematicTimeoutError(operation=operation, timeout_seconds=timeout_seconds)
    if snapshot.error_kind == "crashed":
        exit_code = context.get("exit_code")
        return SchematicWorkerCrashedError(
            operation=operation,
            exit_code=int(exit_code) if exit_code is not None else None,
        )
    return InfrastructureError(
        snapshot.last_error or "The schematic worker failed.",
        resource="schematic",
        context={**context, "job_id": snapshot.id, "operation": operation},
    )
