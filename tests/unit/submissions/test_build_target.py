"""Translation from normalized submissions into account-keyed builds."""

from collections.abc import Mapping
from dataclasses import replace
from typing import cast
from uuid import UUID

import pytest

from squid.core.builds.domain import BuildCategory, BuildSpec, ShowcaseTag
from squid.core.builds.domain.credits import (
    Credit,
    CreditAttribution,
    CreditedName,
    CreditKind,
    CreditRole,
    ProviderIdentity,
    name_credits,
)
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.form import CURRENT_SUBMISSION_SCHEMA_REVISION, SubmissionOrigin
from squid.core.builds.models import Build, Door
from squid.core.errors import DataIntegrityError
from squid.core.sponsors import PublicSponsor
from squid.core.submissions.application.build_target import SubmissionBuildPreparation
from squid.core.submissions.domain import (
    NormalizedSubmission,
    SchematicRightsPolicy,
    SubmissionCategory,
    SubmissionSchematicVisibility,
    SubmissionTags,
    VerifiedSubmissionArtifacts,
)
from squid.core.submissions.infrastructure.finalization_payloads import decode_submission, encode_submission
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagApplicability, TagDefinition
from squid.core.versions.domain import MinecraftVersion, VersionEntry
from tests.support.expansion import expansion_document

DRAFT_ID = UUID("00000000-0000-4000-8000-000000000501")
MEDIA_ID = UUID("00000000-0000-4000-8000-000000000502")
SCHEMATIC_ID = UUID("00000000-0000-4000-8000-000000000503")
INSTALLATION_ID = UUID("00000000-0000-4000-8000-000000000504")


class FakeBuilds:
    """Prepare build fields without persisting; tests seed created entries to model a completed write."""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[Build, dict[str, object]]] = []
        self.created: dict[UUID, Build] = {}

    async def get_by_source_submission_draft_id(self, draft_id: UUID) -> Build | None:
        return self.created.get(draft_id)

    async def prepare_for_account(
        self,
        build: Build,
        *,
        submitter_account_id: int,
        source_submission_draft_id: UUID,
        display_name: str | None,
        ai_generated: bool,
    ) -> Build:
        if self.error is not None:
            raise self.error
        self.calls.append(
            (
                build,
                {
                    "submitter_account_id": submitter_account_id,
                    "source_submission_draft_id": source_submission_draft_id,
                    "display_name": display_name,
                    "ai_generated": ai_generated,
                },
            )
        )
        build.submitter_account_id = submitter_account_id
        build.source_submission_draft_id = source_submission_draft_id
        build.display_name = display_name
        build.ai_generated = ai_generated
        return build


class FakeTags:
    def __init__(self, definitions: tuple[TagDefinition, ...] = ()) -> None:
        self.definitions = definitions

    async def public_definitions(self) -> tuple[TagDefinition, ...]:
        return self.definitions


class FakeVersions:
    def __init__(self, versions: tuple[MinecraftVersion, ...] | None = None) -> None:
        self.versions = versions or (MinecraftVersion("Java", 26, 1, 2),)

    async def list_all(self) -> tuple[VersionEntry, ...]:
        return tuple(VersionEntry(index, version) for index, version in enumerate(self.versions))


def _definition(
    stable_key: str,
    kind: TagSemanticKind,
    *,
    restriction_type: str | None = None,
    value_type: TagValueType = TagValueType.NONE,
) -> TagDefinition:
    return TagDefinition(
        id=len(stable_key),
        stable_key=stable_key,
        display_name=stable_key.replace("_", " ").title(),
        authority=TagAuthority.OFFICIAL,
        semantic_kind=kind,
        restriction_type=restriction_type,
        value_type=value_type,
        moderation_status=TagModerationStatus.APPROVED,
        applicabilities=[TagApplicability(build_kind=BuildCategory.DOOR)],
    )


def _submission(category: SubmissionCategory) -> NormalizedSubmission:
    spec = BuildSpec(
        category=category.build_category,
        display_name="Workshop prototype",
        description="A synchronized submission",
        credits=tuple(name_credits(["Builder"], legacy=True)),
        dimensions=(8, 9, 10),
        versions=("Java 26.1.2",),
        compatibility=BuildCompatibility((EditionClaims("Java", (ReleaseClaim("exact", "26.1.2"),)),)),
        completion_time="August 2026",
    )
    if spec.door is not None:
        spec = replace(spec, details=replace(spec.door, door_dimensions=(2, 3, 1), orientation="Door"))
    elif spec.extender is not None:
        spec = replace(spec, details=replace(spec.extender, orientation="Horizontal", extension_length=2))
    return NormalizedSubmission(
        source_draft_id=DRAFT_ID,
        owner_account_id=17,
        origin=SubmissionOrigin.WEB,
        schema_id="redstone_squid.submission",
        schema_revision=CURRENT_SUBMISSION_SCHEMA_REVISION,
        spec=spec,
        tags=SubmissionTags(),
        schematic_policy=SchematicRightsPolicy(
            visibility=SubmissionSchematicVisibility.REVIEWER_ONLY,
            license=None,
            rights_attested=False,
        ),
        ai_generated=False,
        sponsor_attribution=False,
        artifacts=VerifiedSubmissionArtifacts(),
    )


def _with(
    submission: NormalizedSubmission, *, details: dict[str, object] | None = None, **spec: object
) -> NormalizedSubmission:
    """`submission` with some spec fields, and some fields of its details, replaced."""
    changed = replace(submission.spec, **spec)  # type: ignore[arg-type]
    if details:
        changed = replace(changed, details=replace(changed.details, **details))  # type: ignore[arg-type]
    return replace(submission, spec=changed)


@pytest.mark.parametrize(
    ("submission_category", "build_category"),
    [
        (SubmissionCategory.DOOR, BuildCategory.DOOR),
        (SubmissionCategory.EXTENDER, BuildCategory.EXTENDER),
        (SubmissionCategory.UTILITY, BuildCategory.UTILITY),
        (SubmissionCategory.ENTRANCE, BuildCategory.ENTRANCE),
        (SubmissionCategory.OTHER, BuildCategory.OTHER),
    ],
)
async def test_adapter_creates_every_category_with_direct_account_ownership(
    submission_category: SubmissionCategory,
    build_category: BuildCategory,
) -> None:
    builds = FakeBuilds()

    result = await SubmissionBuildPreparation(builds, FakeTags(), FakeVersions()).prepare(
        _submission(submission_category)
    )

    build, arguments = builds.calls[0]
    assert isinstance(result, Build)
    assert result.id is None
    assert arguments["submitter_account_id"] == 17
    assert arguments["source_submission_draft_id"] == DRAFT_ID
    assert build.submitter_discord_id is None
    assert build.category is build_category
    assert build.display_name == "Workshop prototype"
    assert build.dimensions == (8, 9, 10)
    assert build.versions == ["Java 26.1.2"]


def test_payload_details_must_match_the_spec_category() -> None:
    payload = encode_submission(_submission(SubmissionCategory.ENTRANCE))
    payload["spec"] = {**cast(dict, payload["spec"]), "category": "Extender"}

    with pytest.raises(DataIntegrityError, match="persisted normalized submission"):
        decode_submission(payload)


async def test_adapter_preserves_tags_timings_rights_and_opaque_artifact_origin() -> None:
    restriction = _definition("seamless", TagSemanticKind.RESTRICTION, restriction_type="wiring-placement")
    pattern = _definition("regular", TagSemanticKind.PATTERN)
    showcase = _definition("showcase_compact", TagSemanticKind.SHOWCASE)
    submission = replace(
        _submission(SubmissionCategory.DOOR),
        tags=SubmissionTags(
            restriction_keys=(restriction.stable_key,),
            restriction_proposals=("Novel restriction",),
            showcase_tags=(ShowcaseTag(showcase.stable_key),),
        ),
        artifacts=VerifiedSubmissionArtifacts((MEDIA_ID,), SCHEMATIC_ID),
    )
    submission = replace(
        _with(
            submission,
            details={
                "door_dimensions": (3, 4, 2),
                "orientation": "Trapdoor",
                "normal_opening_time": 4,
                "visible_opening_time": 3,
                "normal_closing_time": 6,
                "visible_closing_time": 5,
                "opening_reset_time": 8,
                "closing_reset_time": 9,
            },
        ),
        tags=replace(submission.tags, pattern_keys=(pattern.stable_key,), pattern_proposals=("Hexagonal",)),
    )
    builds = FakeBuilds()

    result = await SubmissionBuildPreparation(
        builds,
        FakeTags((restriction, pattern, showcase)),
        FakeVersions(),
    ).prepare(submission)

    build = builds.calls[0][0]
    assert isinstance(build, Door)
    assert build.door_dimensions == (3, 4, 2)
    assert build.orientation == "Trapdoor"
    assert build.patterns == ["Regular"]
    assert build.wiring_placement_restrictions == ["Seamless"]
    assert [assignment.definition.stable_key for assignment in build.tags] == [
        "showcase_compact",
        restriction.stable_key,
        pattern.stable_key,
    ]
    assert (build.normal_opening_time, build.visible_opening_time) == (4, 3)
    assert (build.normal_closing_time, build.visible_closing_time) == (6, 5)
    assert (build.opening_reset_time, build.closing_reset_time) == (8, 9)
    extra_info = cast(Mapping[str, object], build.extra_info)
    assert extra_info.get("unknown_patterns") == ["Hexagonal"]
    origin = extra_info.get("source_submission")
    assert isinstance(origin, Mapping)
    assert origin["artifacts"] == {
        "normalized_media_upload_ids": [str(MEDIA_ID)],
        "schematic_id": str(SCHEMATIC_ID),
    }
    assert origin["schematic_policy"] == {
        "visibility": "reviewer_only",
        "license": None,
        "rights_attested": False,
    }


async def test_adapter_persists_the_verified_public_sponsor_snapshot() -> None:
    sponsor = PublicSponsor(
        INSTALLATION_ID,
        display_name="Example server",
        address="play.example.test",
        website_url="https://example.test/server",
    )
    submission = replace(
        _submission(SubmissionCategory.OTHER),
        origin=SubmissionOrigin.PAPER,
        sponsor_attribution=True,
        source_installation_id=INSTALLATION_ID,
        sponsor=sponsor,
    )
    builds = FakeBuilds()

    result = await SubmissionBuildPreparation(builds, FakeTags(), FakeVersions()).prepare(submission)

    build = builds.calls[0][0]
    origin = cast(Mapping[str, object], build.extra_info)["source_submission"]
    assert build.sponsor == sponsor
    assert isinstance(origin, Mapping)
    assert origin["source_installation_id"] == str(INSTALLATION_ID)
    assert origin["sponsor"] == {
        "installation_id": str(INSTALLATION_ID),
        "display_name": "Example server",
        "address": "play.example.test",
        "description": None,
        "website_url": "https://example.test/server",
    }


async def test_retry_returns_existing_build_after_a_tags_option_is_retired() -> None:
    pattern = _definition("regular", TagSemanticKind.PATTERN)
    submission = replace(_submission(SubmissionCategory.DOOR), tags=SubmissionTags(pattern_keys=(pattern.stable_key,)))
    builds = FakeBuilds()
    tags = FakeTags((pattern,))
    versions = FakeVersions()
    target = SubmissionBuildPreparation(builds, tags, versions)
    first = await target.prepare(submission)
    assert isinstance(first, Build)
    builds.created[DRAFT_ID] = first
    tags.definitions = ()
    versions.versions = ()

    second = await target.prepare(submission)

    assert second == first
    assert len(builds.calls) == 1


async def test_typed_credits_survive_durable_payload_and_build_preparation() -> None:
    credits = (
        Credit(
            who=ProviderIdentity(kind=CreditKind.DISCORD, name="Alex", username="alex_d", subject="123"),
            attribution=CreditAttribution.ASSUMED_SENDER,
            source_message_id=456,
        ),
        Credit(
            who=ProviderIdentity(kind=CreditKind.MINECRAFT_JAVA, name="Alex", username="Alex"), role=CreditRole.LAYOUT
        ),
        Credit(who=CreditedName("Alex"), role=CreditRole.CONTRIBUTOR),
    )
    submission = _with(_submission(SubmissionCategory.OTHER), credits=credits)
    decoded = decode_submission(encode_submission(submission))
    assert decoded.spec.credits == credits
    build = await SubmissionBuildPreparation(FakeBuilds(), FakeTags(), FakeVersions()).prepare(decoded)
    assert isinstance(build, Build)
    assert build.credits == list(credits)
    assert build.creators_ign == ["Alex"]


async def test_expansion_survives_finalization_payload_and_build_preparation() -> None:
    document = expansion_document()
    submission = _with(_submission(SubmissionCategory.DOOR), details={"parameterization": document})
    decoded = decode_submission(encode_submission(submission))
    assert decoded == submission
    build = await SubmissionBuildPreparation(FakeBuilds(), FakeTags(), FakeVersions()).prepare(decoded)
    assert isinstance(build, Door)
    assert build.parameterization == document
