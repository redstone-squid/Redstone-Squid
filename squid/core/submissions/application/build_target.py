"""Adapter from normalized synchronized submissions to the build aggregate."""

from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import Protocol, Self
from uuid import UUID

from squid.core.builds.domain import (
    BuildSpec,
    BuildStatus,
    RestrictionField,
    ShowcaseTag,
    UnresolvedTags,
    read_showcase_tags,
)
from squid.core.builds.domain.compatibility import BuildEditions, CompatibilityChoice
from squid.core.builds.domain.tags import IMPLICIT_RESTRICTION_KEYS, RESTRICTION_FIELD_BY_TYPE
from squid.core.builds.errors import InvalidBuildError
from squid.core.builds.form.binding import spec_from_answers
from squid.core.builds.models import Build
from squid.core.errors import InvalidStateError, JSONValue, ValidationError
from squid.core.submissions.domain.finalization import (
    BuildSubmissionRejected,
    NormalizedSubmission,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
    SubmissionCategory,
)
from squid.core.tags.domain import TagModerationStatus, TagSemanticKind, coerce_assignment_value
from squid.core.tags.models import TagAssignment, TagDefinition
from squid.core.versions.domain import ReleaseCatalogue, VersionEntry
from squid.core.versions.errors import InvalidVersionError


class SubmissionBuildCommands(Protocol):
    """The build command needed by synchronized finalization."""

    async def get_by_source_submission_draft_id(self, draft_id: UUID) -> Build | None: ...

    async def prepare_for_account(
        self,
        build: Build,
        *,
        submitter_account_id: int,
        source_submission_draft_id: UUID,
        display_name: str | None,
        ai_generated: bool,
    ) -> Build: ...


class ApprovedSubmissionTags(Protocol):
    """Read the currently approved definitions behind stable form option keys."""

    async def public_definitions(self) -> Sequence[TagDefinition]: ...


class CanonicalSubmissionVersions(Protocol):
    """Read the canonical versions that compatibility claims resolve against."""

    async def list_all(self) -> Sequence[VersionEntry]: ...


class SubmissionBuildPreparation:
    """Translate a prepared submission into a build for the finalization executor.

    Resolve form option keys against current approved tags and canonical Minecraft
    versions, then construct the category-specific Build. The source draft ID
    also identifies an already-created build on retry. BuildSubmissionExecutor
    performs the later transaction that saves a new build and its result.
    """

    def __init__(
        self, builds: SubmissionBuildCommands, tags: ApprovedSubmissionTags, versions: CanonicalSubmissionVersions
    ) -> None:
        self._builds = builds
        self._tags = tags
        self._versions = versions

    async def prepare(self, submission: NormalizedSubmission) -> Build | BuildSubmissionRejected:
        """Resolve a candidate without saving it, or return an existing matching source build."""
        existing = await self._builds.get_by_source_submission_draft_id(submission.source_draft_id)
        if existing is not None:
            if existing.submitter_account_id != submission.owner_account_id or existing.sponsor != submission.sponsor:
                return _target_rejected()
            return existing
        if submission.spec.versions:
            rejection = await self._validate_source_version(submission.spec.versions[0])
            if rejection is not None:
                return rejection
        resolved = await self._resolve_tags(submission)
        if isinstance(resolved, BuildSubmissionRejected):
            return resolved
        build = _to_build(submission, *resolved)
        declaration = submission.spec.compatibility
        if declaration is None:
            return BuildSubmissionRejected(
                (SubmissionAttentionIssue("compatibility", SubmissionAttentionReason.REQUIRED),)
            )
        if submission.tested_server:
            selected = CompatibilityChoice.parse(submission.tested_server)
            if selected.server_key is None or selected.version.split(" ", 1)[0] not in {
                entry.edition for entry in declaration.editions
            }:
                return BuildSubmissionRejected(
                    (SubmissionAttentionIssue("tested_server", SubmissionAttentionReason.INCOMPATIBLE_EDITION),)
                )
            build.compatibility_attestation = selected
        try:
            build.versions = list(declaration.resolve(entry.version for entry in await self._versions.list_all()))
        except InvalidVersionError:
            return BuildSubmissionRejected(
                (SubmissionAttentionIssue("compatibility", SubmissionAttentionReason.UNKNOWN_OPTION),)
            )
        try:
            return await self._builds.prepare_for_account(
                build,
                submitter_account_id=submission.owner_account_id,
                source_submission_draft_id=submission.source_draft_id,
                display_name=submission.spec.display_name,
                ai_generated=submission.ai_generated,
            )
        except InvalidBuildError, InvalidStateError:
            return _target_rejected()

    async def _validate_source_version(self, source_version: str) -> BuildSubmissionRejected | None:
        canonical_versions = {str(version) for version in await self._versions.list_all()}
        if source_version not in canonical_versions:
            return BuildSubmissionRejected(
                (SubmissionAttentionIssue("source_version", SubmissionAttentionReason.UNKNOWN_OPTION),)
            )
        return None

    async def _resolve_tags(
        self, submission: NormalizedSubmission
    ) -> tuple[Mapping[str, TagDefinition], list[TagAssignment]] | BuildSubmissionRejected:
        """Look up the submitted option keys and parse showcase tag values.

        Returns the definitions by key and the showcase tag assignments, or the field issues:
        `unknown_option` for a key that names no approved tag of the field's kind and category, and
        `wrong_type` for a showcase value its tag cannot take, including a missing one.
        """
        definitions = {
            definition.stable_key: definition
            for definition in await self._tags.public_definitions()
            if definition.moderation_status is TagModerationStatus.APPROVED
        }
        compatibility = submission.spec.compatibility
        editions = (
            BuildEditions(entry.edition for entry in compatibility.editions)
            if compatibility is not None
            else BuildEditions()
        )
        requested: dict[str, tuple[tuple[str, ...], TagSemanticKind]] = {
            "restrictions": (submission.tags.restriction_keys, TagSemanticKind.RESTRICTION),
            **{
                field: (
                    tuple(tag.key for tag in submission.tags.showcase_tags if (tag.value is not None) == measured),
                    TagSemanticKind.SHOWCASE,
                )
                for field, measured in (("community_tags", False), ("measurements", True))
            },
            "patterns": (submission.tags.pattern_keys, TagSemanticKind.PATTERN),
        }

        issues: list[SubmissionAttentionIssue] = []
        selected: dict[str, TagDefinition] = {}
        for field_id, (keys, expected_kind) in requested.items():
            invalid = False
            for key in keys:
                if expected_kind is TagSemanticKind.RESTRICTION and key in IMPLICIT_RESTRICTION_KEYS:
                    continue
                definition = definitions.get(key)
                if definition is None or definition.semantic_kind is not expected_kind:
                    invalid = True
                    continue
                if submission.spec.category not in definition.applies_to:
                    invalid = True
                    continue
                if not editions.allows(definition.edition):
                    issue = SubmissionAttentionIssue(field_id, SubmissionAttentionReason.INCOMPATIBLE_EDITION)
                    if issue not in issues:
                        issues.append(issue)
                    continue
                if expected_kind is TagSemanticKind.RESTRICTION and (
                    definition.restriction_type not in RESTRICTION_FIELD_BY_TYPE
                ):
                    invalid = True
                    continue
                selected[key] = definition
            if invalid:
                issues.append(SubmissionAttentionIssue(field_id, SubmissionAttentionReason.UNKNOWN_OPTION))
        showcase: list[TagAssignment] = []
        for tag in submission.tags.showcase_tags:
            if (definition := selected.get(tag.key)) is None:
                continue
            try:
                showcase.append(
                    TagAssignment(
                        definition,
                        coerce_assignment_value(definition.display_name, definition.value_type, tag.value),
                        origin="submitted",
                    )
                )
            except ValidationError:
                issues.append(SubmissionAttentionIssue("measurements", SubmissionAttentionReason.WRONG_TYPE))
        if submission.spec.display_name is not None and len(submission.spec.display_name) > 120:
            issues.append(SubmissionAttentionIssue("display_name", SubmissionAttentionReason.TOO_LONG))
        if issues:
            return BuildSubmissionRejected(tuple(dict.fromkeys(issues)))
        return selected, showcase


@dataclass(frozen=True, slots=True)
class ResolvedTags:
    """Restriction and pattern names behind approved option keys, and their assignments.

    Keys without an approved definition of the right kind are skipped. Saving resolves the names
    again; the assignments let an unsaved build show the same title.
    """

    restrictions: dict[RestrictionField, tuple[str, ...]]
    patterns: tuple[str, ...]
    assignments: tuple[TagAssignment, ...]

    @classmethod
    def resolve(
        cls,
        restriction_keys: Sequence[str],
        pattern_keys: Sequence[str],
        definitions: Mapping[str, TagDefinition],
        showcase: Sequence[TagAssignment],
    ) -> Self:
        restrictions: dict[RestrictionField, list[str]] = {name: [] for name in RESTRICTION_FIELD_BY_TYPE.values()}
        patterns: list[str] = []
        assignments = list(showcase)
        for key in restriction_keys:
            definition = definitions.get(key)
            if definition is not None and definition.restriction_type in RESTRICTION_FIELD_BY_TYPE:
                restrictions[RESTRICTION_FIELD_BY_TYPE[definition.restriction_type]].append(definition.display_name)
                assignments.append(TagAssignment(definition))
        for key in pattern_keys:
            definition = definitions.get(key)
            if definition is not None and definition.semantic_kind is TagSemanticKind.PATTERN:
                patterns.append(definition.display_name)
                assignments.append(TagAssignment(definition))
        return cls({name: tuple(values) for name, values in restrictions.items()}, tuple(patterns), tuple(assignments))

    @classmethod
    def of_answers(cls, answers: Mapping[str, JSONValue], definitions: Mapping[str, TagDefinition]) -> Self:
        """The tags behind form answers, for a preview; answers may be incomplete."""
        return cls.resolve(
            _strings(answers.get("restrictions")),
            _strings(answers.get("patterns")),
            definitions,
            [
                *_preview_showcase(answers.get("community_tags"), definitions),
                *_preview_showcase(answers.get("measurements"), definitions),
            ],
        )

    def apply(self, spec: BuildSpec) -> BuildSpec:
        """`spec` with these restriction and pattern names; an extender's type is its first pattern."""
        if spec.extender is not None:
            spec = replace(
                spec, details=replace(spec.extender, extender_type=self.patterns[0] if self.patterns else None)
            )
        return replace(
            spec,
            patterns=self.patterns,
            wiring_placement_restrictions=self.restrictions["wiring_placement_restrictions"],
            animated_restrictions=self.restrictions["animated_restrictions"],
            component_restrictions=self.restrictions["component_restrictions"],
            miscellaneous_restrictions=self.restrictions["miscellaneous_restrictions"],
        )


def _to_build(
    submission: NormalizedSubmission, definitions: Mapping[str, TagDefinition], showcase: list[TagAssignment]
) -> Build:
    tags = ResolvedTags.resolve(submission.tags.restriction_keys, submission.tags.pattern_keys, definitions, showcase)
    spec = replace(
        submission.spec,
        unresolved=UnresolvedTags().add(
            restrictions=[
                *submission.tags.restriction_proposal_fields,
                *(("miscellaneous_restrictions", name) for name in submission.tags.restriction_proposals),
            ],
            patterns=submission.tags.pattern_proposals,
        ),
    )
    build = Build.from_spec(
        tags.apply(spec),
        sponsor=submission.sponsor,
        tags=tags.assignments,
        extra_info={"source_submission": _source_submission(submission)},
    )
    if submission.tags.new_community_tags:
        build.extra_info["new_community_tags"] = [tag.document() for tag in submission.tags.new_community_tags]
    return build


def _target_rejected() -> BuildSubmissionRejected:
    return BuildSubmissionRejected((SubmissionAttentionIssue("submission", SubmissionAttentionReason.TARGET_REJECTED),))


def _source_submission(submission: NormalizedSubmission) -> dict[str, JSONValue]:
    return {
        "source_draft_id": str(submission.source_draft_id),
        "owner_account_id": submission.owner_account_id,
        "origin": submission.origin.value,
        **({"export_version": submission.spec.versions[0]} if submission.spec.versions else {}),
        "schema_id": submission.schema_id,
        "schema_revision": submission.schema_revision,
        "sponsor_attribution": submission.sponsor_attribution,
        "source_installation_id": (
            str(submission.source_installation_id) if submission.source_installation_id is not None else None
        ),
        "sponsor": _sponsor_attribution(submission),
        "schematic_policy": {
            "visibility": submission.schematic_policy.visibility.value,
            "license": (
                submission.schematic_policy.license.value if submission.schematic_policy.license is not None else None
            ),
            "rights_attested": submission.schematic_policy.rights_attested,
        },
        "artifacts": {
            "normalized_media_upload_ids": [str(value) for value in submission.artifacts.normalized_media_upload_ids],
            "schematic_id": (
                str(submission.artifacts.schematic_id) if submission.artifacts.schematic_id is not None else None
            ),
        },
    }


def _sponsor_attribution(submission: NormalizedSubmission) -> dict[str, JSONValue] | None:
    if submission.sponsor is None:
        return None
    return {
        "installation_id": str(submission.sponsor.installation_id),
        "display_name": submission.sponsor.display_name,
        "address": submission.sponsor.address,
        "description": submission.sponsor.description,
        "website_url": submission.sponsor.website_url,
    }


def _strings(answer: JSONValue) -> list[str]:
    return [item for item in answer if isinstance(item, str)] if isinstance(answer, list) else []


def _preview_showcase(answer: JSONValue, definitions: Mapping[str, TagDefinition]) -> list[TagAssignment]:
    """Showcase tag assignments for a draft's answer, leaving out unknown keys and unusable values."""
    try:
        tags = read_showcase_tags(answer if answer is not None else [])
    except ValidationError:
        # Drafts pinned before form revision 9 answer with bare keys.
        keys = answer if isinstance(answer, list) else []
        tags = tuple(ShowcaseTag(key) for key in keys if isinstance(key, str) and key in definitions)
    assignments: list[TagAssignment] = []
    for tag in tags:
        definition = definitions.get(tag.key)
        if definition is None or definition.semantic_kind is not TagSemanticKind.SHOWCASE:
            continue
        with suppress(ValidationError):
            assignments.append(
                TagAssignment(
                    definition,
                    coerce_assignment_value(definition.display_name, definition.value_type, tag.value),
                    origin="submitted",
                )
            )
    return assignments


def preview_build(
    category: str,
    answers: Mapping[str, JSONValue],
    definitions: Mapping[str, TagDefinition],
    releases: ReleaseCatalogue,
    *,
    ai_generated: bool = False,
) -> Build:
    """Build an unsaved, pending build from a draft's answers, for showing its card before submission.

    Unlike _to_build, this accepts incomplete answers: missing values stay None, and option keys
    without an approved definition for the category are left out. The card matches the build that finalization
    will create, except for uploaded media and schematics, which only attach on finalization.

    Args:
        definitions: Approved tag definitions keyed by stable key, as public_definitions returns.
    """

    build_category = SubmissionCategory(category).build_category
    tags = ResolvedTags.of_answers(
        answers, {key: tag for key, tag in definitions.items() if build_category in tag.applies_to}
    )
    spec = replace(
        spec_from_answers(build_category, answers),
        unresolved=UnresolvedTags().add(
            restrictions=[
                ("miscellaneous_restrictions", name) for name in _strings(answers.get("restriction_proposals"))
            ],
            patterns=_strings(answers.get("pattern_proposals")),
        ),
    )
    spec = tags.apply(spec)
    if spec.compatibility is not None:
        spec = replace(spec, compatibility=spec.compatibility.with_default_release(releases))
    build = Build.from_spec(spec, tags=tags.assignments)
    build.release_catalogue = releases
    build.project_releases()
    build.ai_generated = ai_generated
    build.submission_status = BuildStatus.PENDING
    return build
