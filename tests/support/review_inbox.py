"""A sample staff review screen for the preview and the gallery."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, create_autospec
from uuid import UUID

from whenever import Instant

from squid.bot.moderation import ReviewInbox
from squid.core.accounts.application import AccountService
from squid.core.actors import ActingContext, UserActor
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.moderation import PAGE_SIZE, BuildModeration, Inbox, ReviewItem
from squid.core.builds.application.review_groups import CleanupQuestion
from squid.core.builds.application.tag_review import MappingResult, OneOffName, ReviewedName, TagReview
from squid.core.builds.application.tag_suggestions import PostExcerpt
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.models import Door
from squid.core.pagination import PageSelector, offset_page
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    ACCOUNT_CLAIM_LIST,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_LIST,
    REPORT_RESOLVE,
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_LIST,
    TAG_PROPOSAL_REJECT,
)
from squid.core.reports.application import CatalogueReports, ReportCase
from squid.core.reports.domain import ReportKind
from squid.core.reports.models import CatalogueReport, ReportGroup
from squid.core.submissions.application.reviews import (
    ReviewedSubmission,
    ReviewReason,
    SubmissionStatus,
    SubmissionSummary,
)
from squid.core.tags.application.services import TagService
from tests.support.discord import FakeClient
from tests.support.grants import grants
from tests.support.services import bot_application
from tests.support.tags import official_tag


def sample_door(key: int) -> Door:
    return Door(
        id=key,
        submission_status=BuildStatus.APPROVED,
        submitter_account_id=1,
        orientation="Door",
        door_width=2,
        door_height=2,
        display_name=f"Swift {key}",
        width=4,
        height=4,
        depth=4,
        reported_volume=42,
        credits=name_credits(["Alex", "Sam"]),
        extra_info={
            "attachment_failures": [{"stage": "download", "attachment_id": "1", "filename": "x", "detail": "missing"}]
        },
    )


def review_inbox() -> ReviewInbox:
    """Staff with every grant, and work in each queue."""
    doors = [sample_door(key) for key in range(1, 8)]
    doors[-1].scaling = ExpandableDoor()
    asked = CleanupQuestion(question="Decide whether the floor counts towards the volume.")
    items = [
        ReviewItem(door, position, (asked,) if position == 1 else (), (12,) if position == 2 else ())
        for position, door in enumerate(doors, start=1)
    ]
    moderation = AsyncMock(spec=BuildModeration)
    moderation.attachments = AsyncMock()
    moderation.inbox.side_effect = lambda queue, offset: Inbox(
        queue, tuple(items[offset : offset + PAGE_SIZE]), len(items), offset
    )
    submissions = [
        ReviewedSubmission(
            SubmissionSummary(
                UUID(int=key),
                key,
                f"Swift {key}",
                "edit" if key == 2 else "new_build",
                SubmissionStatus.PENDING,
                datetime(2026, 12, key, tzinfo=UTC),
                published=key == 2,
                decided_revision=None,
            ),
            reason,
        )
        for key, reason in enumerate((ReviewReason.VOTE, ReviewReason.REPLY, ReviewReason.DECISION), start=1)
    ]
    viewer = AsyncMock(spec=ViewerQueries)
    viewer.reviewed_submissions.side_effect = lambda _view, selector, size: offset_page(
        submissions, offset=selector.offset, page_size=size
    )
    queries = AsyncMock(spec=BuildQueryService)
    queries.get_summaries.return_value = []

    report = CatalogueReport(build_id=1, kind=ReportKind.INVALID, note="Just a meme", reporter_id=None)
    report.created_at = Instant.from_utc(2026, 12, 1)
    case = ReportCase(ReportGroup(1, None, ReportKind.INVALID, (report,)), doors[0], None, {})
    reports = create_autospec(CatalogueReports, instance=True)
    reports.inbox_case.side_effect = lambda offset: (case if offset == 0 else None, False)
    accounts = AsyncMock(spec=AccountService)
    accounts.claim_review_page.return_value = offset_page([], offset=0, page_size=5)

    def names(rows: list[Any]) -> Any:
        async def page(selector: PageSelector, page_size: int, **_: object) -> Any:
            return offset_page(rows, offset=selector.offset, page_size=page_size)

        return page

    tag_review = AsyncMock(spec=TagReview)
    shared = [ReviewedName("restriction", "Seemless", 4, (3, 2, 1)), ReviewedName("showcase", "Compact", 2, (2, 1))]
    one_offs = [
        OneOffName("restriction", "Full-seamles", 5, ("full",), PostExcerpt("3x3 door, ", "full-seamles", ", fast"))
    ]

    def decide(name: str) -> MappingResult:
        shared[:] = [row for row in shared if row.name != name]
        one_offs[:] = [row for row in one_offs if row.name != name]
        return MappingResult((), ())

    tag_review.map.side_effect = lambda _kind, name, _tag: decide(name)
    tag_review.drop.side_effect = lambda _kind, name: decide(name)
    tag_review.approve.side_effect = lambda name, _proposal: decide(name)
    tag_review.page.side_effect = names(shared)
    tag_review.one_offs.side_effect = names(one_offs)
    full = official_tag("Full Seamless", "wiring-placement")
    full.stable_key = "full"
    tags = AsyncMock(spec=TagService)
    tags.public_definitions.return_value = [full]

    actor = UserActor(account_id=1, is_bot_owner=True)
    return ReviewInbox(
        FakeClient.serving(
            bot_application(
                build_moderation=moderation,
                viewer_queries=viewer,
                build_queries=queries,
                catalogue_reports=reports,
                accounts=accounts,
                tag_review=tag_review,
                tags=tags,
                permissions=AsyncMock(spec=PermissionService),
            )
        ),
        ActingContext.direct(actor),
        AsyncMock(return_value=actor),
        grants=grants(
            BUILD_SUBMISSION_EDIT,
            BUILD_SUBMISSION_REJECT,
            BUILD_SUBMISSION_VIEW_PENDING,
            REPORT_LIST,
            REPORT_RESOLVE,
            ACCOUNT_CLAIM_LIST,
            TAG_PROPOSAL_LIST,
            TAG_PROPOSAL_APPROVE,
            TAG_PROPOSAL_REJECT,
        ),
        waiting={"submissions": 3, "attention": 1, "reports": 1, "claims": 0},
    )
