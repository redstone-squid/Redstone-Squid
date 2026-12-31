import squid_ui.ext.discord as sd
from squid.bot.moderation import MergePreview
from squid.core.builds.application.moderation import DuplicatePair
from tests.support.review_inbox import review_inbox, sample_door


async def test_moderator_can_reverse_the_merge_direction_or_cancel_without_writing() -> None:
    screen = MergePreview(DuplicatePair(sample_door(5), sample_door(9)))
    async with sd.testing.stage(screen, user_id=42) as ui:
        assert ui.has_text("Keep #5")
        await ui.press("Swap builds")
        assert ui.has_text("Withdraw #5")
        await ui.press("Cancel")
        assert ui.has_text("Merge cancelled.")


async def test_staff_work_through_the_four_tabs() -> None:
    async with sd.testing.stage(review_inbox(), user_id=42) as ui:
        # It opens on the first tab with people waiting.
        assert ui.is_visible("Submissions (4)")
        assert ui.has_text("New build · Vote open")
        await ui.press("Reports (1)")
        assert ui.has_text("Just a meme")
        await ui.press("Cleanup")
        assert ui.has_text("Swift 4")
        await ui.press("Questions")
        assert ui.has_text("whether the floor counts")
        assert ui.has_text("42 blocks reported, 64 from dimensions")
        assert ui.is_visible("Compare #12")
        await ui.press("Next")
        assert ui.has_text("Unknown volume")
        await ui.press("One-off tags")
        await ui.select(["Full-seamles"])
        assert ui.has_text("3x3 door, **full-seamles**, fast")
        await ui.press("Change to Full Seamless")
        assert ui.has_text("No tag names are waiting.")
        await ui.press("Tags")
        await ui.select(["Seemless"])
        await ui.press("Remove from builds")
        assert ui.has_text("Remove **Seemless** from 4 builds?")
        await ui.press("Remove")
        await ui.select(["Compact"])
        await ui.press("Approve as a new tag")
        await ui.press("Approve as a new tag")
        assert ui.has_text("No tag names are waiting.")
