"""Resolve authoritative inputs before submission execution."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol
from uuid import UUID

from squid.core.builds.domain.models import SCHEMATIC_REQUIRED, BuildKind
from squid.core.builds.form import SubmissionOrigin
from squid.core.errors import InvalidStateError, JSONValue
from squid.core.i18n import tr
from squid.core.sponsors import PublicSponsor
from squid.core.submissions.application.drafts import (
    StoredDraft,
    ValidatedDraft,
)
from squid.core.submissions.application.forms import SubmissionFormService
from squid.core.submissions.domain.finalization import (
    NormalizedSubmission,
    SchematicArtifactState,
    SubmissionArtifactReadiness,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)
from squid.core.submissions.domain.normalization import normalize_submission

_STABLE_KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass(frozen=True, slots=True)
class PreparedSubmission:
    """A validated submission ready for durable finalization."""

    value: NormalizedSubmission


@dataclass(frozen=True, slots=True)
class PreparationRejected:
    """Issues the submitter must resolve before the draft can be queued."""

    issues: tuple[SubmissionAttentionIssue, ...]

    def __post_init__(self) -> None:
        if not self.issues:
            msg = tr(
                t"submissions-rejected-preparation-requirement "
                t"= rejected submission preparation requires at least one issue"
            )
            raise InvalidStateError(msg)


@dataclass(frozen=True, slots=True)
class PreparationWaiting:
    """Artifacts are unfinished; the stored submission request may resume automatically."""

    issues: tuple[SubmissionAttentionIssue, ...]


type PreparationResult = PreparedSubmission | PreparationRejected | PreparationWaiting


class DraftArtifactReadiness(Protocol):
    """Read backend-owned artifact state for one draft.

    Implementations must inspect every associated upload. They may expose media UUIDs
    only after normalization and a schematic UUID only after readiness validation; pending or
    rejected uploads must be represented by stable attention issues.
    """

    async def assess(self, draft_id: UUID) -> SubmissionArtifactReadiness: ...


class SubmissionSponsorResolver(Protocol):
    """Resolve only an installation's currently authorized public sponsor projection."""

    async def resolve(self, installation_id: UUID) -> PublicSponsor | None: ...


class SubmissionPreparation:
    """Combine validated answers with authoritative sponsor and attachment facts."""

    def __init__(
        self,
        artifacts: DraftArtifactReadiness,
        sponsors: SubmissionSponsorResolver | None = None,
        *,
        forms: SubmissionFormService | None = None,
    ) -> None:
        self._artifacts = artifacts
        self._sponsors = sponsors
        self._forms = forms

    async def prepare(self, validated: ValidatedDraft) -> PreparationResult:
        """Return a submission, a wait for processing, or issues requiring correction.

        Only unfinished media or schematic processing qualifies for an automatic
        retry. Mixed issues, including invalid tags or unavailable sponsors,
        require correction even if some files are still processing.
        """
        draft = validated.draft
        answers = validated.normalized_answers
        sponsor, sponsor_issues = await self._resolve_sponsor(draft, answers)
        assessment = await self._artifacts.assess(draft.snapshot.id)
        compatibility_issues = ()
        if answers.get("tested_server") and self._forms is not None:
            servers = await self._forms.options("compatibility_servers", draft.snapshot.category, locale=None)
            if not any(answers["tested_server"] == option.value for option in servers.options):
                compatibility_issues = (
                    SubmissionAttentionIssue("tested_server", SubmissionAttentionReason.UNKNOWN_OPTION),
                )
        issues = _unique_issues(
            (
                *_artifact_issues(draft, assessment),
                *_sharing_issues(answers, assessment),
                *_tags_issues(answers, draft.snapshot.category),
                *sponsor_issues,
                *compatibility_issues,
            )
        )
        if issues:
            if all(
                issue.reason
                in {SubmissionAttentionReason.MEDIA_PROCESSING, SubmissionAttentionReason.SCHEMATIC_PROCESSING}
                for issue in issues
            ):
                return PreparationWaiting(issues)
            return PreparationRejected(issues)
        submission = normalize_submission(
            draft.snapshot,
            answers,
            assessment,
            sponsor,
            origin=draft.origin,
            ai_generated=draft.ingested,
            source_installation_id=draft.source_installation_id,
        )
        spec = submission.spec
        if self._forms is not None and spec.version_spec is not None:
            # A build whose submitter names no release was built in the newest one.
            versions = await self._forms.options("approved_source_versions", draft.snapshot.category, locale=None)
            declaration = spec.version_spec.with_default_release(versions.releases, submission.source_version)
            submission = replace(submission, spec=replace(spec, version_spec=declaration))
        return PreparedSubmission(submission)

    async def _resolve_sponsor(
        self, draft: StoredDraft, answers: Mapping[str, JSONValue]
    ) -> tuple[PublicSponsor | None, tuple[SubmissionAttentionIssue, ...]]:
        requested = draft.origin is SubmissionOrigin.PAPER and answers.get("sponsor_attribution") is True
        if not requested:
            return None, ()
        if draft.source_installation_id is None or self._sponsors is None:
            return None, (_sponsor_unavailable(),)
        sponsor = await self._sponsors.resolve(draft.source_installation_id)
        if sponsor is None or sponsor.installation_id != draft.source_installation_id:
            return None, (_sponsor_unavailable(),)
        return sponsor, ()


def _artifact_issues(
    draft: StoredDraft,
    readiness: SubmissionArtifactReadiness,
) -> tuple[SubmissionAttentionIssue, ...]:
    issues = list(readiness.issues)
    match readiness.schematic_state:
        case SchematicArtifactState.ABSENT:
            from_world = draft.origin in {SubmissionOrigin.PAPER, SubmissionOrigin.FABRIC}
            if from_world or BuildKind(draft.snapshot.category) in SCHEMATIC_REQUIRED:
                issues.append(SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_REQUIRED))
        case SchematicArtifactState.PROCESSING:
            issues.append(SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_PROCESSING))
        case SchematicArtifactState.REJECTED:
            issues.append(SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_REJECTED))
        case SchematicArtifactState.READY:
            pass
    return _unique_issues(issues)


def _sharing_issues(
    answers: Mapping[str, JSONValue], readiness: SubmissionArtifactReadiness
) -> tuple[SubmissionAttentionIssue, ...]:
    """Catch a schematic attached after the answers were validated without one."""
    if readiness.schematic_state is SchematicArtifactState.READY and answers.get("schematic_visibility") is None:
        return (SubmissionAttentionIssue("schematic_visibility", SubmissionAttentionReason.REQUIRED),)
    return ()


def _tags_issues(
    answers: Mapping[str, JSONValue],
    category: str,
) -> tuple[SubmissionAttentionIssue, ...]:
    fields = ["restrictions", "showcase_tags", "community_tags", "measurements"]
    if category in {BuildKind.DOOR.value, BuildKind.EXTENDER.value}:
        fields.append("patterns")
    issues: list[SubmissionAttentionIssue] = []
    for field_id in fields:
        value = answers.get(field_id, ())
        if isinstance(value, Sequence) and not isinstance(value, str | bytes):
            # Showcase tags are `{"key": ..., "value": ...}` objects from form revision 9.
            keys = (item.get("key") if isinstance(item, dict) else item for item in value)
            values = [key for key in keys if isinstance(key, str)]
            if len(values) != len(set(values)) or any(_STABLE_KEY.fullmatch(item) is None for item in values):
                issues.append(SubmissionAttentionIssue(field_id, SubmissionAttentionReason.UNKNOWN_OPTION))
    measurements = answers.get("measurements")
    if isinstance(measurements, list) and any(
        isinstance(item, dict) and item.get("value") is None for item in measurements
    ):
        issues.append(SubmissionAttentionIssue("measurements", SubmissionAttentionReason.REQUIRED))
    return tuple(issues)


def _sponsor_unavailable() -> SubmissionAttentionIssue:
    return SubmissionAttentionIssue("sponsor_attribution", SubmissionAttentionReason.SPONSOR_UNAVAILABLE)


def _unique_issues(issues: Sequence[SubmissionAttentionIssue]) -> tuple[SubmissionAttentionIssue, ...]:
    return tuple(dict.fromkeys(issues))
