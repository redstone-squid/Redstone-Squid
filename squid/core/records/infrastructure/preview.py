"""Read revision-pinned candidate facts without saving or publishing a build."""

from collections.abc import Awaitable, Callable, Collection
from contextlib import suppress
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.application.edit_answers import BuildAnswers
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.queries import BuildQueries
from squid.core.builds.domain import BuildCategory, UnresolvedTags
from squid.core.builds.domain.compatibility import CompatibilityChoice
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.tags import RESTRICTION_FIELD_BY_TYPE
from squid.core.builds.errors import BuildNotFoundError
from squid.core.builds.form import COMPATIBILITY_ATTESTATION_REVISION, ChoiceOption
from squid.core.builds.history_models import BuildHistorySnapshot
from squid.core.builds.models import Build, Door, Entrance, Extender, Utility
from squid.core.errors import JSONValue
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.preview import BuildProposal, CandidateCache, PreviewInputs, RecordPreview, TitleKey
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.domain.categories import DoorShape, ExtenderShape, PatternShape
from squid.core.records.domain.models import RecordRelease
from squid.core.records.infrastructure.candidates import (
    PostgresRecordCandidateRepository,
    door_candidate,
    extender_candidate,
    pattern_candidate,
)
from squid.core.records.infrastructure.publication import PostgresRecordPublication
from squid.core.records.infrastructure.settings import PostgresRecordSettings
from squid.core.records.timeline_models import RecordCategory, TimelineTitle
from squid.core.submissions.application.build_target import preview_build
from squid.core.submissions.application.drafts import StoredDraft
from squid.core.submissions.application.reviews import SubmissionDetail
from squid.core.tags.domain import TagModerationStatus
from squid.core.tags.domain.official import Trait
from squid.core.tags.infrastructure.loading import definition_display_options
from squid.core.tags.models import TagAssignment, TagDefinition
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.errors import InvalidVersionError
from squid.core.versions.models import Version


class PostgresPreviewReader:
    def __init__(
        self,
        active_session: Callable[[], AsyncSession],
        settings: PostgresRecordSettings,
        publication: PostgresRecordPublication,
    ) -> None:
        self._active_session = active_session
        self._settings = settings
        self._publication = publication

    async def capture(
        self,
        subject: StoredDraft | SubmissionDetail | BuildProposal,
        resolve_versions: Callable[[str], Awaitable[list[str]]],
        cache: CandidateCache,
    ) -> RecordPreview | PreviewInputs:
        at = datetime.now(UTC)
        if isinstance(subject, BuildProposal):
            build_id, base = subject.build_id, subject.revision
            revision = base
        elif isinstance(subject, StoredDraft):
            revision = subject.snapshot.revision
            source = subject.edit_source
            build_id, base = (source.build_id, source.revision) if source else (0, None)
        else:
            build_id, base = subject.submission.build_id, subject.review_revision
            revision = base
        session = self._active_session()
        candidates = PostgresRecordCandidateRepository(self._active_session)
        await candidates.begin_computation()
        definitions = {
            d.id: d for d in await session.scalars(select(TagDefinition).options(*definition_display_options()))
        }
        approved = {
            d.stable_key: d
            for d in definitions.values()
            if d.moderation_status == TagModerationStatus.APPROVED and not d.withdrawn
        }
        catalogue = (await session.scalars(select(Version))).all()
        versions = {v.name: v.id for v in catalogue}
        # Project onto transient objects. No changes to tags or builds belong in this transaction.
        session.expunge_all()
        changes: dict[str, JSONValue] | None = None
        if isinstance(subject, StoredDraft) and subject.edit_source is None:
            build = preview_build(
                subject.snapshot.category, subject.snapshot.answers, approved, ai_generated=subject.ingested
            )
            # Current forms carry expansion in answers. Only older drafts store it separately.
            if isinstance(build, Door) and subject.door_expansion is not None:
                build.parameterization = subject.door_expansion
            if build is not None:
                if subject.snapshot.schema_revision >= COMPATIBILITY_ATTESTATION_REVISION:
                    choice = CompatibilityChoice.parse(build.version_spec) if build.version_spec else None
                    build.versions = [] if choice is None or choice.server_only else [choice.version]
                elif build.version_spec:
                    with suppress(ValueError, InvalidVersionError):
                        build.versions = await resolve_versions(build.version_spec)
        else:
            history = await session.scalar(
                select(BuildHistorySnapshot.snapshot)
                .where(BuildHistorySnapshot.build_id == build_id, BuildHistorySnapshot.build_revision == base)
                .order_by(BuildHistorySnapshot.id.desc())
                .limit(1)
            )
            if not history:
                return RecordPreview(revision, at, ("review_revision",), ())
            build = _historical_build(history, definitions)
            if build is not None:
                state = BuildState.of(build)
                if isinstance(subject, StoredDraft):
                    assert subject.edit_source is not None
                    original = BuildAnswers(subject.edit_source.answers, UnresolvedTags.read(build.extra_info))
                    labels = tuple(ChoiceOption(d.stable_key, d.display_name) for d in approved.values())
                    options = {"approved_restrictions": labels, "approved_patterns": labels}
                    changes = state.diff(original.edited(state, subject.snapshot.answers, options))
                elif isinstance(subject, BuildProposal):
                    changes = {k: v for k, v in subject.changes.items() if k not in {"credits", "showcase_tags"}}
                elif subject.submission.kind == "edit":
                    changes = {k: v for k, v in subject.facts.items() if k not in {"credits", "showcase_tags"}}
                if changes:
                    build.apply_spec(state.edited(changes).spec)
        if not isinstance(build, Entrance | Extender | Utility):
            return RecordPreview(revision, at, (), (), build.catalogue_name if build is not None else None)
        build.id = build_id
        if declaration := build.compatibility:
            try:
                build.versions = list(declaration.resolve(v.release for v in catalogue))
            except InvalidVersionError:
                return RecordPreview(revision, at, ("compatibility",), ())
        compatible = frozenset(versions[name] for name in build.versions if name in versions)
        if changes:
            selected: dict[str, set[str]] = {}
            if "patterns" in changes:
                selected["pattern"] = set(build.patterns)
            if changes.keys() & build.restrictions.keys():
                selected["restriction"] = {name for group in build.restrictions.values() for name in group or ()}
            assignments = {
                a.definition.id: a
                for a in build.tags
                if a.definition.semantic_kind not in selected
                or a.definition.display_name in selected[a.definition.semantic_kind]
            }
            for definition in approved.values():
                if (
                    definition.display_name in selected.get(definition.semantic_kind, ())
                    and definition.id not in assignments
                ):
                    assignments[definition.id] = TagAssignment(definition)
            build.tags = list(assignments.values())
        for assignment in build.tags:
            assignment.tag_id = assignment.definition.id
        name = build.catalogue_name
        if any(OFFICIAL_TAGS.has(tag.definition.stable_key, Trait.EXCLUDED_FROM_RECORDS) for tag in build.tags):
            return RecordPreview(revision, at, (), (), name)
        bedrock = frozenset(id for name, id in versions.items() if name.startswith("Bedrock "))
        missing = []
        if build.extra_info.get("unknown_patterns"):
            missing.append("patterns")
        if isinstance(build, Door):
            for field, value in (
                ("door_orientation", build.orientation),
                ("opening_width", build.door_width),
                ("opening_height", build.door_height),
            ):
                if value is None and (field == "door_orientation" or build.parameterization is None):
                    missing.append(field)
            candidate = (
                None
                if missing
                else door_candidate(
                    build,
                    versions=compatible,
                    bedrock=bedrock,
                    expansion_tags=approved,
                    size="variable" if build.parameterization else None,
                )
            )
        elif isinstance(build, Extender):
            if not build.orientation:
                missing.append("movement_orientation")
            if build.extension_length is None:
                missing.append("extension_length")
            candidate = (
                None
                if missing
                else extender_candidate(build, versions=compatible, bedrock=bedrock, definitions=approved)
            )
        else:
            if isinstance(build, Entrance):
                if not build.door_width:
                    missing.append("opening_width")
                if not build.door_height:
                    missing.append("opening_height")
            candidate = (
                None
                if missing
                else pattern_candidate(build, versions=compatible, bedrock=bedrock, definitions=approved)
            )
            if candidate is None and not missing:
                missing.append("patterns")
        if candidate is None:
            return RecordPreview(revision, at, tuple(missing), (), name)
        kind = candidate.kind
        pin = await self._settings.active_current_version_id()
        bedrock_pin = await self._settings.active_current_version_id("Bedrock")
        generation = await self._publication.input_generation(kind)
        snapshot = RecordSnapshot(
            rules_revision_id=await self._settings.active_rules_revision_id(),
            kind=kind,
            version_ids=tuple(dict.fromkeys((None, pin, bedrock_pin))),
            bedrock_version_ids=bedrock,
            java_pin=pin,
            sources=await cache.get(kind, generation, partial(candidates.list_confirmed, kind)),
            bedrock_pin=bedrock_pin,
            requested=tuple(await self._publication.list_requested_categories(kind)),
            captured_at=at,
            input_generation=generation,
        )
        ranked = [version for version in snapshot.version_ids if version is not None]
        releases = {
            release.id: RecordRelease.from_version(release.id, release.release)
            for release in await session.scalars(select(Version).where(Version.id.in_(ranked)))
        }
        return PreviewInputs(revision, snapshot, candidate, releases, name)

    async def capture_build(
        self, build_id: int, release_id: int | None, queries: BuildQueries, cache: CandidateCache
    ) -> RecordPreview | PreviewInputs:
        candidates = PostgresRecordCandidateRepository(self._active_session)
        await candidates.begin_computation()
        builds = await queries.get_public_summaries((build_id,))
        if not builds:
            raise BuildNotFoundError(build_id)
        build = builds[0]
        at = datetime.now(UTC)
        releases: dict[int, RecordRelease] = {}
        bedrock: frozenset[int] = frozenset()
        if release_id is not None:
            version = await self._active_session().get(Version, release_id)
            if version is None:
                raise InvalidVersionError
            releases[release_id] = RecordRelease.from_version(release_id, version.release)
            if version.edition == "Bedrock":
                bedrock = frozenset((release_id,))
        if build.category is not BuildCategory.OTHER:
            kind = BuildKind(build.category.value.lower())
            generation = await self._publication.input_generation(kind)
            sources = await cache.get(kind, generation, partial(candidates.list_confirmed, kind))
            candidate = next((source for source in sources if source.candidate.build_id == build_id), None)
            if candidate is not None:
                snapshot = RecordSnapshot(
                    rules_revision_id=await self._settings.active_rules_revision_id(),
                    kind=kind,
                    version_ids=(release_id,),
                    sources=sources,
                    requested=tuple(await self._publication.list_requested_categories(kind)),
                    captured_at=at,
                    bedrock_version_ids=bedrock,
                    input_generation=generation,
                )
                return PreviewInputs(build.revision, snapshot, candidate, releases, build.catalogue_name)
        return RecordPreview(build.revision, at, (), (), build.catalogue_name)

    async def title_ids(self, keys: Collection[TitleKey]) -> dict[TitleKey, int]:
        """Find the published titles among `keys`."""
        if not keys:
            return {}
        identities = {identity for identity, _ in keys}
        # Narrow by shape columns, then match identities exactly.
        sizes = {i.shape.size for i in identities if isinstance(i.shape, DoorShape | PatternShape)}
        lengths = {i.shape.length for i in identities if isinstance(i.shape, ExtenderShape)}
        rows = await self._active_session().execute(
            select(RecordCategory, TimelineTitle.base_title, TimelineTitle.id)
            .join(RecordCategory, RecordCategory.id == TimelineTitle.category_id)
            .where(
                RecordCategory.orientation.in_({i.shape.orientation for i in identities}),
                RecordCategory.type_ids.in_([list(t) for t in {i.shape.type_ids for i in identities}]),
                or_(
                    RecordCategory.door_size.in_(sizes),
                    RecordCategory.extender_length.in_(lengths),
                    RecordCategory.build_kind == BuildKind.UTILITY,
                ),
            )
        )
        return {
            key: title_id
            for category, criterion, title_id in rows
            if (key := (category.identity, RecordCriterion(criterion))) in keys
        }


def _historical_build(history: dict[str, Any], definitions: dict[int, TagDefinition]) -> Build | None:
    common = history["build"]
    if details := history.get("doors"):
        attributes = dict(details)
        if (document := attributes.pop("expansion", None)) is not None:
            attributes["parameterization"] = DoorParameterization.model_validate(document)
        build: Build = Door(**attributes)
    elif details := history.get("extenders"):
        build = Extender(**details)
    elif details := history.get("entrances"):
        build = Entrance(**details)
    elif common.get("category") == BuildCategory.UTILITY:
        build = Utility()
    else:
        return None
    build.width, build.height, build.depth = (common.get(key) for key in ("width", "height", "depth"))
    build.dimensions_approximate = common.get("dimensions_approximate", False)
    build.reported_volume = common.get("reported_volume")
    build.reported_volume_approximate = common.get("reported_volume_approximate", False)
    build.release_declaration = common.get("release_declaration")
    build.version_spec = common.get("version_spec")
    build.extra_info = common.get("extra_info") or {}
    build.completion_at = (
        Instant(datetime.fromisoformat(common["completion_at"])) if common.get("completion_at") else None
    )
    build.versions = [
        (
            f"{v['edition']} {v['label']}"
            if "label" in v
            else f"{v['edition']} {v['major_version']}.{v['minor_version']}.{v['patch_number']}"
        )
        for v in history["versions"]
    ]
    for tag in history["tags"]:
        definition = definitions.get(tag["tag_id"])
        if definition is None:
            continue
        value = next(
            (tag[key] for key in ("numeric_value", "text_value", "boolean_value") if tag.get(key) is not None), None
        )
        if tag.get("numeric_value") is not None:
            value = Decimal(tag["numeric_value"])
        assignment = TagAssignment(definition, value)
        build.tags.append(assignment)
        if definition.semantic_kind == "pattern":
            build.patterns.append(definition.display_name)
        elif definition.semantic_kind == "restriction":
            field_name = RESTRICTION_FIELD_BY_TYPE.get(definition.restriction_type or "", "miscellaneous_restrictions")
            getattr(build, field_name).append(definition.display_name)
    return build
