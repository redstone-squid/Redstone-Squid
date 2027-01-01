"""Compose the read models for browser pages from public data and the current session."""

from collections.abc import Sequence
from dataclasses import dataclass, fields, replace
from dataclasses import field as dataclass_field
from decimal import Decimal
from typing import Self

from litestar import Request
from pydantic import BaseModel, Field
from whenever import Instant

from squid.api.i18n import locale_for_request
from squid.api.links import relative_url_for
from squid.api.security import Caller
from squid.api.v1.schemas.builds import BuildDetail, BuildMedia, BuildSchematicOverview, BuildViewer
from squid.api.v1.schemas.schematics import SchematicSummary
from squid.core.accounts.domain.profiles import PublicCreatorProfile
from squid.core.auth.application.viewer import SessionCounts, SessionUser
from squid.core.builds.domain.edit_policy import BuildEditMode
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Build, Entrance, FlyingMachine
from squid.core.catalogue.domain.baseline import ExpectedRestriction, baseline_search_option
from squid.core.collections.saved_filters import SavedFilterDetail
from squid.core.conversations.domain import ConversationTimeline
from squid.core.conversations.reasons import REASONS, ReasonUse
from squid.core.errors import NotFoundError
from squid.core.media.application.build_media import PublishedMediaItem
from squid.core.notifications.domain import RecordSubscriptionFilter, SubscriptionKind, SubscriptionTarget, TagPredicate
from squid.core.permissions.domain.catalogue import (
    BUILD_SCHEMATIC_DOWNLOAD_PRIVATE,
    BUILD_SCHEMATIC_MEASURE_TIMING,
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_RECLASSIFY,
    BUILD_SUBMISSION_REJECT,
)
from squid.core.records.application.doors.any_opening import OpeningRecordDetail
from squid.core.records.application.metrics import PatternExample
from squid.core.records.application.queries import PublicRecordQueryService
from squid.core.records.application.read_models import PublicRecordDetail, RecordViewer
from squid.core.review_queues import REVIEW_QUEUES, pending_counts
from squid.core.submissions.application.reviews import SubmissionDetail
from squid.core.tags.domain import PatternGroup, RecordOperator, TagAuthority, TagSemanticKind, TagValueType
from squid.core.tags.illustrations import PatternIllustration
from squid.core.tags.models import TagDefinition
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import Edition
from squid.runtime import ApiApplication


@dataclass(frozen=True)
class SessionSnapshot:
    user: SessionUser | None
    permissions: tuple[str, ...]
    counts: SessionCounts
    signed_in_at: Instant | None
    """When this browser signed in; irreversible changes need it within ten minutes. Null without a browser session."""

    title_baseline: ExpectedRestriction | None = None
    default_filters: tuple[SavedFilterDetail, ...] = ()
    """The saved filter that opens each listing, for the listings that have one."""


class ReasonOption(BaseModel):
    """A reason staff may give; its title and guidance are in the decision_reason vocabulary."""

    code: str
    uses: list[ReasonUse]
    fields: bool
    """Whether the reason may point at edit-form fields, from `SubmissionView.fields`."""


class FieldOption(BaseModel):
    id: str
    label: str


@dataclass(frozen=True)
class SubmissionView(SubmissionDetail):
    build: BuildDetail | None = None
    """The reviewed revision as a build page. Null once the build has moved past it, as after a decision."""
    conversation: ConversationTimeline | None = None
    """Messages, edits and decisions, with staff notes for staff. Voters read only edits and decisions. Null for a
    reviewer who may not discuss it."""
    reasons: list[ReasonOption] = dataclass_field(default_factory=list)
    """The reasons the viewer may give when rejecting or asking for changes; empty when they may do neither."""
    fields: list[FieldOption] = dataclass_field(default_factory=list)
    """The build's edit-form fields, which reasons and messages may point at; empty when there is no conversation to read."""


@dataclass(frozen=True)
class RecordView(PublicRecordDetail):
    holder: BuildDetail | None = None
    """The sole holder's build page; null for frontier records and records with several holders or none."""


@dataclass(frozen=True)
class TagViewer:
    filter_subscription_id: int | None


class RelatedTag(BaseModel):
    id: int
    slug: str
    name: str = Field(validation_alias="display_name")


class TagFamily(BaseModel):
    key: str
    name: str
    description: str = Field(description="Plain text introducing the family. Each tier carries its own description.")


class PublicTagFields(BaseModel):
    edition: Edition | None
    id: int
    slug: str
    key: str = Field(validation_alias="stable_key")
    name: str = Field(validation_alias="display_name")
    query_name: str | None
    authority: TagAuthority
    kind: TagSemanticKind = Field(validation_alias="semantic_kind")
    value_type: TagValueType
    group: PatternGroup | None = Field(validation_alias="pattern_group")
    applies_to: list[BuildKind]
    restriction_type: str | None
    record_operator: RecordOperator | None
    canonical_unit: str | None
    display_unit: str | None = Field(validation_alias="default_display_unit")
    numeric_step: Decimal | None
    aliases: list[str] = Field(validation_alias="alias_names")
    description: str | None
    build_count: int
    illustration: PatternIllustration | None = None
    example: PatternExample | None = None
    family: TagFamily | None = None

    @staticmethod
    async def load_pictures(rows: Sequence[PublicTagFields], records: PublicRecordQueryService) -> None:
        missing = [row for row in rows if row.kind is TagSemanticKind.PATTERN and row.illustration is None]
        if missing:
            examples = await records.pattern_examples([row.id for row in missing])
            for row in missing:
                row.example = examples.get(row.id)

    @classmethod
    def from_definition(cls, definition: TagDefinition) -> Self:
        result = cls.model_validate(definition, from_attributes=True)
        result.illustration = PatternIllustration.for_definition(definition)
        official = OFFICIAL_TAGS.get(definition.stable_key) if definition.authority is TagAuthority.OFFICIAL else None
        if official is not None and official.kind is TagSemanticKind.RESTRICTION:
            result.description = official.description
            if official.family is not None:
                result.family = TagFamily.model_validate(official.family, from_attributes=True)
        return result


class TagSummary(PublicTagFields):
    broader: list[int] = Field(validation_alias="broader_ids")


class TagDetail(PublicTagFields):
    tiers: list[TagSummary] = Field(default_factory=list)
    implied_tier_ids: list[int] = Field(default_factory=list)
    broader: list[RelatedTag] = Field(validation_alias="broader_tags")
    narrower: list[RelatedTag] = Field(validation_alias="narrower_tags")
    opposite_names: list[str] = Field(
        description="What builds without this tag may have, preferred title wording first."
    )
    rules_anchor: str | None
    revision: int
    viewer: TagViewer | None = None


@dataclass(frozen=True)
class BrowserViews:
    application: ApiApplication
    caller: Caller

    @property
    def account_id(self) -> int | None:
        return self.caller.account_id if self.caller.kind == "account" else None

    async def session(self) -> SessionSnapshot:
        if self.account_id is None:
            return SessionSnapshot(
                user=None,
                permissions=(),
                counts=SessionCounts(0, 0, 0, None),
                signed_in_at=None,
                title_baseline=baseline_search_option(),
            )
        user, counts, permissions = await self.application.viewer_queries.session()
        queues = await pending_counts(self.application, self.caller.context().effective)
        due = sum(queues.get(queue.key, 0) for queue in REVIEW_QUEUES if not queue.backlog)
        counts = replace(counts, review_queue=due if queues else None, review_queues=queues or None)
        defaults = tuple(saved for saved in await self.application.saved_filters.list() if saved.is_default)
        return SessionSnapshot(
            user, permissions, counts, self.caller.browser_signed_in_at, baseline_search_option(), defaults
        )

    async def build(self, build: Build, request: Request) -> BuildDetail:
        """Assemble a build page; the caller must already have checked that the viewer can see `build`."""
        publication = await self.application.build_queries.publication(build)
        titles = await self.application.public_records.build_holdings(build.id)
        attachment_count, primary = await self.application.schematics.public_overview(build.id)
        summary = (
            SchematicSummary.of(
                primary,
                download_url=relative_url_for(
                    request, "build_schematic_content", build_id=build.id, schematic_id=primary.id
                ),
                view_url=relative_url_for(request, "build_schematic_view", build_id=build.id, schematic_id=primary.id),
            )
            if primary is not None
            else None
        )
        featured = await self.application.schematics.featured_for_build(build.id)
        cycle = featured.door_cycle if featured is not None and isinstance(build, Entrance) else None
        successors, changes = await self.application.build_queries.iterations(build)
        detail = replace(
            BuildDetail.from_domain(build, titles),
            record_categories=await self.application.public_records.build_categories(build.id),
            successor_ids=successors,
            measurement_changes=changes,
            approved_at=publication.approved_at,
            submitted_by=publication.submitted_by,
            last_edited=publication.last_edited,
            history_count=publication.history_count,
            vote_session_id=publication.vote_session_id,
            schematics=BuildSchematicOverview(
                count=attachment_count,
                primary=summary,
                door_cycle=cycle,
                timing_disputed=cycle is not None
                and isinstance(build, Entrance)
                and build.pictured.disputed_by(cycle.opening_time, cycle.closing_time),
                starts=featured.starts(build.modes)
                if featured is not None and isinstance(build, FlyingMachine)
                else (),
            ),
        )
        if self.account_id is not None:
            follows, ballot = await self.application.viewer_queries.build_state(build)
            permissions = await self.application.permissions.check(
                self.caller.to_actor(),
                BUILD_SUBMISSION_CREATE,
                BUILD_SUBMISSION_EDIT,
                BUILD_SUBMISSION_RECLASSIFY,
                BUILD_SUBMISSION_REJECT,
                BUILD_SCHEMATIC_DOWNLOAD_PRIVATE,
                BUILD_SCHEMATIC_MEASURE_TIMING,
            )
            allowed = permissions.allowed_nodes
            edit_mode = BuildEditMode.for_build(
                may_submit=BUILD_SUBMISSION_CREATE.name in allowed,
                is_maintainer=build.is_maintainer(self.account_id),
                is_moderator=BUILD_SUBMISSION_EDIT.name in allowed,
                status=build.submission_status,
            )
            may_reject = BUILD_SUBMISSION_REJECT.name in allowed
            # Reviews are decided on the submission, not the build.
            detail = replace(
                detail,
                viewer=BuildViewer(
                    can_edit=edit_mode in {BuildEditMode.DIRECT, BuildEditMode.FIELD_DEPENDENT},
                    edit_mode=edit_mode,
                    can_change_category=BUILD_SUBMISSION_RECLASSIFY.name in allowed,
                    can_merge=may_reject and BUILD_SUBMISSION_EDIT.name in allowed,
                    take_down_reasons=[
                        reason.code
                        for reason in REASONS.values()
                        if may_reject and reason.offered and ReasonUse.TAKE_DOWN in reason.uses
                    ],
                    can_review=False,
                    can_download_private_schematics=BUILD_SCHEMATIC_DOWNLOAD_PRIVATE.name in allowed,
                    can_measure_timing=BUILD_SCHEMATIC_MEASURE_TIMING.name in allowed,
                    followed_account_subscription_ids=follows,
                    ballot=ballot,
                ),
            )
        if media := self.application.published_build_media:
            items = await media.gallery(build)
            detail = replace(
                detail,
                media=[BuildMedia.from_item(item) for item in items],
                preview=PublishedMediaItem.select_preview(items),
            )
        return detail

    async def submission(self, detail: SubmissionDetail, request: Request) -> SubmissionView:
        """Add the conversation, and the reviewed build page while the reviewed revision is still the build's current one.

        A viewer who only votes sees the build or the edit's changes, how each version differs and why
        staff sent any back, but not who submitted it or what anyone wrote.
        """
        build = await self.application.build_queries.get(detail.submission.build_id)
        reviewed = (
            await self.build(build, request) if build is not None and build.revision == detail.review_revision else None
        )
        try:
            conversation = await self.application.conversations.timeline(detail.submission.id)
        except NotFoundError:
            conversation = (
                await self.application.conversations.voter_timeline(detail.submission.id) if detail.as_voter else None
            )
        reasons = (
            [
                ReasonOption(code=reason.code, uses=sorted(reason.uses), fields=reason.fields)
                for reason in REASONS.values()
                if reason.offered
            ]
            if detail.can_reject
            else []
        )
        targets: list[FieldOption] = []
        if build is not None and (detail.can_reject or conversation is not None):
            manifest = await self.application.submission_forms.edit_manifest(locale=locale_for_request(request))
            category = build.category.value
            targets = [FieldOption(id=field.id, label=field.label) for field in manifest.fields_for(category)]
        if detail.as_voter:
            detail = replace(
                detail, facts={}, reviewed_facts={}, changes=detail.changes if detail.submission.kind == "edit" else ()
            )
            reviewed = reviewed and replace(reviewed, submitted_by=None, last_edited=None)
        return SubmissionView(
            **{field.name: getattr(detail, field.name) for field in fields(detail)},
            build=reviewed,
            conversation=conversation,
            reasons=reasons,
            fields=targets,
        )

    async def record(self, detail: PublicRecordDetail, version: str, request: Request) -> RecordView:
        """Add the sole holder's build page and the viewer's follow of the record in the `version` scope."""
        view = RecordView(**{field.name: getattr(detail, field.name) for field in fields(detail) if field.init})
        if len(detail.holder_builds) == 1 and detail.frontier is None:
            build = await self.application.build_queries.get_public(detail.holder_builds[0].id)
            view = replace(view, holder=await self.build(build, request))
        if self.account_id is None:
            return view
        sub = await self.application.viewer_queries.record_subscription(
            detail.record_id, version, detail.release.version_id if detail.release else None
        )
        return replace(view, viewer=RecordViewer(sub))

    async def opening_record(self, detail: OpeningRecordDetail, version: str) -> OpeningRecordDetail:
        """Add the viewer's follow of a saved record in the `version` scope."""
        if self.account_id is None:
            return detail
        sub = await self.application.viewer_queries.record_subscription(
            detail.record_id, version, detail.category.version_id
        )
        return replace(detail, viewer=RecordViewer(sub))

    async def creator(self, profile: PublicCreatorProfile) -> PublicCreatorProfile:
        if self.account_id is None:
            return profile
        canonical = profile.canonical_public_id or profile.public_id
        viewer = await self.application.viewer_queries.creator(canonical)
        return replace(profile, viewer=viewer)

    async def tag(self, definition: TagDefinition) -> TagDetail:
        detail = TagDetail.from_definition(definition)
        if detail.family:
            tiers, detail.implied_tier_ids = await self.application.tags.restriction_family(definition)
            detail.tiers = [TagSummary.from_definition(tier) for tier in tiers]
        await TagDetail.load_pictures([detail], self.application.public_records)
        if self.account_id is not None:
            record_filter = RecordSubscriptionFilter(tags=(TagPredicate(definition.id),))
            sub = await self.application.viewer_queries.subscription(
                SubscriptionTarget(SubscriptionKind.RECORD_FILTER, record_filter=record_filter)
            )
            detail.viewer = TagViewer(sub)
        return detail
