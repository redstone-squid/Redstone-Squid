"""Compose the read models for browser pages from public data and the current session."""

from dataclasses import dataclass, fields, replace
from decimal import Decimal

from litestar import Request
from pydantic import BaseModel, Field
from whenever import Instant

from squid.api.links import relative_url_for
from squid.api.security import Caller
from squid.api.v1.schemas.builds import BuildDetail, BuildMedia, BuildSchematicOverview, BuildViewer
from squid.api.v1.schemas.schematics import SchematicSummary
from squid.core.accounts.domain.profiles import PublicCreatorProfile
from squid.core.auth.application.viewer import SessionCounts, SessionUser
from squid.core.builds.domain.edit_policy import BuildEditMode
from squid.core.builds.models import Build
from squid.core.catalogue.domain.baseline import BaselineRestriction, baseline_search_option
from squid.core.media.application.build_media import GalleryBuild, PublishedMediaItem
from squid.core.notifications.domain import RecordSubscriptionFilter, SubscriptionKind, SubscriptionTarget, TagPredicate
from squid.core.permissions.domain.catalogue import (
    BUILD_SCHEMATIC_DOWNLOAD_PRIVATE,
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_EDIT,
)
from squid.core.records.application.read_models import PublicRecordDetail, RecordViewer
from squid.core.submissions.application.reviews import SubmissionDetail
from squid.core.tags.domain import RecordOperator, TagAuthority, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.core.versions.domain import Edition
from squid.runtime import ApiApplication


@dataclass(frozen=True)
class SessionSnapshot:
    user: SessionUser | None
    permissions: tuple[str, ...]
    counts: SessionCounts
    signed_in_at: Instant | None
    """When this browser signed in; irreversible changes need it within ten minutes. Null without a browser session."""

    title_baseline: BaselineRestriction | None = None


@dataclass(frozen=True)
class SubmissionView(SubmissionDetail):
    build: BuildDetail | None = None
    """The reviewed revision as a build page. Null once the build has moved past it, as after a decision."""


@dataclass(frozen=True)
class RecordView(PublicRecordDetail):
    holder_media: tuple[BuildMedia, ...] = ()
    """The gallery of the record's holder, empty when the record has several holders or none."""


@dataclass(frozen=True)
class TagViewer:
    filter_subscription_id: int | None


class TagSummary(BaseModel):
    edition: Edition | None
    id: int
    slug: str
    key: str = Field(validation_alias="stable_key")
    name: str = Field(validation_alias="display_name")
    query_name: str | None
    authority: TagAuthority
    kind: TagSemanticKind = Field(validation_alias="semantic_kind")
    value_type: TagValueType
    restriction_type: str | None
    record_operator: RecordOperator | None
    canonical_unit: str | None
    display_unit: str | None = Field(validation_alias="default_display_unit")
    numeric_step: Decimal | None
    aliases: list[str] = Field(validation_alias="alias_names")
    description: str | None
    build_count: int
    record_count: int = Field(
        description=(
            "Current all-time records whose title has exactly this tag. Unlike the records list's tag filter, "
            "a tag does not count records that have only its subtypes."
        )
    )

    @classmethod
    def from_definition(cls, definition: TagDefinition) -> TagSummary:
        return cls.model_validate(definition, from_attributes=True)


class TagDetail(TagSummary):
    opposite_names: list[str] = Field(description="Names for the absence of this tag, preferred title wording first.")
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
        return SessionSnapshot(user, permissions, counts, self.caller.browser_signed_in_at, baseline_search_option())

    async def build(self, build: Build, request: Request) -> BuildDetail:
        """Assemble a build page; the caller must already have checked that the viewer can see `build`."""
        publication = await self.application.build_queries.publication(build)
        titles = await self.application.public_records.build_titles(build.id)
        attachments = await self.application.schematics.list_public_for_build(build.id)
        primary = next((item for item in attachments if item.is_primary), None)
        summary = (
            SchematicSummary.from_domain(
                primary,
                download_url=relative_url_for(
                    request, "build_schematic_content", build_id=build.id, schematic_id=primary.id
                ),
            )
            if primary is not None
            else None
        )
        successors, changes = await self.application.build_queries.iterations(build)
        detail = replace(
            BuildDetail.from_domain(build, titles),
            successor_ids=successors,
            measurement_changes=changes,
            approved_at=publication.approved_at,
            submitted_by=publication.submitted_by,
            last_edited=publication.last_edited,
            history_count=publication.history_count,
            vote_session_id=publication.vote_session_id,
            schematics=BuildSchematicOverview(count=len(attachments), primary=summary),
        )
        if self.account_id is not None:
            follows, ballot = await self.application.viewer_queries.build_state(build)
            permissions = await self.application.permissions.check(
                self.caller.to_actor(), BUILD_SUBMISSION_CREATE, BUILD_SUBMISSION_EDIT, BUILD_SCHEMATIC_DOWNLOAD_PRIVATE
            )
            allowed = permissions.allowed_nodes
            edit_mode = BuildEditMode.for_build(
                may_submit=BUILD_SUBMISSION_CREATE.name in allowed,
                is_maintainer=build.is_maintainer(self.account_id),
                is_moderator=BUILD_SUBMISSION_EDIT.name in allowed,
                status=build.submission_status,
            )
            # Reviews are decided on the submission, not the build.
            detail = replace(
                detail,
                viewer=BuildViewer(
                    can_edit=edit_mode in {BuildEditMode.DIRECT, BuildEditMode.FIELD_DEPENDENT},
                    edit_mode=edit_mode,
                    can_review=False,
                    can_download_private_schematics=BUILD_SCHEMATIC_DOWNLOAD_PRIVATE.name in allowed,
                    followed_account_subscription_ids=follows,
                    ballot=ballot,
                ),
            )
        if self.application.published_build_media:
            items = await self._gallery(build)
            detail = replace(
                detail,
                media=[BuildMedia.from_item(item) for item in items],
                preview=PublishedMediaItem.select_preview(items),
            )
        return detail

    async def _gallery(self, build: GalleryBuild) -> list[PublishedMediaItem]:
        """Return retained uploads and linked media, or only linked media without the media service."""
        if media := self.application.published_build_media:
            return await media.gallery(build)
        return PublishedMediaItem.linked(build)

    async def submission(self, detail: SubmissionDetail, request: Request) -> SubmissionView:
        """Add the reviewed build page while the reviewed revision is still the build's current one."""
        build = await self.application.build_queries.get(detail.submission.build_id)
        reviewed = (
            await self.build(build, request) if build is not None and build.revision == detail.review_revision else None
        )
        return SubmissionView(**{field.name: getattr(detail, field.name) for field in fields(detail)}, build=reviewed)

    async def record(self, detail: PublicRecordDetail, version: str) -> RecordView:
        """Add the sole holder's gallery and the viewer's follow of the record in the `version` scope."""
        view = RecordView(**{field.name: getattr(detail, field.name) for field in fields(detail) if field.init})
        if len(detail.holder_builds) == 1:
            holder = await self.application.build_queries.get_public_links(detail.holder_builds[0].id)
            view = replace(view, holder_media=tuple(BuildMedia.from_item(item) for item in await self._gallery(holder)))
        if self.account_id is None:
            return view
        sub = await self.application.viewer_queries.subscription(
            SubscriptionTarget(SubscriptionKind.RECORD, record_id=detail.record_id, record_scope=version)
        )
        return replace(view, viewer=RecordViewer(sub))

    async def creator(self, profile: PublicCreatorProfile) -> PublicCreatorProfile:
        if self.account_id is None:
            return profile
        canonical = profile.canonical_public_id or profile.public_id
        viewer = await self.application.viewer_queries.creator(canonical)
        return replace(profile, viewer=viewer)

    async def tag(self, definition: TagDefinition) -> TagDetail:
        detail = TagDetail.model_validate(definition, from_attributes=True)
        if self.account_id is not None:
            record_filter = RecordSubscriptionFilter(tags=(TagPredicate(definition.id),))
            sub = await self.application.viewer_queries.subscription(
                SubscriptionTarget(SubscriptionKind.RECORD_FILTER, record_filter=record_filter)
            )
            detail.viewer = TagViewer(sub)
        return detail
