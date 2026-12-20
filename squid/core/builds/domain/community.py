"""Definitions entered alongside a build, before it is published."""

from dataclasses import dataclass

from squid.core.builds.domain.tags import normalize_tag_name
from squid.core.errors import JSONValue, ValidationError


@dataclass(frozen=True, slots=True)
class CommunityTag:
    name: str
    description: str

    def __post_init__(self) -> None:
        if not 1 <= len(self.name) <= 80 or not 1 <= len(self.description) <= 300:
            msg = "Give the tag a name (1-80 characters) and a definition (1-300 characters)."
            raise ValidationError(msg)

    def document(self) -> dict[str, JSONValue]:
        return {"name": self.name, "description": self.description}

    @classmethod
    def read(cls, value: JSONValue) -> tuple[CommunityTag, ...]:
        if not isinstance(value, list) or len(value) > 5:
            msg = "Add up to five new community tags."
            raise ValidationError(msg)
        tags = []
        for item in value:
            if not isinstance(item, dict) or item.keys() != {"name", "description"}:
                raise ValidationError
            name, description = item["name"], item["description"]
            if not isinstance(name, str) or not isinstance(description, str):
                raise ValidationError
            tags.append(cls(" ".join(name.split()), description.strip()))
        if len({normalize_tag_name(tag.name) for tag in tags}) != len(tags):
            msg = "Each new community tag needs a distinct name."
            raise ValidationError(msg)
        return tuple(tags)


@dataclass(frozen=True, slots=True)
class TagUse:
    build_id: int
    definition_revision: int | None
    inherited_from: int | None
    added_at: str
