import pytest

from squid.core.tags.domain import TagSemanticKind, keys
from squid.core.tags.official import OFFICIAL_TAGS


@pytest.mark.parametrize(
    "key",
    sorted(keys.EXPANSION_TAGS | keys.TILEABLE_TAGS | keys.TRAPDOOR_TAGS | set(keys.FLOOR_HIPSTERS) | {keys.REGULAR}),
)
def test_code_keys_name_declared_tags(key: str) -> None:
    tag = OFFICIAL_TAGS.get(key)

    assert tag is not None
    assert tag.restriction == (None if tag.kind is TagSemanticKind.PATTERN else "wiring-placement")
