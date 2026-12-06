import re
from pathlib import Path

import pytest

from squid.core.tags.domain import keys

_SEED = Path(__file__).parents[3] / "schema" / "seed.sql"
# Restriction rows continue with their restriction type; pattern rows with their value type.
_TAG_ROW = re.compile(r"\('(\w+)', '[^']*', '[^']*', 'official', '(\w+)', '([\w-]+)'")
_WIRING = ("restriction", "wiring-placement")


@pytest.mark.parametrize(
    ("key", "kind"),
    [
        *((key, _WIRING) for key in sorted(keys.EXPANSION_TAGS | keys.TILEABLE_TAGS | keys.TRAPDOOR_TAGS)),
        *((key, _WIRING) for key in keys.FLOOR_HIPSTERS),
        (keys.REGULAR, ("pattern", "none")),
    ],
)
def test_code_keys_name_seeded_tags_of_the_expected_kind(key: str, kind: tuple[str, str]) -> None:
    seeded = {key: (semantic_kind, detail) for key, semantic_kind, detail in _TAG_ROW.findall(_SEED.read_text())}

    assert seeded.get(key) == kind
