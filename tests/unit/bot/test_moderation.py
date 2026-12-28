from typing import Any
from unittest.mock import AsyncMock

from whenever import Instant

import squid_ui.ext.discord as sd
from squid.bot.moderation import MergePreview, ReviewInbox
from squid.bot.utils.permissions import Grants
from squid.core.builds.application.moderation import BuildModeration, DuplicatePair, Inbox, Queue, ReviewItem
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.door_form import ExpandableDoor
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
        assert ui.has_text("Keep #5")
        await ui.press("swap")
        assert ui.has_text("Withdraw #5")
        await ui.press("cancel")
        assert ui.has_text("Merge cancelled.")


async def test_review_inbox_fits_all_actions_and_flags_missing_evidence() -> None:
    async def allow(_node: Any) -> bool:
        return True

    grants = Grants(
        frozenset({BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_REJECT, BUILD_SUBMISSION_VIEW_PENDING, REPORT_LIST}), allow
    )
    doors = [_door(i) for i in range(1, 8)]
    doors[-1].scaling = ExpandableDoor()
    items = tuple(ReviewItem(door, no_evidence=True, mirror_failed=True, matches=(10, 12)) for door in doors)
    moderation = AsyncMock(spec=BuildModeration)
    moderation.inbox.side_effect = lambda queue, offset: Inbox(queue, items[offset : offset + 4], 7, offset)
    inbox = ReviewInbox(moderation, Inbox(Queue.DUPLICATE, items[:4], 7, 0), grants)
    async with sd.testing.stage(inbox, user_id=42) as ui:
        assert ui.has_text("No source, link or schematic")
        assert ui.has_text("42 blocks reported, 64 from dimensions")
        assert ui.has_text("Swift 4")
        await ui.press("duplicate-pages.next")
        assert ui.has_text("Swift 7")
        assert ui.has_text("No usable opening formula · Unknown volume")
        moderation.inbox.assert_awaited_once_with(Queue.DUPLICATE, 4)
