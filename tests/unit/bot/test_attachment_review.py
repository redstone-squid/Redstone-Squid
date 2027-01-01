from unittest.mock import Mock
from uuid import uuid4

from squid.bot.submission.ui.attachment_review import (
    AttachmentReview,
)
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Door
from squid_ui.ext.discord.testing import stage


async def test_review_renders_preview_and_exclusion_controls() -> None:
    screen = AttachmentReview(Mock())
    screen.build = Door(
        id=7,
        submission_status=BuildStatus.APPROVED,
        extra_info={
            "attachment_failures": [
                {
                    "attachment_id": str(uuid4()),
                    "filename": "door.webm",
                    "stage": "download",
                    "detail": "Original unavailable",
                }
            ]
        },
    )

    async with stage(screen) as ui:
        assert ui.is_visible("Preview original")
        assert ui.is_visible("Exclude from this build")
        assert ui.is_visible("Other candidate")
        assert ui.is_visible("Next build")
