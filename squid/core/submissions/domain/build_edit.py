"""The source revision retained by a draft editing a saved build."""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from squid.core.errors import JSONValue
from squid.core.schematics.domain.flight import Launch
from squid.core.submissions.domain.finalization import SchematicRightsPolicy, SubmissionSchematicVisibility


@dataclass(frozen=True, slots=True)
class SchematicSharingChange:
    """A new sharing policy for a schematic the build already has.

    A reviewer-only policy withdraws the file from the public but keeps it for reviewers. The
    others publish it, to view or to download under a license, and only the person who
    supplied the file or last published it may choose them.
    """

    schematic_id: int
    policy: SchematicRightsPolicy


@dataclass(frozen=True, slots=True)
class SchematicLaunchChange:
    """Every way to start a flying machine the build already has, replacing those given before."""

    schematic_id: int
    launches: tuple[Launch, ...]


@dataclass(frozen=True, slots=True)
class EditFileSelection:
    """Published attachments to remove, sharing changes for kept schematics, and the
    distribution grant for newly uploaded ones."""

    remove_media: tuple[UUID, ...] = ()
    remove_schematics: tuple[int, ...] = ()
    schematic_policy: SchematicRightsPolicy = SchematicRightsPolicy(
        SubmissionSchematicVisibility.REVIEWER_ONLY, None, rights_attested=False
    )
    sharing: tuple[SchematicSharingChange, ...] = ()
    launches: tuple[SchematicLaunchChange, ...] = ()


@dataclass(frozen=True, slots=True)
class DraftFileEdit:
    """The exact files frozen when a draft is submitted for review."""

    draft_id: UUID
    media: tuple[UUID, ...]
    schematics: tuple[UUID, ...]
    primary: UUID | None
    selection: EditFileSelection


@dataclass(frozen=True, slots=True)
class DraftEditResult:
    build_id: int
    revision: int
    review_vote_id: int | None
    submission_id: UUID | None = None
    """The submission to follow: a proposed edit's, or the pending build's own."""


@dataclass(frozen=True, slots=True)
class DraftEditSource:
    """The saved build an edit draft started from, as answers to the form of the draft's category.

    `category` is the build's own category when the draft moves it to another one.
    `submission_id` is the submission the build is reviewed in, while it is pending.
    """

    build_id: int
    revision: int
    answers: dict[str, JSONValue]
    result: DraftEditResult | None = None
    category: str | None = None
    submission_id: UUID | None = None

    def rebase(self, answers: Mapping[str, JSONValue], newer: DraftEditSource) -> dict[str, JSONValue]:
        """Carry the draft's changes onto a newer source.

        A field changed both here and in `newer` takes the newer value, so the draft
        never silently overwrites someone else's edit. Changes to fields `newer` lacks are dropped.
        """
        rebased = dict(newer.answers)
        for key in newer.answers:
            mine, base = answers.get(key), self.answers.get(key)
            if mine == base or newer.answers.get(key) != base:
                continue
            if key in answers:
                rebased[key] = mine
            else:
                rebased.pop(key, None)
        return rebased
