"""Approved catalogue values and revisions, including exact manifest lookup."""

import pytest

from squid.core.actors import ActingContext, AnonymousActor
from squid.core.builds.domain.compatibility import BuildEditions
from squid.core.option_revision import content_revision
from squid.core.submissions.application import CheckedInFormManifestRegistry, FormOptionSet
from squid.core.submissions.domain import ChoiceOption
from squid.core.submissions.infrastructure.options import ApprovedSubmissionOptionCatalog
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.core.versions.domain import MinecraftVersion, VersionEntry


class FakeTags:
    async def public_definitions(self, *, context: ActingContext) -> tuple[TagDefinition, ...]:
        return (
            _tag(1, "seamless", "Seamless", TagSemanticKind.PATTERN),
            _tag(2, "locational", "Locational", TagSemanticKind.RESTRICTION, restriction_type="door"),
            _tag(3, "directional", "Directional", TagSemanticKind.RESTRICTION, restriction_type="component"),
            _tag(4, "showcase_fast", "Fast", TagSemanticKind.SHOWCASE),
        )


class FakeVersions:
    def __init__(self) -> None:
        self.versions: tuple[MinecraftVersion, ...] = (
            MinecraftVersion("Java", 1, 21, 5),
            MinecraftVersion("Java", 1, 21, 4),
            MinecraftVersion("Bedrock", 1, 21, 50),
        )

    async def list_all(self, *, context: ActingContext) -> tuple[VersionEntry, ...]:
        return tuple(VersionEntry(index, version) for index, version in enumerate(self.versions))


def _tag(
    tag_id: int,
    key: str,
    name: str,
    kind: TagSemanticKind,
    *,
    restriction_type: str | None = None,
) -> TagDefinition:
    return TagDefinition(
        id=tag_id,
        stable_key=key,
        display_name=name,
        authority=TagAuthority.OFFICIAL,
        semantic_kind=kind,
        value_type=TagValueType.NONE,
        moderation_status=TagModerationStatus.APPROVED,
        restriction_type=restriction_type,
    )


@pytest.mark.asyncio
async def test_option_catalog_uses_stable_keys_and_locale_independent_revision() -> None:
    catalog = ApprovedSubmissionOptionCatalog(FakeTags(), FakeVersions())

    door = await catalog.options(
        "approved_restrictions", "door", locale="en", context=ActingContext.direct(AnonymousActor())
    )
    other = await catalog.options(
        "approved_restrictions", "other", locale="en", context=ActingContext.direct(AnonymousActor())
    )

    assert [option.value for option in door.options] == ["directional", "locational"]
    assert [option.value for option in other.options] == ["directional", "locational"]
    assert door.revision > 0
    assert (
        door.revision
        == (
            await catalog.options(
                "approved_restrictions", "door", locale="de", context=ActingContext.direct(AnonymousActor())
            )
        ).revision
    )


@pytest.mark.asyncio
async def test_option_catalog_publishes_revisioned_canonical_source_versions() -> None:
    versions = FakeVersions()
    catalog = ApprovedSubmissionOptionCatalog(FakeTags(), versions)

    first = await catalog.options(
        "approved_source_versions", "other", locale="en", context=ActingContext.direct(AnonymousActor())
    )
    versions.versions = (*versions.versions, MinecraftVersion("Java", 1, 21, 6))
    updated = await catalog.options(
        "approved_source_versions", "other", locale="en", context=ActingContext.direct(AnonymousActor())
    )

    assert [option.value for option in first.options] == [
        "Java 1.21.5",
        "Java 1.21.4",
        "Bedrock 1.21.50",
    ]
    assert first.revision != updated.revision


@pytest.mark.asyncio
async def test_checked_in_registry_resolves_only_exact_revision() -> None:
    registry = CheckedInFormManifestRegistry()
    current = await registry.current(locale="en")

    assert await registry.get(current.schema_id, current.revision, locale="en") == current
    next_revision = await registry.get(current.schema_id, 2, locale="en")
    assert next_revision is not None
    assert next_revision.revision == 2
    assert await registry.get(current.schema_id, 999, locale="en") is None


@pytest.mark.asyncio
async def test_unknown_option_source_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown submission option source"):
        await ApprovedSubmissionOptionCatalog(FakeTags(), FakeVersions()).options(
            "untrusted", "door", locale="en", context=ActingContext.direct(AnonymousActor())
        )


def test_option_revision_preserves_field_and_item_boundaries() -> None:
    combined = (ChoiceOption("a", "b\nc\0d"),)
    split = (ChoiceOption("a", "b"), ChoiceOption("c", "d"))
    assert content_revision(combined) != content_revision(split)
    assert content_revision((ChoiceOption("a\0b", "c"),)) != content_revision((ChoiceOption("a", "b\0c"),))


def test_tag_choices_follow_the_builds_known_editions() -> None:
    shared = ChoiceOption("a", "A")
    java = ChoiceOption("b", "B", edition="Java")
    bedrock = ChoiceOption("c", "C", edition="Bedrock")
    options = FormOptionSet("approved_patterns", "door", 1, (shared, java, bedrock))
    for spec in (None, "unknown"):
        assert options.for_editions(BuildEditions.from_compatibility(spec)) is options
    assert options.for_editions(BuildEditions.from_compatibility("Bedrock", ["Java 1.21.0"])) is options
    for spec in ("Java", "1.21+", "server-only:example:Java 1.21.0"):
        filtered = options.for_editions(BuildEditions.from_compatibility(spec))
        assert filtered.options == (shared, java)
        assert filtered.revision == content_revision(filtered.options)
    assert options.for_editions(BuildEditions.from_compatibility("Bedrock 1.21")).options == (shared, bedrock)
