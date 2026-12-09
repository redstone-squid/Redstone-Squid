"""Both reference states link to published, distinct PNG renders."""

from litestar.testing import TestClient

from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.illustrations import PatternIllustration
from squid.core.tags.models import TagDefinition


def test_pattern_reference_urls_serve_distinct_states(client: TestClient) -> None:
    definition = TagDefinition(
        id=1,
        stable_key="regular",
        display_name="Regular",
        authority=TagAuthority.OFFICIAL,
        semantic_kind=TagSemanticKind.PATTERN,
        value_type=TagValueType.NONE,
        moderation_status=TagModerationStatus.APPROVED,
    )
    illustration = PatternIllustration.for_definition(definition)
    assert illustration is not None
    opened, closed = (client.get(url) for url in (illustration.open, illustration.closed))
    assert opened.status_code == closed.status_code == 200
    assert opened.headers["Content-Type"] == closed.headers["Content-Type"] == "image/png"
    assert opened.content.startswith(b"\x89PNG")
    assert closed.content.startswith(b"\x89PNG")
    assert opened.content != closed.content

    definition.stable_key = "missing"
    assert PatternIllustration.for_definition(definition) is None
    assert client.get("/v1/tags/illustrations/missing/open").status_code == 404
