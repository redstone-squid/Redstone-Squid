"""Read revision-pinned candidate facts without saving or publishing a build."""

from collections.abc import Callable, Collection, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from whenever import Instant

from squid.core.builds.application.edit_answers import BuildAnswers
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.queries import BuildQueries
from squid.core.builds.domain import UnresolvedTags
from squid.core.builds.domain.door_form import ExpandableDoor, TileableDoor
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.measurements import DoorMeasurements
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.spec import FlyingMachineSpec
from squid.core.builds.domain.tags import (
    REGULAR_CATEGORIES,
    REGULAR_PATTERN,
    RESTRICTION_FIELD_BY_TYPE,
    normalize_tag_name,
)
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.builds.errors import BuildNotFoundError
from squid.core.builds.form import ChoiceOption
from squid.core.builds.history_models import BuildHistorySnapshot
from squid.core.builds.models import Build, Door, Entrance, Extender, FlyingMachine, FlyingMachineMode, Utility
from squid.core.errors import JSONValue
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.preview import (
    BuildProposal,
    CandidateCache,
    PreviewInputs,
    RecordKey,
    RecordPreview,
)
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.categories import DoorShape, ExtenderShape, PatternShape
from squid.core.records.domain.models import RecordRelease
from squid.core.records.infrastructure.candidates import (
    PostgresRecordCandidateRepository,
    candidate_of,
)
from squid.core.records.infrastructure.publication import PostgresRecordPublication
from squid.core.records.infrastructure.settings import PostgresRecordSettings
from squid.core.records.timeline_models import Record, RecordCategory
from squid.core.submissions.application.build_target import preview_build
from squid.core.submissions.application.drafts import StoredDraft
from squid.core.submissions.application.reviews import SubmissionDetail
from squid.core.tags.domain import TagModerationStatus, TagSemanticKind
from squid.core.tags.infrastructure.loading import definition_display_options
from squid.core.tags.models import TagAssignment, TagDefinition
from squid.core.versions.domain import ReleaseCatalogue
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
            d.id: d
            for d in await session.scalars(
                select(TagDefinition).options(
                    *definition_display_options(), selectinload(TagDefinition.applicabilities)
                )
            )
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
                subject.snapshot.category,
                subject.snapshot.answers,
                approved,
                ReleaseCatalogue(version.release for version in catalogue),
                ai_generated=subject.ingested,
            )
        else:
            history = await session.scalar(
                select(BuildHistorySnapshot.snapshot)
                .where(BuildHistorySnapshot.build_id == build_id, BuildHistorySnapshot.build_revision == base)
                .order_by(BuildHistorySnapshot.id.desc())
                .limit(1)
            )
            if not history:
                return RecordPreview(revision, at, ("review_revision",), ())
            current = await session.scalar(select(Build.version_spec_json).where(Build.id == build_id))
            build = _historical_build(history, definitions, current or {})
            if build is not None:
                state = BuildState.of(build)
                if isinstance(subject, StoredDraft):
                    assert subject.edit_source is not None
                    original = BuildAnswers(subject.edit_source.answers, build.unresolved)
                    labels = tuple(ChoiceOption(d.stable_key, d.display_name) for d in approved.values())
                    options = {"approved_restrictions": labels, "approved_patterns": labels}
                    category = BuildKind(subject.snapshot.category)
                    changes = state.diff(
                        original.edited(state.recategorized(category), subject.snapshot.answers, options)
                    )
                elif isinstance(subject, BuildProposal):
                    changes = {k: v for k, v in subject.changes.items() if k not in {"credits", "showcase_tags"}}
                elif subject.submission.kind == "edit":
                    changes = {k: v for k, v in subject.facts.items() if k not in {"credits", "showcase_tags"}}
                if changes:
                    edited = state.edited(changes)
                    if (category := edited.spec.category) is not None and category is not build.category:
                        build = build.recategorized(category)
                    build.apply_spec(edited.spec)
                    build.record_eligible = edited.record_eligible
        if not isinstance(build, Entrance | Extender | FlyingMachine | Utility):
            return RecordPreview(revision, at, (), (), build.catalogue_name if build is not None else None)
        build.id = build_id
        try:
            build.versions = list(build.version_spec.resolve(v.release for v in catalogue))
        except InvalidVersionError:
            return RecordPreview(revision, at, ("version_spec",), ())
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
        if (
            build.category in REGULAR_CATEGORIES
            and not any(a.definition.semantic_kind is TagSemanticKind.PATTERN for a in build.tags)
            and not build.unresolved.patterns
        ):
            # Saving adds this tag, and records compare the build with others that have it.
            regular = [
                d
                for d in approved.values()
                if d.semantic_kind is TagSemanticKind.PATTERN
                and d.normalized_name == normalize_tag_name(REGULAR_PATTERN)
                and build.category in d.applies_to
            ]
            if len(regular) == 1:
                build.tags.append(TagAssignment(regular[0]))
        for assignment in build.tags:
            assignment.tag_id = assignment.definition.id
        name = build.catalogue_name
        if not build.record_eligible:
            return RecordPreview(revision, at, (), (), name)
        bedrock = frozenset(id for name, id in versions.items() if name.startswith("Bedrock "))
        candidate = _candidate(build, versions=compatible, definitions=approved)
        if isinstance(candidate, tuple):
            return RecordPreview(revision, at, candidate, (), name)
        kind = candidate.kind
        generation = await self._publication.input_generation(kind)
        snapshot = RecordSnapshot(
            rules_revision_id=await self._settings.active_rules_revision_id(kind),
            kind=kind,
            # Few builds state every release they work in, so release records would mislead.
            version_ids=(None,),
            bedrock_version_ids=bedrock,
            sources=await _competitors(candidate, candidates, cache, generation),
            requested=tuple(await self._publication.list_requested_categories(kind)),
            captured_at=at,
            input_generation=generation,
        )
        return PreviewInputs(revision, snapshot, candidate, {}, name)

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
        if build.category is not BuildKind.OTHER:
            kind = build.category
            generation = await self._publication.input_generation(kind)
            candidate = await candidates.get(build_id)
            if candidate is not None:
                snapshot = RecordSnapshot(
                    rules_revision_id=await self._settings.active_rules_revision_id(kind),
                    kind=kind,
                    version_ids=(release_id,),
                    sources=await _competitors(candidate, candidates, cache, generation),
                    requested=tuple(await self._publication.list_requested_categories(kind)),
                    captured_at=at,
                    bedrock_version_ids=bedrock,
                    input_generation=generation,
                )
                return PreviewInputs(build.revision, snapshot, candidate, releases, build.catalogue_name)
        return RecordPreview(build.revision, at, (), (), build.catalogue_name)

    async def record_ids(self, keys: Collection[RecordKey]) -> dict[RecordKey, int]:
        """Find the published records among `keys`."""
        if not keys:
            return {}
        identities = {identity for identity, _ in keys}
        # Narrow by shape columns, then match identities exactly.
        sizes = {i.shape.size for i in identities if isinstance(i.shape, DoorShape | PatternShape)}
        lengths = {i.shape.length for i in identities if isinstance(i.shape, ExtenderShape)}
        rows = await self._active_session().execute(
            select(RecordCategory, Record.criterion, Record.id)
            .join(RecordCategory, RecordCategory.id == Record.category_id)
            .where(
                RecordCategory.orientation.in_({i.shape.orientation for i in identities}),
                RecordCategory.pattern_ids.in_([list(t) for t in {i.shape.pattern_ids for i in identities}]),
                or_(
                    RecordCategory.door_size.in_(sizes),
                    RecordCategory.extender_length.in_(lengths),
                    RecordCategory.build_kind.in_((BuildKind.UTILITY, BuildKind.FLYING_MACHINE)),
                ),
            )
        )
        return {
            key: record_id
            for category, criterion, record_id in rows
            if (key := (category.identity, RecordCriterion(criterion))) in keys
        }


async def _competitors(
    candidate: CandidateBuild, candidates: PostgresRecordCandidateRepository, cache: CandidateCache, generation: int
) -> tuple[CandidateBuild, ...]:
    """Load the approved builds needed to rank `candidate`.

    Loading every door takes seconds, so a door with one opening is compared with only those it can meet.
    """
    one_opening = candidate.door is not None and candidate.door_opening is not None
    if one_opening and all(tag.assigned_value is None for tag in candidate.restrictions):
        return tuple(await candidates.list_door_competitors(candidate))
    return await cache.get(candidate.kind, generation, partial(candidates.list_confirmed, candidate.kind))


def _candidate(
    build: Entrance | Extender | FlyingMachine | Utility,
    *,
    versions: frozenset[int],
    definitions: Mapping[str, TagDefinition],
) -> CandidateBuild | tuple[str, ...]:
    """Return the build as a record candidate, or the form fields it needs before it can compete."""
    missing: list[str] = []
    if build.unresolved.patterns:
        missing.append("patterns")
    if isinstance(build, Door):
        form = build.form
        # Formulas stand in for one size.
        if not (isinstance(form, ExpandableDoor) and form.formulas is not None):
            tileable = isinstance(form, TileableDoor)
            compared = (form.tile or DoorMeasurements()) if tileable else form.pictured
            prefix = "tile_opening" if tileable else "opening"
            width, height, _ = compared.door_dimensions
            if width is None:
                missing.append(f"{prefix}_width")
            if height is None:
                missing.append(f"{prefix}_height")
    elif isinstance(build, Extender):
        if not build.orientation:
            missing.append("movement_orientation")
        if build.extension_length is None:
            missing.append("extension_length")
    elif isinstance(build, FlyingMachine):
        if not build.modes:
            missing.append("movement_modes")
    elif isinstance(build, Entrance):
        if not build.door_width:
            missing.append("opening_width")
        if not build.door_height:
            missing.append("opening_height")
    if missing:
        return tuple(missing)
    candidate = candidate_of(build, versions=versions, definitions=definitions)
    if candidate is None:
        return ("patterns",) if type(build) in (Entrance, Utility) else ()
    return candidate


_TILE = TypeAdapter(DoorMeasurements)


def _historical_build(
    history: dict[str, Any], definitions: dict[int, TagDefinition], declaration: dict[str, JSONValue]
) -> Build | None:
    """Rebuild a snapshot. `declaration` stands in for one the snapshot is too old to hold."""
    common = history["build"]
    document = tile = None
    if details := history.get("doors"):
        attributes = dict(details)
        document, tile = attributes.pop("expansion", None), attributes.pop("tile", None)
        build: Build = Door(**attributes)
    elif details := history.get("extenders"):
        build = Extender(**details)
    elif details := history.get("entrances"):
        build = Entrance(**details)
    elif details := history.get("flying_machines"):
        spec = FlyingMachineSpec.from_answer(details["modes"])
        build = FlyingMachine(mode_rows=[FlyingMachineMode.from_mode(mode) for mode in spec.modes])
    elif common.get("category") == "Utility":
        build = Utility()
    else:
        return None
    build.record_eligible = common.get("record_eligible", True)
    build.width, build.height, build.depth = (common.get(key) for key in ("width", "height", "depth"))
    build.dimensions_approximate = common.get("dimensions_approximate", False)
    build.reported_volume = common.get("reported_volume")
    build.reported_volume_approximate = common.get("reported_volume_approximate", False)
    if "release_declaration" in common:
        build.version_spec = VersionSpec.from_legacy(common["release_declaration"])
        build.unresolved_versions = common.get("version_spec")
    else:
        build.version_spec_json = (
            common["version_spec"] if isinstance(common.get("version_spec"), dict) else declaration
        )
        build.unresolved_versions = common.get("unresolved_versions")
    if convention := common.get("timing_convention"):
        build.timing_convention = TimingConvention(convention)
    build.extra_info = common.get("extra_info") or {}
    build.unresolved = UnresolvedTags.from_history(build.extra_info)
    build.completion_time = common.get("completion_time")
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
        if "record_eligible" not in common and definition.stable_key == "shitpost":
            build.record_eligible = False
        assignment = TagAssignment(definition, value)
        build.tags.append(assignment)
        if definition.semantic_kind == "pattern":
            build.patterns.append(definition.display_name)
        elif definition.semantic_kind == "restriction":
            field_name = RESTRICTION_FIELD_BY_TYPE.get(definition.restriction_type or "", "miscellaneous_restrictions")
            getattr(build, field_name).append(definition.display_name)
    spec = build.spec()
    if spec.door is not None:
        # The tags just read say whether these measurements are the door's own.
        details = replace(
            spec.door,
            parameterization=ExpansionFormulas.model_validate(document) if document is not None else None,
            tile=_TILE.validate_python(tile) if tile is not None else None,
        )
        build.apply_spec(replace(spec, details=details))
    return build
