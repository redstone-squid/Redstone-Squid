"""Why staff asked for changes, rejected a submission or took a build down.

Only codes and targets are stored, so each reader sees a reason in their own language.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from squid.core.builds.domain.models import BuildKind
from squid.core.builds.form import build_edit_manifest
from squid.core.builds.models import Build
from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid_i18n import Text


class ReasonUse(StrEnum):
    """A decision that gives reasons."""

    REQUEST_CHANGES = "request_changes"
    REJECT = "reject"
    TAKE_DOWN = "take_down"


@dataclass(frozen=True, slots=True)
class Reason:
    code: str
    title: Text
    guidance: Text
    """What the author can do about it."""
    uses: frozenset[ReasonUse]
    fields: bool = False
    """Whether staff may point at the edit-form fields to fix."""
    system: bool = False
    """Recorded by Squid itself, such as a vote outcome; staff cannot choose it."""
    retired: bool = False
    """No longer offered, but still shown where it was given."""

    @property
    def offered(self) -> bool:
        return not self.system and not self.retired


_CHANGE = frozenset({ReasonUse.REQUEST_CHANGES, ReasonUse.REJECT})
_REMOVE = frozenset({ReasonUse.REJECT, ReasonUse.TAKE_DOWN})

REASONS: Mapping[str, Reason] = {
    reason.code: reason
    for reason in (
        Reason(
            "missing_evidence",
            tr(t"reason-missing-evidence = Missing evidence"),
            tr(
                t"reason-missing-evidence-guidance = Add a video, a schematic or a source link that shows the build working."
            ),
            _CHANGE,
            fields=True,
        ),
        Reason(
            "details",
            tr(t"reason-details = Wrong details"),
            tr(t"reason-details-guidance = Correct or complete the build's details."),
            _CHANGE | {ReasonUse.TAKE_DOWN},
            fields=True,
        ),
        Reason(
            "incomplete",
            tr(t"reason-incomplete = Incomplete details"),
            tr(t"reason-incomplete-guidance = Fill in the details listed so reviewers can check the build."),
            _CHANGE,
            fields=True,
            retired=True,
        ),
        Reason(
            "media",
            tr(t"reason-media = Unreadable media"),
            tr(t"reason-media-guidance = Upload the images or videos again in a supported format."),
            _CHANGE,
            fields=True,
            retired=True,
        ),
        Reason(
            "measurement",
            tr(t"reason-measurement = Measurements need checking"),
            tr(t"reason-measurement-guidance = Measure the listed values again in game and correct them."),
            _CHANGE,
            fields=True,
            retired=True,
        ),
        Reason(
            "category",
            tr(t"reason-category = Wrong category"),
            tr(t"reason-category-guidance = Move the build to the category and restrictions it belongs in."),
            _CHANGE | {ReasonUse.TAKE_DOWN},
            fields=True,
            retired=True,
        ),
        Reason(
            "rules",
            tr(t"reason-rules = Not allowed"),
            tr(t"reason-rules-guidance = Read the rules before you submit again."),
            _REMOVE,
        ),
        Reason(
            "not_a_build",
            tr(t"reason-not-a-build = Not a working build"),
            tr(t"reason-not-a-build-guidance = Only submit builds that exist and work."),
            _REMOVE,
            retired=True,
        ),
        Reason(
            "conduct",
            tr(t"reason-conduct = Breaks community rules"),
            tr(t"reason-conduct-guidance = Read the community rules before submitting again."),
            _REMOVE,
            retired=True,
        ),
        Reason(
            "duplicate",
            tr(t"reason-duplicate = Duplicate"),
            tr(t"reason-duplicate-guidance = This build is already in the catalogue, and its credits were kept."),
            frozenset({ReasonUse.REJECT}),
            system=True,
        ),
        Reason(
            "community_vote",
            tr(t"reason-community-vote = Community vote"),
            tr(t"reason-community-vote-guidance = Voters did not approve this build."),
            frozenset({ReasonUse.REJECT}),
            system=True,
        ),
        Reason(
            "no_response",
            tr(t"reason-no-response = No response"),
            tr(
                t"reason-no-response-guidance = The requested changes were not made in time. You can submit the build again."
            ),
            frozenset({ReasonUse.REJECT}),
            system=True,
        ),
        Reason(
            "other",
            tr(t"reason-other = Other"),
            tr(t"reason-other-guidance = See the reviewer's message."),
            frozenset(ReasonUse),
        ),
    )
}

VOTER_REASONS = tuple(
    reason
    for reason in REASONS.values()
    # Voters cannot write the message that `other` needs.
    if ReasonUse.REJECT in reason.uses and reason.offered and reason.code != "other"
)
"""The reasons a voter may give for denying a build or edit."""


def suggested_reasons(build: Build, *, has_schematic: bool, timing_disputed: bool = False) -> tuple[str, ...]:
    """Reasons to ask for changes that match what `build` visibly lacks, for a form to preselect.

    These are the gaps the review inbox flags, and a simulated timing that disagrees. Staff still choose; a suggestion is only a start.
    """
    gaps = {
        "missing_evidence": not (build.links or build.source_messages or has_schematic)
        or bool(build.extra_info.get("attachment_failures")),
        "details": not build.credits or build.lacks_size or build.pictured_size.volume_conflict or timing_disputed,
    }
    return tuple(code for code, missing in gaps.items() if missing)


class ReasonChoice(BaseModel):
    """A reason given for one decision, with the fields or build it points at."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    fields: list[str] = Field(default_factory=list, max_length=20)
    build_id: int | None = Field(default=None, gt=0)

    @property
    def reason(self) -> Reason:
        return REASONS[self.code]


def check_reasons(
    choices: Sequence[ReasonChoice],
    use: ReasonUse,
    message: str | None,
    *,
    category: BuildKind,
    system: bool = False,
) -> tuple[ReasonChoice, ...]:
    """Validate the reasons for one decision on a build in `category`.

    Requesting changes needs at least one reason, and `other` needs a message. A reason may point
    at the category's edit-form fields, and only `duplicate` names a build. `system` admits the
    reasons Squid records itself.

    Raises:
        ValidationError: A reason is unknown, repeated, unavailable for `use`, or badly targeted.
    """
    if use is ReasonUse.REQUEST_CHANGES and not choices:
        raise ValidationError(tr(t"reason-required = Give at least one reason."))
    known = frozenset(field.id for field in build_edit_manifest().fields_for(category.value))
    seen: dict[str, ReasonChoice] = {}
    for choice in choices:
        reason = REASONS.get(choice.code)
        if (
            reason is None
            or use not in reason.uses
            or reason.retired
            or (reason.system and not system)
            or choice.code in seen
        ):
            raise ValidationError(tr(t"reason-unavailable = That reason cannot be given here."))
        if (choice.fields and not reason.fields) or not known.issuperset(choice.fields):
            raise ValidationError(tr(t"reason-fields = That reason cannot point at those fields."))
        if (choice.build_id is not None) != (choice.code == "duplicate"):
            raise ValidationError(tr(t"reason-build = Only a duplicate names another build."))
        seen[choice.code] = choice
    if "other" in seen and not (message or "").strip():
        raise ValidationError(tr(t"reason-other-message = Explain the reason in a message."))
    return tuple(seen.values())
