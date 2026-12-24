"""The tag library lists each kind by rules group and opens a tag with what readers need."""

from squid_ui.ext.discord.testing import stage
from tests.support.tag_library import tag_library


async def test_restriction_opens_with_its_aliases_search_and_staff_actions() -> None:
    async with stage(tag_library()) as staged:
        assert staged.has_text("Full Seamless")
        assert not staged.has_text("Observerless")
        await staged.press("restriction-tabs.component")
        assert staged.has_text("Observerless")
        await staged.press("restriction-tabs.wiring-placement")
        await staged.select("tags-restriction-wiring-placement.open", ["1"])
        assert staged.has_text("Hidden")
        assert staged.has_text('restriction:"Seamless"')
        assert staged.is_visible("tag-alias")
        await staged.press("tags-tabs.review")
        assert staged.has_text("Proposed by Alex")
        await staged.press("review-tabs.unofficial")
        await staged.select("unofficial-tags.open", ["restriction:Seemless"])
        await staged.press("drop-unofficial")
        assert staged.has_text("Remove **Seemless** from 4 builds?")
