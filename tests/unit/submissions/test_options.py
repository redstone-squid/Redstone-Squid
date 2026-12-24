"""Form option revisions and edition filtering, and exact manifest lookup."""

import pytest

from squid.core.builds.domain.compatibility import BuildEditions
from squid.core.builds.form import CheckedInFormManifestRegistry, ChoiceOption
from squid.core.option_revision import content_revision
from squid.core.submissions.application import FormOptionSet


@pytest.mark.asyncio
async def test_checked_in_registry_resolves_only_exact_revision() -> None:
    registry = CheckedInFormManifestRegistry()
    current = await registry.current(locale="en")

    assert await registry.get(current.schema_id, current.revision, locale="en") == current
    assert await registry.get(current.schema_id, current.revision - 1, locale="en") is None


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
