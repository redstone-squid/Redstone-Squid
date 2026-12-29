"""The tag library lists each kind by rules group and opens a tag with what readers need."""

from squid_ui.ext.discord.testing import stage
from tests.support.tag_library import tag_library


async def test_restriction_opens_with_its_aliases_search_and_staff_actions() -> None:
    async with stage(tag_library()) as staged:
        assert staged.has_text("Full Seamless")
        assert not staged.has_text("Observerless")
        await staged.press("Components")
        assert staged.has_text("Observerless")
        await staged.press("Wiring placement")
        await staged.select(["Seamless"])
        assert staged.has_text("Hidden")
        assert staged.has_text('restriction:"Seamless"')
        assert staged.is_visible("Add alias")
        await staged.press("Review")
        assert staged.has_text("Proposed by Alex")
        await staged.press("Unmatched names")
        await staged.select(["Seemless"])
        await staged.press("Remove from builds")
        assert staged.has_text("Remove **Seemless** from 4 builds?")
