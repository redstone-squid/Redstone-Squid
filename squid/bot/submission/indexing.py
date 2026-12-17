"""The channel notice that points readers to their automatic indexing setting."""

from typing import override

from discord import TextChannel

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.settings.personal import INDEXING_DESCRIPTION, PersonalSettings
from squid.bot.ui import render_payload, tr
from squid.bot.utils.sticky_message import StickyMessage


class BuildIndexingStickyMessage(StickyMessage):
    @override
    async def render(self, channel: TextChannel) -> sd.messages.payload.MessagePayload:
        return render_payload(
            [
                ui.section(
                    ui.paragraph(INDEXING_DESCRIPTION),
                    title=ui.heading(tr(t"discord-indexing-heading = Automatically index my Discord builds")),
                ),
                ui.actions(
                    ui.routed_action(
                        tr(t"discord-indexing-manage = Manage automatic indexing"),
                        PersonalSettings.open.custom_id(tab="indexing"),
                        key="manage",
                        tone=ui.Tone.INFO,
                    ),
                    key="actions",
                    overflow="menu",
                ),
            ],
            composition=ui.planning.CompositionOptions(),
        )
