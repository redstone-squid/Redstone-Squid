"""What an edit or a review changed, field by field."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pydantic import JsonValue


@dataclass(frozen=True)
class SubmissionChange:
    """One changed field, with its JSON value before and after review.

    Both values are null where a reader may only know that it changed.
    """

    field: str
    before: JsonValue
    after: JsonValue

    @classmethod
    def between(cls, old: Mapping[str, JsonValue], new: Mapping[str, JsonValue]) -> tuple[SubmissionChange, ...]:
        """The fields that differ, treating every kind of empty answer as the same."""
        return tuple(
            cls(field, old.get(field), new.get(field))
            for field in dict.fromkeys((*old, *new))
            if old.get(field) != new.get(field) and (_given(old.get(field)) or _given(new.get(field)))
        )

    @classmethod
    def without_wording(cls, changes: Sequence[SubmissionChange]) -> tuple[SubmissionChange, ...]:
        """Blank the values of fields that hold someone's own words, names or files."""
        return tuple(cls(change.field, None, None) if change.field in _WORDING else change for change in changes)


_WORDING = frozenset(
    {
        "command_to_get_to_build",
        "comment",
        "completion_evidence",
        "coordinates",
        "credits",
        "description",
        "display_name",
        "draft_files",
        "iteration_note",
        "links",
        "media",
        "schematics",
        "server_ip",
    }
)


def _given(value: JsonValue) -> bool:
    return value is not None and value is not False and value not in ("", [], {})
