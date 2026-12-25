"""Contributing a Squid region to a classic message someone else owns."""

import discord
import pytest

from squid_ui.authoring.semantic import Paragraph, Section
from squid_ui.errors import ExistingLayoutError
from squid_ui.ext.discord import classic
from squid_ui.ext.discord.messages.payload import MessagePayload


def host(*, content=None, embeds=(), controls=()) -> MessagePayload:
    view = None
    if controls:
        view = discord.ui.View(timeout=None)
        for item in controls:
            view.add_item(item)
    return MessagePayload.classic(content=content, embeds=list(embeds), view=view)


def button(label: str, row: int | None = None) -> discord.ui.Button:
    return discord.ui.Button(label=label, custom_id=label, row=row)


def labels(view: discord.ui.LayoutView | discord.ui.View | None) -> list[str | None]:
    assert view is not None
    return [item.label for item in view.children if isinstance(item, discord.ui.Button)]


class TestContribution:
    def test_the_squid_region_lands_after_the_hosts_embeds(self) -> None:
        result = classic.contribute(
            Section(None, (Paragraph("squid"),)), to=host(embeds=[discord.Embed(description="host")])
        )

        assert [embed.description for embed in result.payload.embeds] == ["host", "squid"]

    def test_squid_controls_go_into_rows_after_the_hosts(self) -> None:
        from squid_ui.authoring.semantic import Actions, Link

        host_view_message = host(controls=[button("host")])
        result = classic.contribute(
            [Paragraph("body"), Actions((Link("d", "Docs", "https://example.invalid"),), key="k")],
            to=host_view_message,
        )
        view = result.payload.view

        assert labels(view) == ["host", "Docs"]
        assert view is not None
        assert view.children[-1].row == 1

    def test_removal_is_identity_based(self) -> None:
        from squid_ui.authoring.semantic import Actions, Link

        message = host(controls=[button("host")])
        result = classic.contribute(Actions((Link("d", "Docs", "https://example.invalid"),), key="k"), to=message)
        result.remove()

        assert labels(message.view) == ["host"]


class TestPreflight:
    def test_a_duplicate_custom_id_fails_before_anything_moves(self) -> None:
        from squid_ui.authoring.semantic import Action, Actions
        from squid_ui.routing import RouteRef

        message = host(controls=[button("shared")])
        assert isinstance(message.view, discord.ui.View)
        before = list(message.view.children)

        with pytest.raises(ExistingLayoutError, match="already used in this message"):
            classic.contribute(
                Actions((Action("r", "Go", RouteRef("shared")),), key="k"),
                to=message,
            )

        assert list(message.view.children) == before
