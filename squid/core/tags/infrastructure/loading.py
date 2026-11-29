"""Explicitly load units and translations for detached tag rendering."""

from sqlalchemy.orm import Load

from squid.core.tags.models import TagAssignment, TagDefinition


def definition_display_options() -> tuple[Load, ...]:
    return (
        Load(TagDefinition).selectinload(TagDefinition.translations),
        Load(TagDefinition).joinedload(TagDefinition.canonical_unit_definition),
        Load(TagDefinition).joinedload(TagDefinition.default_display_unit_definition),
    )


def assignment_display_options() -> tuple[Load, ...]:
    return (
        Load(TagAssignment).joinedload(TagAssignment.display_unit_definition),
        Load(TagAssignment).joinedload(TagAssignment.definition).options(*definition_display_options()),
    )
