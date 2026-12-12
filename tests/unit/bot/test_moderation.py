from typing import Any

from whenever import Instant

import squid_ui.ext.discord as sd
from squid.bot.moderation import MergePreview, ReviewInbox
from squid.bot.utils.permissions import Grants
from squid.core.builds.application.moderation import DuplicatePair, Inbox, Queue, ReviewItem
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.models import Door
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_LIST,
)


def _door(key: int) -> Door:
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
        submission_time=Instant.parse_iso("2026-01-02T10:00:00Z"),
        extra_info={
            "attachment_failures": [{"stage": "download", "attachment_id": "1", "filename": "x", "detail": "missing"}]
        },
    )


async def test_moderator_can_reverse_the_merge_direction_or_cancel_without_writing() -> None:
    screen = MergePreview(DuplicatePair(_door(5), _door(9)))
    async with sd.testing.stage(screen, user_id=42) as ui:
        assert "Keep #5" in "\n".join(ui.texts())
        await ui.press("swap")
        assert "Withdraw #5" in "\n".join(ui.texts())
        await ui.press("cancel")
        assert "Merge cancelled." in "\n".join(ui.texts())


async def test_review_inbox_fits_all_actions_and_flags_missing_evidence() -> None:
    async def allow(_node: Any) -> bool:
        return True

    grants = Grants(
        frozenset({BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_REJECT, BUILD_SUBMISSION_VIEW_PENDING, REPORT_LIST}), allow
    )
    items = tuple(ReviewItem(_door(i), no_evidence=True, mirror_failed=True, matches=(10, 12)) for i in range(1, 5))
    inbox = ReviewInbox(Inbox(Queue.DUPLICATE, items, 7, 0), grants)
    async with sd.testing.stage(inbox, user_id=42) as ui:
        text = "\n".join(ui.texts())
        assert "No source, link or schematic" in text
        assert "42 blocks reported, 64 from dimensions" in text
        assert "Swift 4" in text
