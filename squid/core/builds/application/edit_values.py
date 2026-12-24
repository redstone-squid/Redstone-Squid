"""The editable state of a saved build, and the JSON documents that edit it."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Self

from pydantic import TypeAdapter
from pydantic import ValidationError as PydanticValidationError

from squid.core.builds.application.input import normalize_extender_orientation
from squid.core.builds.domain import (
    BuildCategory,
    BuildSpec,
    MediaLink,
    ShowcaseTag,
    UnresolvedTags,
    read_showcase_tags,
)
from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims
from squid.core.builds.domain.tags import RESTRICTION_FIELDS
from squid.core.builds.models import Build
from squid.core.edits.domain import EditValues
from squid.core.errors import JSONValue, ValidationError
from squid.core.submissions.domain.build_edit import DraftFileEdit
from squid.core.tags.domain import TagSemanticKind, assignment_value

DRAFT_FILE_EDIT = TypeAdapter(DraftFileEdit)

type BuildChange = tuple[str, JSONValue, JSONValue]
"""A changed field's name with its JSON value before and after."""


@dataclass(frozen=True, slots=True)
class BuildState:
    """What an edit can change on a saved build.

    Beside the spec, showcase tags need the tag catalogue to apply, and `verified` records
    whether a person has checked details that were imported automatically. Verifying cannot
    be undone by an edit.

    The state's `document` is the edit vocabulary: the spec's JSON with `showcase_tags` and
    `details_verified` beside it. An edit supplies some of its keys.
    """

    spec: BuildSpec
    showcase_tags: tuple[ShowcaseTag, ...] = ()
    verified: bool = True
    record_eligible: bool = True
    new_community_tags: tuple[CommunityTag, ...] = ()

    @classmethod
    def of(cls, build: Build) -> Self:
        return cls(
            build.spec(),
            tuple(
                ShowcaseTag(assignment.definition.stable_key, assignment_value(assignment.value))
                for assignment in build.tags
                if assignment.definition.semantic_kind is TagSemanticKind.SHOWCASE
            ),
            not build.ai_generated,
            build.record_eligible,
            CommunityTag.read(build.extra_info.get("new_community_tags", [])),
        )

    def document(self) -> dict[str, JSONValue]:
        return self.spec.to_json() | {
            "showcase_tags": [tag.to_json() for tag in self.showcase_tags],
            "details_verified": self.verified,
            "record_eligible": self.record_eligible,
            "new_community_tags": [tag.document() for tag in self.new_community_tags],
        }

    def values(self) -> EditValues:
        return EditValues.of(self.document())

    def edited(self, changes: Mapping[str, JSONValue]) -> Self:
        """Apply some keys of an edit document.

        A new `category` is applied first and drops the details it does not share, so `details`
        holds fields of the new category.

        `details` may hold only the detail fields that change. An extender's orientation
        accepts the short forms `normalize_extender_orientation` does. A restriction or pattern
        list replaces the unresolved names of its kind too, unless `unresolved` is supplied.

        Raises:
            ValidationError: If a key is unknown or the category does not exist, a value has the wrong
                shape, or `details` names a field the category does not have.
        """
        document = self.document()
        if (category := changes.get("category", document["category"])) != document["category"]:
            if category not in BuildCategory:
                message = f"Unknown build category: {category}"
                raise ValidationError(message)
            return self.recategorized(BuildCategory(category)).edited(changes)
        if unknown := sorted(changes.keys() - document.keys()):
            message = "Unknown or uneditable build fields: {fields}".format(fields=", ".join(unknown))
            raise ValidationError(message)
        eligible = changes.get("record_eligible", self.record_eligible)
        if not isinstance(eligible, bool):
            message = "record_eligible must be true or false."
            raise ValidationError(message)
        verified = changes.get("details_verified", self.verified)
        if not isinstance(verified, bool):
            message = "details_verified must be true or false."
            raise ValidationError(message)
        details = document["details"]
        if "details" in changes and changes["details"] != details:
            supplied = changes["details"]
            if not isinstance(supplied, dict) or not isinstance(details, dict) or supplied.keys() - details.keys():
                message = "Details must be an object with fields of this category."
                raise ValidationError(message)
            if isinstance(orientation := supplied.get("orientation"), str) and "extension_length" in details:
                supplied = supplied | {"orientation": normalize_extender_orientation(orientation)}
            details = details | supplied
        merged = document | dict(changes) | {"details": details}
        try:
            decoded = BuildSpec.from_json({key: merged[key] for key in self.spec.to_json()})
        except PydanticValidationError as error:
            raise ValidationError(str(error)) from error
        # Untouched fields keep their values, which JSON does not carry whole, such as the
        # identities of stored credits.
        spec = replace(self.spec, **{name: getattr(decoded, name) for name in changes if hasattr(decoded, name)})
        if any(not MediaLink.is_web_url(link.url) for link in spec.links if link not in self.spec.links):
            # The form checks only the kinds of link it can edit.
            message = "Each link needs a web URL."
            raise ValidationError(message)
        if changes.get("compatibility") is not None:
            # Full undo documents carry both the declaration and its resolved versions.
            if "versions" not in changes:
                spec = replace(spec, versions=(), version_spec=None)
        elif {"versions", "version_spec"} & changes.keys():
            spec = replace(spec, compatibility=None)
            if (
                "versions" not in changes
                and spec.version_spec
                and spec.version_spec.strip().casefold() in {"java", "bedrock"}
            ):
                edition = "Bedrock" if spec.version_spec.strip().casefold() == "bedrock" else "Java"
                spec = replace(spec, compatibility=BuildCompatibility((EditionClaims(edition),)), versions=())
        replaced = changes.keys() & {*RESTRICTION_FIELDS, "patterns"}
        if replaced and "unresolved" not in changes:
            # Saving resolves unresolved names again with the listed ones, which would bring a
            # removed name back.
            spec = replace(
                spec,
                unresolved=UnresolvedTags(
                    restrictions=tuple(pair for pair in spec.unresolved.restrictions if pair[0] not in replaced),
                    patterns=() if "patterns" in replaced else spec.unresolved.patterns,
                    showcase=spec.unresolved.showcase,
                ),
            )
        showcase_tags = read_showcase_tags(merged["showcase_tags"])
        return type(self)(
            spec, showcase_tags, self.verified or verified, eligible, CommunityTag.read(merged["new_community_tags"])
        )

    def recategorized(self, category: BuildCategory) -> Self:
        return replace(self, spec=self.spec.with_category(category))

    def diff(self, other: BuildState) -> dict[str, JSONValue]:
        """The edit document that turns this state into `other`.

        Changed details are sent whole, and changed tag lists with the unresolved names.
        """
        mine, theirs = self.document(), other.document()
        changed = {key for key, value in theirs.items() if mine[key] != value}
        if "compatibility" in changed:
            if other.spec.compatibility is None:
                changed.remove("compatibility")
            else:
                changed -= {"versions", "version_spec"}
        if changed & {*RESTRICTION_FIELDS, "patterns"}:
            changed.add("unresolved")
        return {key: theirs[key] for key in changed}

    def changes_to(self, other: BuildState) -> tuple[BuildChange, ...]:
        """The fields that differ, sorted by name. Detail fields are listed under their own names."""
        previous, proposed = _flat(self.document()), _flat(other.document())
        return tuple(
            (key, previous.get(key), proposed.get(key))
            for key in sorted(previous.keys() | proposed.keys())
            if previous.get(key) != proposed.get(key)
        )


def _flat(document: dict[str, JSONValue]) -> dict[str, JSONValue]:
    details = document.pop("details", None)
    return document | (details if isinstance(details, dict) else {})
