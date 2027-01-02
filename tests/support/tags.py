"""Official tags for unsaved builds, as saving would resolve their names."""

from collections.abc import Mapping
from itertools import count

from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.tags import RESTRICTION_FIELD_BY_TYPE
from squid.core.builds.models import Build
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition, TagImplication, TagTranslation

_ids = count(10_000)


def official_tag(
    name: str,
    role: str,
    *,
    id: int | None = None,
    rank: int | None = None,
    translations: Mapping[str, str] | None = None,
) -> TagDefinition:
    """An approved official tag whose key is spelled from its name.

    Args:
        role: "pattern", "showcase", or a restriction type such as "component".
    """
    kind = TagSemanticKind(role) if role in {"pattern", "showcase"} else TagSemanticKind.RESTRICTION
    definition = TagDefinition(
        id=next(_ids) if id is None else id,
        stable_key="_".join(name.casefold().replace("-", " ").split()),
        display_name=name,
        authority=TagAuthority.OFFICIAL,
        semantic_kind=kind,
        restriction_type=role if kind is TagSemanticKind.RESTRICTION else None,
        value_type=TagValueType.NONE,
        title_rank=rank,
        moderation_status=TagModerationStatus.APPROVED,
    )
    definition.translations = [
        TagTranslation(locale=locale, label=label) for locale, label in (translations or {}).items()
    ]
    return definition


def implication(tag: TagDefinition, implied: TagDefinition) -> list[TagImplication]:
    """Rows saying that saved `tag` implies `implied` on every build kind."""
    return [TagImplication(source_tag_id=tag.id, target_tag_id=implied.id, build_kind=kind) for kind in BuildKind]


def assign_tags(build: Build, *definitions: TagDefinition) -> Build:
    """Add these tags to the build and their names to its editable lists, then return the build."""
    for definition in definitions:
        build.tags.append(TagAssignment(definition))
        if definition.semantic_kind is TagSemanticKind.PATTERN:
            build.patterns.append(definition.display_name)
        elif definition.semantic_kind is TagSemanticKind.RESTRICTION:
            getattr(build, RESTRICTION_FIELD_BY_TYPE[definition.restriction_type or ""]).append(definition.display_name)
    return build
