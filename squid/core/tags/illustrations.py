"""Published images of the open and closed reference schematics for official patterns."""

from dataclasses import dataclass
from pathlib import Path
from typing import Self

from squid.core.tags.domain import TagAuthority, TagSemanticKind
from squid.core.tags.models import TagDefinition

REFERENCE_DIRECTORY = Path(__file__).with_name("references")
ILLUSTRATED_PATTERNS = frozenset(
    closed.parent.name for closed in REFERENCE_DIRECTORY.glob("*/closed.png") if closed.with_name("open.png").is_file()
)


@dataclass(frozen=True, slots=True)
class PatternIllustration:
    closed: str
    open: str

    @classmethod
    def for_definition(cls, definition: TagDefinition) -> Self | None:
        if (
            definition.authority is TagAuthority.OFFICIAL
            and definition.semantic_kind is TagSemanticKind.PATTERN
            and definition.stable_key in ILLUSTRATED_PATTERNS
        ):
            base = f"/v1/tags/illustrations/{definition.stable_key}"
            return cls(f"{base}/closed", f"{base}/open")
        return None
