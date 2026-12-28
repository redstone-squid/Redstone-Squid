"""A saved build as edit-form answers, and changed answers back to a build state.

The Discord editor edits saved builds with the submission form's sections and pickers:

1. `BuildAnswers.of` turns a build into answers keyed by edit-form field IDs. Restrictions and
   patterns hold catalogue keys, as a draft's do, and showcase tags hold `{"key", "value"}`
   objects.
2. The editor changes some answers.
3. `BuildAnswers.edited` writes only the fields whose answers changed onto the build's state, so
   opening and saving a build without touching a field cannot rewrite how that field is stored.

Restrictions and patterns are stored on a build as display names, and some match no approved
tag. Unofficial restriction and pattern names are answers of the "Other restrictions" and
"Other patterns" fields, so they are edited like any other list; unofficial showcase names
travel unchanged beside the answers. Whatever remains is written back so a save never drops
them silently. Saving turns the names back into tags, so it does not matter which restriction
list a resolved name is sent in, and a name that now matches an official tag becomes one.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Self, cast

from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.domain import ShowcaseTag, UnresolvedTags, read_showcase_tags
from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.domain.credits import restore_credits
from squid.core.builds.domain.spec import LINK_KINDS
from squid.core.builds.domain.tags import RESTRICTION_FIELDS, RestrictionField, normalize_tag_name
from squid.core.builds.form import ChoiceOption, match_choice
from squid.core.builds.form.binding import (
    DETAIL_FIELDS,
    SPEC_FIELDS,
    answers_from_spec,
    restriction_keys,
    spec_from_answers,
)
from squid.core.builds.models import Build
from squid.core.errors import JSONValue, ValidationError
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.official import OFFICIAL_TAGS

type CatalogueOptions = Mapping[str, Sequence[ChoiceOption]]
"""Choices by option source, such as `approved_restrictions`, as the form option service returns them."""


@dataclass(frozen=True, slots=True)
class BuildAnswers:
    """A saved build as edit-form answers, plus the names no catalogue entry matches.

    `unresolved` holds every such name; the answers list the restriction and pattern names too.
    """

    answers: dict[str, JSONValue]
    unresolved: UnresolvedTags

    @classmethod
    def of(
        cls,
        build: Build,
        options: CatalogueOptions | None = None,
    ) -> Self:
        """Return `build` as edit-form answers.

        `options` must hold the `approved_restrictions` and `approved_patterns` choices; names that
        match none of them become `unresolved` names, after the build's existing unresolved names.
        Without `options`, restrictions and patterns are the keys of the build's tags.
        """
        saved = cls._of(build, options)
        if saved.answers.get("door_orientation") == "trapdoor":
            # The door type already says it, so changing the type removes the restriction.
            keys = cast(list[JSONValue], saved.answers["restrictions"])
            saved.answers["restrictions"] = [key for key in keys if key != OFFICIAL_TAGS.trapdoor.key]
        unresolved = saved.unresolved
        saved.answers["restriction_proposals"] = list(dict.fromkeys(unresolved.restriction_names()))
        saved.answers["pattern_proposals"] = list(unresolved.patterns)
        return saved

    @classmethod
    def _of(cls, build: Build, options: CatalogueOptions | None) -> Self:
        state = BuildState.of(build)
        answers = answers_from_spec(state.spec)
        answers["community_tags"] = [tag.key for tag in state.showcase_tags if tag.value is None]
        answers["measurements"] = [tag.to_json() for tag in state.showcase_tags if tag.value is not None]
        answers["record_eligible"] = state.record_eligible
        answers["new_community_tags"] = [tag.document() for tag in state.new_community_tags]
        if not state.verified:
            answers["details_verified"] = False
        unresolved = state.spec.unresolved
        if options is None:
            for field_id, kind in (
                ("restrictions", TagSemanticKind.RESTRICTION),
                ("patterns", TagSemanticKind.PATTERN),
            ):
                answers[field_id] = [
                    assignment.definition.stable_key
                    for assignment in build.tags
                    if assignment.definition.semantic_kind is kind
                ]
            return cls(answers, unresolved)
        restriction_keys: list[JSONValue] = []
        for field_name in RESTRICTION_FIELDS:
            for name in getattr(build, field_name):
                key = match_choice(name, options.get("approved_restrictions", ()))
                if key is None:
                    unresolved = unresolved.add(restrictions=((field_name, name),))
                else:
                    restriction_keys.append(key)
        answers["restrictions"] = restriction_keys
        pattern_keys: list[JSONValue] = []
        for name in build.patterns:
            key = match_choice(name, options.get("approved_patterns", ()))
            if key is None:
                unresolved = unresolved.add(patterns=(name,))
            else:
                pattern_keys.append(key)
        answers["patterns"] = pattern_keys
        return cls(answers, unresolved)

    def edited(self, state: BuildState, after: Mapping[str, JSONValue], options: CatalogueOptions) -> BuildState:
        """Return `state` with the fields whose answers differ between these answers and `after`.

        `options` must hold the catalogue choices given to `of`, to turn keys back into names.
        """

        def changed(field_ids: Sequence[str]) -> bool:
            return any(self.answers.get(field_id) != after.get(field_id) for field_id in field_ids)

        spec = state.spec
        unresolved = self._unresolved(after)
        edited = spec_from_answers(spec.category, after)
        fields: dict[str, Any] = {name: getattr(edited, name) for name, ids in SPEC_FIELDS.items() if changed(ids)}
        if "credits" in fields:
            # Answers may hold credits without their identities; see `Credit.public`.
            fields["credits"] = restore_credits(fields["credits"], spec.credits)
        if "links" in fields:
            # The form edits only some media types; keep the others.
            fields["links"] = (
                *edited.links,
                *(link for link in spec.links if link.media_type not in LINK_KINDS),
            )
        if changed(("restrictions", "door_form")) or unresolved.restrictions != self.unresolved.restrictions:
            # Saving files resolved names under their tag's restriction type itself.
            fields |= {name: () for name in RESTRICTION_FIELDS}
            fields["miscellaneous_restrictions"] = _names(
                list(restriction_keys(after)), options, "approved_restrictions"
            )
            fields["unresolved"] = replace(spec.unresolved, restrictions=unresolved.restrictions)
        if changed(("patterns",)) or unresolved.patterns != self.unresolved.patterns:
            fields["patterns"] = _names(after.get("patterns"), options, "approved_patterns")
            fields["unresolved"] = replace(
                cast(UnresolvedTags, fields.get("unresolved", spec.unresolved)), patterns=unresolved.patterns
            )
        if spec.details is not None and edited.details is not None:
            details = {
                name: getattr(edited.details, name)
                for name, ids in DETAIL_FIELDS.items()
                if changed(ids) and hasattr(spec.details, name)
            }
            if details:
                fields["details"] = replace(spec.details, **details)

        spec = replace(spec, **fields)
        if spec.door is not None and changed(("door_orientation", "restrictions")):
            if after.get("door_orientation") == "trapdoor":
                spec = spec.with_door_type("Trapdoor")
            elif self.answers.get("door_orientation") == "trapdoor" and OFFICIAL_TAGS.trapdoor.key not in _strings(
                after.get("restrictions")
            ):
                spec = spec.with_door_type(spec.door.orientation)

        showcase_tags = state.showcase_tags
        if changed(("community_tags", "measurements")):
            showcase_tags = (
                *(ShowcaseTag(key) for key in _strings(after.get("community_tags"))),
                *read_showcase_tags(after.get("measurements") or []),
            )
        verified = state.verified or (
            self.answers.get("details_verified") is False and after.get("details_verified") is True
        )
        eligible = (
            after.get("record_eligible", state.record_eligible)
            if changed(("record_eligible",))
            else state.record_eligible
        )
        if not isinstance(eligible, bool):
            raise ValidationError
        new_tags = (
            CommunityTag.read(after.get("new_community_tags") or [])
            if changed(("new_community_tags",))
            else state.new_community_tags
        )
        return BuildState(spec, showcase_tags, verified, eligible, new_tags)

    def _unresolved(self, after: Mapping[str, JSONValue]) -> UnresolvedTags:
        """The unofficial names `after` keeps. A kept restriction stays in its restriction list.

        Edits started before the form listed unofficial names keep every one.
        """
        if "restriction_proposals" not in self.answers:
            return self.unresolved
        lists: dict[str, RestrictionField] = {
            normalize_tag_name(name): owner for owner, name in self.unresolved.restrictions
        }
        new: RestrictionField = "miscellaneous_restrictions"
        return UnresolvedTags().add(
            restrictions=(
                (lists.get(normalize_tag_name(name), new), name)
                for name in _strings(after.get("restriction_proposals"))
            ),
            patterns=_strings(after.get("pattern_proposals")),
            showcase=self.unresolved.showcase,
        )


def _strings(value: JSONValue | None) -> tuple[str, ...]:
    items = value if isinstance(value, list) else []
    return tuple(item.strip() for item in items if isinstance(item, str) and item.strip())


def _names(keys: JSONValue, options: CatalogueOptions, source: str) -> tuple[str, ...]:
    labels = {choice.value: choice.label for choice in options.get(source, ())}
    items = keys if isinstance(keys, list) else []
    if any(not isinstance(key, str) or key not in labels for key in items):
        message = "The selected catalogue option is no longer available."
        raise ValidationError(message)
    return tuple(labels[key] for key in items if isinstance(key, str))


__all__ = ["BuildAnswers", "CatalogueOptions"]
