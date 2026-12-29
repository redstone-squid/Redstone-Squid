"""Preserve target and interaction types through contextual callbacks and slots."""

from typing import assert_type

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.target_types import RenderTarget

results = ui.ref()


def footer(ctx: ui.LayoutContext) -> ui.LayoutNode:
    count = ctx.plan[results].region.page_count
    match count:
        case ui.Known(value=n):
            assert_type(n, int)
            return ui.paragraph(f"{n} pages")
        case ui.Unknown():
            return ui.paragraph("More results")


def native(_ctx: ui.LayoutContext) -> ui.LayoutNode[ComponentsV2Target]:
    return sd.v2.heading("Native")


def interactive(_ctx: ui.LayoutContext) -> ui.LayoutNode[ComponentsV2Target, Request]:
    async def pressed(event: ui.PressEvent[Request]) -> None:
        await event.acknowledge()

    return ui.actions(ui.action("Open", pressed, key="open"), key="actions", overflow="menu")


plain = ui.context(footer, key="footer")
assert_type(plain, ui.Contextual[RenderTarget, object])
assert_type(ui.context(native, key="native"), ui.Contextual[ComponentsV2Target, object])
assert_type(ui.context(interactive, key="interactive"), ui.Contextual[ComponentsV2Target, Request])
ui.Document[ComponentsV2Target]((plain, ui.context(native, key="native")))
ui.Document[ComponentsV2Target, Request]((ui.context(interactive, key="interactive"),))


def pagination_footer(ctx: ui.LayoutContext) -> ui.TextLike:
    region = ctx.region()
    navigation = region.navigation
    if navigation is None:
        return "No results"
    assert_type(navigation.extent, int | None)
    assert_type(navigation.index, int | None)
    match region.page_count:
        case ui.Known(value=n):
            assert_type(n, int)
            return f"{n} pages"
        case ui.Unknown():
            return "More results"


ui.paragraph("Content").paged(key="pages", chars=100, footer=pagination_footer)
