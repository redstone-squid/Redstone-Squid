"""Recovery reuses retained inference input and stable candidates."""

from copy import deepcopy
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import cast, override
from uuid import UUID, uuid4

import pytest

from squid.core.actors import ActingContext, UserActor
from squid.core.artifacts.infrastructure import LocalArtifactStore
from squid.core.builds.application.inference import (
    BuildInferenceInput,
    BuildInferenceService,
    InferredSpec,
    InlineImage,
)
from squid.core.builds.domain import BuildSpec, DoorSpec
from squid.core.errors import AuthorizationError, ConflictError, JSONValue
from squid.core.permissions.application.ports import PermissionRepository
from squid.core.submissions.application.inference_runs import (
    InferenceCandidate,
    InferenceClaim,
    InferenceRunRepository,
    SubmissionInferenceRuns,
    candidate_id,
)
from squid.core.submissions.infrastructure.inference_codec import PydanticInferenceRunCodec
from squid_ui.ext.discord.testing import AsyncCallRecorder, CallRecord
from tests.support.unit_of_work import PublishingFakeUnitOfWork


@dataclass
class RetainedRun:
    """One inference run, keeping inputs across failed and completed claims."""

    id: UUID = field(default_factory=uuid4)
    owner: int = 7
    inputs: dict[str, JSONValue] | None = None
    token: UUID | None = None
    completed: bool = False
    candidates: tuple[InferenceCandidate, ...] = ()

    async def begin(self, run_id: UUID, owner: int, inputs: dict[str, JSONValue], *, capacity: int) -> InferenceClaim:
        assert (run_id, owner) == (self.id, self.owner)
        assert capacity > 0
        assert self.inputs is None or self.inputs == inputs, "a retry must retain exactly the original inputs"
        self.inputs = deepcopy(inputs)
        if self.completed:
            return InferenceClaim(None, self.candidates)
        assert self.token is None, "the failed claim must be released before retrying"
        self.token = uuid4()
        return InferenceClaim(self.token)

    async def complete(
        self, run_id: UUID, token: UUID, inferred: tuple[InferredSpec, ...]
    ) -> tuple[InferenceCandidate, ...]:
        assert (run_id, token) == (self.id, self.token)
        self.candidates = tuple(
            InferenceCandidate(candidate_id(run_id, index), run_id, self.owner, item.spec, item.source_messages)
            for index, item in enumerate(inferred)
        )
        self.completed, self.token = True, None
        return self.candidates

    async def fail(self, run_id: UUID, token: UUID) -> None:
        assert (run_id, token) == (self.id, self.token)
        self.token = None

    async def retained(self, run_id: UUID) -> tuple[int, dict[str, JSONValue], bool, tuple[InferenceCandidate, ...]]:
        assert run_id == self.id
        assert self.inputs is not None
        return self.owner, deepcopy(self.inputs), self.completed, self.candidates


class RecoveringInference(BuildInferenceService):
    def __init__(self) -> None:
        self.infer_calls: AsyncCallRecorder = AsyncCallRecorder(callback=self._infer)

    @override
    async def infer(
        self,
        source: BuildInferenceInput,
        *,
        model: str,
        reasoning_effort: str | None = None,
        context: ActingContext,
    ) -> list[InferredSpec]:
        return await self.infer_calls(source, model=model, reasoning_effort=reasoning_effort)

    async def _infer(
        self, source: BuildInferenceInput, *, model: str, reasoning_effort: str | None = None
    ) -> list[InferredSpec]:
        if self.infer_calls.await_count == 1:
            raise RuntimeError("model unavailable")
        return [InferredSpec(BuildSpec(details=DoorSpec(door_dimensions=(3, None, None))), ())]


@dataclass
class Recovery:
    service: SubmissionInferenceRuns
    repository: RetainedRun
    artifacts: LocalArtifactStore
    inference: RecoveringInference
    bundle: BuildInferenceInput

    @property
    def image_key(self) -> str:
        return f"submission-inference/{self.repository.id}/0"

    async def resume(self, *, account_id: int = 7) -> tuple[InferenceCandidate, ...] | None:
        return await self.service.resume(
            self.repository.id, context=ActingContext.for_actor(UserActor(account_id=account_id))
        )


@pytest.fixture
async def recovery(tmp_path: Path) -> Recovery:
    """Retain the inputs from an initial model failure, then return one candidate on the next call."""
    repository = RetainedRun()
    artifacts = LocalArtifactStore(tmp_path)
    inference = RecoveringInference()
    bundle = BuildInferenceInput.from_single_message(
        author_name="owner",
        content="original facts",
        message_id=1,
        author_id=2,
        channel_id=3,
        server_id=4,
        images=(InlineImage(b"private image", "image/png", 1, "attachment"),),
    )
    service = SubmissionInferenceRuns(
        inference, artifacts, PydanticInferenceRunCodec(), uow_factory=partial(InferenceScope, repository)
    )
    with pytest.raises(RuntimeError, match="model unavailable"):
        await service.infer(
            repository.id,
            repository.owner,
            bundle,
            model="original-model",
            reasoning_effort="low",
            context=ActingContext.direct(UserActor(account_id=repository.owner)),
        )
    assert not repository.completed
    assert repository.token is None
    return Recovery(service, repository, artifacts, inference, bundle)


async def test_retry_recovers_original_inputs_and_replays_candidates_without_private_images(recovery: Recovery) -> None:
    candidates = await recovery.resume()

    assert candidates is not None
    assert len(candidates) == 1
    assert isinstance(candidates[0].spec.details, DoorSpec)
    assert candidates[0].spec.details.door_dimensions == (3, None, None)
    assert candidates[0].owner_account_id == recovery.repository.owner
    assert candidates[0].run_id == recovery.repository.id
    expected = CallRecord((recovery.bundle,), {"model": "original-model", "reasoning_effort": "low"})
    assert recovery.inference.infer_calls.await_args_list == [expected, expected]

    await recovery.artifacts.delete(recovery.image_key)
    assert await recovery.resume() == candidates
    assert recovery.inference.infer_calls.await_count == 2
    with pytest.raises(AuthorizationError):
        await recovery.resume(account_id=8)


async def test_failed_run_checks_owner_and_image_integrity_before_invoking_model(recovery: Recovery) -> None:
    await recovery.artifacts.put(recovery.image_key, b"changed image", content_type="image/png")

    with pytest.raises(AuthorizationError):
        await recovery.resume(account_id=8)
    with pytest.raises(ConflictError, match="retained inference image is unavailable"):
        await recovery.resume()
    assert recovery.inference.infer_calls.await_count == 1
    assert not recovery.repository.completed
    assert recovery.repository.token is None

    image = recovery.bundle.images[0]
    await recovery.artifacts.put(recovery.image_key, image.data, content_type=image.content_type)
    assert await recovery.resume()
    assert recovery.repository.completed


class InferenceScope(PublishingFakeUnitOfWork[RetainedRun]):
    @property
    def inference_runs(self) -> InferenceRunRepository:
        return cast(InferenceRunRepository, self.state)

    @property
    def permissions(self) -> PermissionRepository:
        raise AssertionError("Inference recovery tests use owner authority.")
