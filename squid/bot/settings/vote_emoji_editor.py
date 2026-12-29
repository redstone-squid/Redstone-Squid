"""Prepare an emoji preset as rows before saving the complete valid preset."""

from collections.abc import Mapping
from functools import partial
from typing import Any, override
from uuid import uuid4

import discord

import squid_ui as ui
from squid.bot.ui import tr
from squid.core.voting.domain import VoteAlias, VoteChoice, VoteKind, VoteMenu, VoteOption
from squid_i18n import Text, emoji_text
from squid_ui.ext.discord import PressEvent, Request, ResponseSpec, Screen, SessionSpec, SubmitEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target


class VoteEmojiEditor(Screen[VoteMenu]):
    policy = ResponseSpec(timeout=300, session=SessionSpec("vote-emoji-editor"))
    rows: Mapping[str, tuple[VoteOption, VoteAlias]] = ui.state(factory=dict)
    """Each emoji and the option it selects, under an ID made for this editor."""
    listing = ui.ref()

    def __init__(self, guild: discord.Guild, kind: VoteKind, menu: VoteMenu | None) -> None:
        self.guild = guild
        self.kind = kind
        self.rows = {} if menu is None else {uuid4().hex: row for row in menu.rows()}

    def _form(self, row: tuple[VoteOption, VoteAlias] | None = None) -> ui.forms.FormSpec[Request]:
        option, alias = (None, None) if row is None else row
        fields: list[ui.forms.FormField[Any, Any]] = [
            ui.forms.TextField(
                key="emoji",
                label=tr(t"vote-row-emoji = Emoji"),
                default=None if alias is None else alias.emoji,
                maximum=100,
            )
        ]
        if self.kind is VoteKind.GENERIC:
            fields.append(
                ui.forms.TextField(
                    key="label",
                    label=tr(t"vote-row-label = Option label"),
                    default=None if option is None else option.label,
                    maximum=100,
                )
            )
        else:
            fields.append(
                ui.forms.ChoiceField(
                    key="choice",
                    label=tr(t"vote-row-choice = Choice"),
                    default=VoteChoice.APPROVE if option is None else option.choice,
                    options=(
                        ui.forms.ChoiceOption("approve", tr(t"vote-row-approve = Approve"), VoteChoice.APPROVE),
                        ui.forms.ChoiceOption("deny", tr(t"vote-row-deny = Deny"), VoteChoice.DENY),
                    ),
                )
            )
        return ui.forms.FormSpec[Request[Any, Any]](tr(t"vote-row-title = Vote emoji"), tuple(fields))

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        return (
            ui.heading(tr(t"vote-rows-title = Vote emojis")),
            ui.paginated(
                *(
                    ui.stack(
                        ui.paragraph(Text(t"{emoji_text(alias.emoji)} — {option.label or option.choice.value}")),
                        ui.actions(
                            ui.form_trigger(
                                tr(t"vote-row-edit = Edit"),
                                self._form((option, alias)),
                                key=f"edit-{row_id}",
                                on_submit=partial(self._edit, row_id),
                            ),
                            ui.action(
                                tr(t"vote-row-remove = Remove"), partial(self._remove, row_id), key=f"remove-{row_id}"
                            ),
                            key=f"row-{row_id}",
                            overflow="menu",
                        ),
                        key=row_id,
                    ).unbreakable()
                    for row_id, (option, alias) in self.rows.items()
                ),
                key="rows",
                title="",
                ref=self.listing,
            ),
            ui.actions(
                ui.form_trigger(
                    tr(t"vote-row-add = Add emoji"), self._form(), key="add", on_submit=partial(self._edit, None)
                ),
                ui.action(tr(t"vote-rows-save = Save emojis"), self._save, key="save"),
                ui.action(tr(t"vote-rows-cancel = Cancel"), self._cancel, key="cancel"),
                key="actions",
                overflow="menu",
            ),
        )

    async def _edit(self, row_id: str | None, event: SubmitEvent) -> None:
        emoji = str(event.values["emoji"])
        parsed = discord.PartialEmoji.from_str(emoji)
        if parsed.is_custom_emoji():
            custom = self.guild.get_emoji(parsed.id or 0)
            if custom is None or not custom.is_usable():
                await event.notice(tr(t"vote-row-emoji-unavailable = That custom emoji is inaccessible."))
                return
        choice = VoteChoice.GENERIC if self.kind is VoteKind.GENERIC else VoteChoice(str(event.values["choice"]))
        label = str(event.values["label"]) if self.kind is VoteKind.GENERIC else None
        before = None if row_id is None else self.rows[row_id][0]
        option_id = (before.id if before is not None else uuid4().hex) if choice is VoteChoice.GENERIC else choice.value
        # An edit keeps the option's identity and multiplier; only what the row shows changes.
        multiplier = before.multiplier if before is not None and before.id == option_id else 1.0
        option = VoteOption(option_id, choice, label=label, multiplier=multiplier)
        row = (option, VoteAlias(option_id, emoji, self.guild.id))
        if row_id is None:
            row_id = uuid4().hex
            event.reveal(self.listing, row_id)
        self.rows = {**self.rows, row_id: row}

    async def _remove(self, row_id: str, _event: PressEvent) -> None:
        self.rows = {key: row for key, row in self.rows.items() if key != row_id}

    async def _save(self, event: PressEvent) -> None:
        self.complete(event, VoteMenu.of(tuple(self.rows.values())).validated(self.kind))

    async def _cancel(self, event: PressEvent) -> None:
        self.cancel(event)
