"""Inference intake delegates to persisted drafts without direct build writes."""

from dataclasses import dataclass, replace
from typing import Any, Literal, cast, override
from uuid import UUID, uuid4

import discord
import pytest
from whenever import Instant

from squid.bot.submission import ingestion
from squid.core.actors import Actor, UserActor
from squid.core.builds.application.inference import BuildInferenceInput
from squid.core.builds.domain import BuildCategory, BuildSpec
from squid.core.builds.form import SubmissionOrigin
from squid.core.submissions.application.drafts import StoredDraft
from squid.core.submissions.application.finalization import (
    DraftPreparationSnapshot,
    FinalizationJobSnapshot,
    SubmissionFinalizationService,
)
from squid.core.submissions.application.inference_runs import InferenceCandidate, SubmissionInferenceRuns
from squid.core.submissions.domain import (
    DraftSnapshot,
    DraftStatus,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)
from squid.core.submissions.domain.build_edit import EditFileSelection
from squid.core.submissions.domain.finalization import FinalizationJobStatus
from squid.core.submissions.domain.source_files import SubmissionSourceFile
from squid.core.submissions.errors import DraftCapacityExceededError
from squid.runtime import BotApplication
from squid_ui.ext.discord.testing import AsyncCallRecorder, MessageHarness
from tests.support.acting import ActorBound, bind_actor
from tests.support.services import bot_application


class InferenceRecorder(ActorBound, SubmissionInferenceRuns):
    def __init__(self) -> None:
        self.infer_calls: AsyncCallRecorder = AsyncCallRecorder()
        self.resume_calls: AsyncCallRecorder = AsyncCallRecorder()

    @override
    async def infer(
        self,
        run_id: UUID,
        owner: int,
        bundle: BuildInferenceInput,
        *,
        model: str,
        reasoning_effort: str | None = None,
        source_files: tuple[SubmissionSourceFile, ...] = (),
        purpose: Literal["submission", "recalculation"] = "submission",
    ) -> tuple[InferenceCandidate, ...]:
        return await self.infer_calls(
            run_id,
            owner,
            bundle,
            model=model,
            reasoning_effort=reasoning_effort,
            source_files=source_files,
            purpose=purpose,
        )

    @override
    async def resume(self, run_id: UUID) -> tuple[InferenceCandidate, ...] | None:
        actor = self.acting_actor()
        return await self.resume_calls(run_id, actor)


class FinalizationRecorder(ActorBound, SubmissionFinalizationService):
    def __init__(self) -> None:
        self.submit_calls: AsyncCallRecorder = AsyncCallRecorder()

    @override
    async def submit(
        self,
        draft_id: UUID,
        *,
        locale: str | None,
        now: Instant | None = None,
        comment: str | None = None,
        files: EditFileSelection | None = None,
    ) -> FinalizationJobSnapshot:
        actor = self.acting_actor()
        await self.submit_calls(draft_id, actor, locale=locale)
        return FinalizationJobSnapshot(uuid4(), draft_id, 1, FinalizationJobStatus.PENDING, 0, now or Instant.now())


@dataclass(frozen=True, slots=True)
class Harness:
    """Checked services recording inference and finalization, plus ingestion helper boundaries."""

    application: BotApplication
    inference: InferenceRecorder
    finalization: FinalizationRecorder
    materialize: AsyncCallRecorder
    download: AsyncCallRecorder

    def application_for(self, actor: Actor) -> BotApplication:
        """Open the application for `actor`, as the bot does."""
        bind_actor(self.application, actor)
        return self.application


def setup(
    monkeypatch: pytest.MonkeyPatch,
    candidates: tuple[InferenceCandidate, ...],
    *,
    revision: int = 1,
    status: DraftStatus = DraftStatus.EDITING,
    issues: tuple[SubmissionAttentionIssue, ...] = (),
) -> Harness:
    now = Instant.now()
    draft = StoredDraft(
        DraftSnapshot(uuid4(), 7, "build_submission.v1", 1, "door", revision=revision, status=status),
        SubmissionOrigin.DISCORD,
        now,
        now,
        now.add(days=7, days_assumed_24h_ok=True),
        preparation_issues=issues,
    )
    materialize = AsyncCallRecorder(result=draft)
    download = AsyncCallRecorder()
    monkeypatch.setattr(ingestion, "assemble_bundle", AsyncCallRecorder(result="input"))
    monkeypatch.setattr(ingestion, "get_or_create_discord_account_id", AsyncCallRecorder(result=7))
    monkeypatch.setattr(ingestion, "materialize_candidate", materialize)
    monkeypatch.setattr(ingestion, "receive_retained_file", download)
    inference = InferenceRecorder()
    inference.infer_calls.return_value = candidates
    inference.resume_calls.return_value = None
    finalization = FinalizationRecorder()
    # Accounts, drafts and forms only pass through to the patched helpers above, so they stay unconfigured.
    application = bot_application(submission_inference=inference, submission_finalization=finalization)
    return Harness(application, inference, finalization, materialize, download)


@dataclass(frozen=True)
class Attachment:
    id: int = 20
    filename: str = "image.png"
    content_type: str = "image/png"
    url: str = "https://cdn.discordapp.com/attachments/source.png"
    size: int = 4


def message(*, files: bool = False) -> discord.Message:
    source = MessageHarness(message_id=10).source
    source.author = discord.Object(42)
    source.attachments = []
    if files:
        source.attachments.append(Attachment())
    return cast(discord.Message, source)


def candidate() -> InferenceCandidate:
    return InferenceCandidate(uuid4(), uuid4(), 7, BuildSpec().with_category(BuildCategory.DOOR), ())


async def test_complete_candidate_uses_shared_finalization(monkeypatch: pytest.MonkeyPatch) -> None:
    item = candidate()
    h = setup(monkeypatch, (item,))
    await ingestion.ingest_message_bundle([message()], [], h.application_for, model="test")
    h.materialize.assert_awaited_once()
    h.finalization.submit_calls.assert_awaited_once_with(
        item.id, UserActor(account_id=7, discord_user_id=42, guild_id=7), locale=None
    )


async def test_unknown_category_is_retained_without_inventing_a_door(monkeypatch: pytest.MonkeyPatch) -> None:
    item = replace(candidate(), spec=BuildSpec())
    h = setup(monkeypatch, (item,))
    await ingestion.ingest_message_bundle([message()], [], h.application_for, model="test")
    h.materialize.assert_not_awaited()
    h.finalization.submit_calls.assert_not_awaited()


async def test_ambiguous_files_wait_for_explicit_assignment(monkeypatch: pytest.MonkeyPatch) -> None:
    source = SubmissionSourceFile(uuid4(), "image.png", "image/png", "https://cdn.discordapp.com/source.png", 4)
    h = setup(monkeypatch, (replace(candidate(), source_files=(source,)), replace(candidate(), source_files=(source,))))
    await ingestion.ingest_message_bundle([message(files=True)], [], h.application_for, model="test")
    assert h.materialize.await_count == 2
    h.download.assert_not_awaited()
    assert len(h.inference.infer_calls.await_args.kwargs["source_files"]) == 1
    assert h.inference.infer_calls.await_args.kwargs["source_files"][0].source_message_id == 10


async def test_each_candidate_receives_only_its_unshared_files(monkeypatch: pytest.MonkeyPatch) -> None:
    shared = SubmissionSourceFile(uuid4(), "shared.png", "image/png", "https://cdn.discordapp.com/shared.png", 4)
    own = replace(shared, id=uuid4(), filename="own.png")
    first = replace(candidate(), source_files=(shared, own))
    second = replace(candidate(), source_files=(shared,))
    h = setup(monkeypatch, (first, second))

    await ingestion.admit_candidates(h.application_for(UserActor(account_id=7)), (first, second))

    h.download.assert_awaited_once_with(h.application, first.id, own.id)
    assert h.finalization.submit_calls.await_count == 2


async def test_unknown_category_still_keeps_shared_files_unassigned(monkeypatch: pytest.MonkeyPatch) -> None:
    source = SubmissionSourceFile(uuid4(), "image.png", "image/png", "https://cdn.discordapp.com/source.png", 4)
    known = replace(candidate(), source_files=(source,))
    unknown = replace(candidate(), spec=BuildSpec(), source_files=(source,))
    h = setup(monkeypatch, (known, unknown))

    await ingestion.admit_candidates(h.application_for(UserActor(account_id=7)), (known, unknown))

    h.download.assert_not_awaited()
    h.finalization.submit_calls.assert_awaited_once()


async def test_download_failure_reaches_preparation_as_a_retained_requirement(monkeypatch: pytest.MonkeyPatch) -> None:
    source = SubmissionSourceFile(uuid4(), "image.png", "image/png", "https://cdn.discordapp.com/source.png", 4)
    item = replace(candidate(), source_files=(source,))
    h = setup(monkeypatch, (item,))
    h.download.side_effect = OSError("unavailable")
    await ingestion.ingest_message_bundle([message(files=True)], [], h.application_for, model="test")
    h.finalization.submit_calls.assert_awaited_once()


async def test_redelivery_does_not_submit_a_corrected_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    h = setup(monkeypatch, (candidate(),), revision=2)
    await ingestion.ingest_message_bundle([message()], [], h.application_for, model="test")
    h.download.assert_not_awaited()
    h.finalization.submit_calls.assert_not_awaited()


async def test_capacity_failure_stops_admission_instead_of_reporting_success(monkeypatch: pytest.MonkeyPatch) -> None:
    item = candidate()
    h = setup(monkeypatch, (item,))
    h.materialize.side_effect = DraftCapacityExceededError(1000)

    with pytest.raises(DraftCapacityExceededError):
        await ingestion.admit_candidates(h.application_for(UserActor(account_id=7)), (item,))

    h.finalization.submit_calls.assert_not_awaited()


async def test_replayed_delivery_uses_retained_candidates_without_reading_changed_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = candidate()
    h = setup(monkeypatch, (item,), revision=2)
    h.inference.resume_calls.return_value = (item,)
    await ingestion.ingest_message_bundle([message(files=True)], [], h.application_for, model="changed-model")
    cast(Any, ingestion.assemble_bundle).assert_not_awaited()
    h.inference.infer_calls.assert_not_awaited()


async def test_staff_retry_is_attributed_to_the_staff_actor(monkeypatch: pytest.MonkeyPatch) -> None:
    item = candidate()
    h = setup(monkeypatch, (item,))
    actor = UserActor(account_id=19)

    await ingestion.admit_candidates(h.application_for(actor), (item,))

    h.finalization.submit_calls.assert_awaited_once_with(item.id, actor, locale=None)


async def test_explicit_retry_resubmits_a_dead_job_without_another_model_call(monkeypatch: pytest.MonkeyPatch) -> None:
    item = candidate()
    h = setup(
        monkeypatch,
        (item,),
        status=DraftStatus.NEEDS_ATTENTION,
        issues=(SubmissionAttentionIssue("submission", SubmissionAttentionReason.RETRY_EXHAUSTED),),
    )
    h.inference.resume_calls.return_value = (item,)

    await ingestion.ingest_message_bundle([message()], [], h.application_for, model="test", retry_failed=True)

    h.inference.infer_calls.assert_not_awaited()
    cast(Any, ingestion.assemble_bundle).assert_not_awaited()
    h.finalization.submit_calls.assert_awaited_once_with(
        item.id, UserActor(account_id=7, discord_user_id=42, guild_id=7), locale=None
    )


@pytest.mark.parametrize(
    ("retry_failed", "revision", "reason"),
    [
        (False, 1, SubmissionAttentionReason.RETRY_EXHAUSTED),
        (True, 2, SubmissionAttentionReason.RETRY_EXHAUSTED),
        (True, 1, SubmissionAttentionReason.REQUIRED),
    ],
)
async def test_retry_preserves_edits_and_missing_facts(
    monkeypatch: pytest.MonkeyPatch,
    retry_failed: bool,
    revision: int,
    reason: SubmissionAttentionReason,
) -> None:
    item = candidate()
    h = setup(
        monkeypatch,
        (item,),
        revision=revision,
        status=DraftStatus.NEEDS_ATTENTION,
        issues=(SubmissionAttentionIssue("submission", reason),),
    )

    await ingestion.admit_candidates(h.application_for(UserActor(account_id=7)), (item,), retry_failed=retry_failed)

    h.finalization.submit_calls.assert_not_awaited()


async def test_missing_facts_are_reported_in_intake_logs(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    item = candidate()
    h = setup(monkeypatch, (item,))
    issue = SubmissionAttentionIssue("opening_width", SubmissionAttentionReason.REQUIRED)
    monkeypatch.setattr(
        h.application.submission_finalization,
        "submit",
        AsyncCallRecorder(
            result=DraftPreparationSnapshot(item.id, 1, (issue,)),
        ),
    )

    await ingestion.admit_candidates(h.application_for(UserActor(account_id=7)), (item,))

    assert str(item.id) in caplog.text
    assert "needs attention: opening_width: required" in caplog.text


async def test_retry_resubmits_ingested_drafts_blocked_on_old_metadata_requirements(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = candidate()
    h = setup(
        monkeypatch,
        (item,),
        status=DraftStatus.NEEDS_ATTENTION,
        issues=(SubmissionAttentionIssue("opening_width", SubmissionAttentionReason.REQUIRED),),
    )
    stored = h.materialize.return_value
    h.materialize.return_value = replace(stored, inferred=True, inference_run_id=item.run_id)

    await ingestion.admit_candidates(h.application_for(UserActor(account_id=7)), (item,), retry_failed=True)

    h.finalization.submit_calls.assert_awaited_once_with(item.id, UserActor(account_id=7), locale=None)
