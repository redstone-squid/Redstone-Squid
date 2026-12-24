"""Who else can edit a draft."""

from collections.abc import Mapping
from functools import partial
from typing import Any, override
from uuid import UUID

import squid_ui as ui
from squid.bot.submission.ui.drafts.workspace import DraftWorkspace
from squid.bot.submission.ui.sections import (
    DETAIL_SESSION,
    closed_detail,
    done_row,
)
from squid.core.accounts.domain import IdentityProvider
from squid.core.i18n import tr
from squid.core.submissions.application.drafts import MAX_DRAFT_EDITORS, DraftRole
from squid_i18n import md_tr
from squid_ui.content.text import TextLike
from squid_ui.ext.discord import (
    PressEvent,
    Request,
    ResponseSpec,
    Screen,
    ScreenNode,
)


class DraftEditorsScreen(Screen[None]):
    """A private message listing who can edit the draft, where the owner invites and removes editors."""

    policy = ResponseSpec(audience="personal", timeout=600, live_updates=True, session=DETAIL_SESSION)
    names: Mapping[int, TextLike] = ui.state({})
    left: bool = ui.state(False)

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.session_id: UUID | None = None
        self.workspace = workspace

    async def load_names(self) -> None:
        """Name each account by its Discord mention, or by another identity's display name."""
        accounts = await (await self.workspace.application()).accounts.get_accounts(
            tuple(self.workspace.draft.account_ids)
        )
        names: dict[int, TextLike] = {}
        for account_id, account in accounts.items():
            discord = account.identities_for(IdentityProvider.DISCORD)
            shown = next((identity.display_name for identity in account.identities if identity.display_name), None)
            names[account_id] = ui.mention(int(discord[0].subject)) if discord else (shown or "?")
        self.names = names

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        ws = self.workspace
        if self.left:
            return (ui.status(tr(t"draft-editors-left = You left this draft. You can dismiss this message.")),)
        if (closed := closed_detail(self, ws)) is not None:
            return closed
        draft = ws.draft
        manages = ws.role is not DraftRole.EDITOR
        owner = self.names.get(draft.snapshot.owner_account_id, "?")
        children: list[Any] = [
            ui.heading(tr(t"draft-editors-heading = Editors")),
            ui.paragraph(
                md_tr(
                    t"draft-editors-help = Editors can change answers and files. Only the owner, {owner}, "
                    t"can submit or discard the draft. Editors lose access once it is submitted."
                )
            ),
        ]
        if ws.notice:
            children.append(ui.status(ws.notice, tone=ui.Tone.WARNING))
        editors = sorted(draft.editor_account_ids)
        if not editors:
            children.append(ui.paragraph(tr(t"draft-editors-none = Nobody else can edit this draft yet.")))
        for account_id in editors:
            name = self.names.get(account_id, "?")
            children.append(
                ui.cluster(
                    ui.paragraph(name),
                    ui.action_row(
                        ui.action(
                            tr(t"draft-editors-remove = Remove"),
                            partial(self._remove, account_id),
                            key=f"remove-{account_id}",
                        )
                    ),
                ).unbreakable()
                if manages
                else ui.paragraph(name)
            )
        if manages and len(editors) < MAX_DRAFT_EDITORS:
            children.append(
                ui.entity_picker(
                    key="draft-editor-invite",
                    entity_type=ui.entity.EntityType.USER,
                    on_change=self._invite,
                    placeholder=tr(t"draft-editors-invite = Invite a Discord user to edit…"),
                )
            )
        children.extend(
            (
                ui.divider().keep_with_next(),
                done_row(
                    self._done,
                    not manages
                    and ui.action(
                        tr(t"draft-editors-leave = Leave draft"), self._leave, key="leave", tone=ui.Tone.DANGER
                    ),
                ),
            )
        )
        return (ui.section(*children, accent=ui.AccentRole.BRAND),)

    async def _invite(self, event: ui.EntityEvent[Request]) -> None:
        target = event.selected[0]
        if isinstance(target.id, int):
            await self.workspace.add_editor(target.id)
            await self.load_names()

    async def _remove(self, account_id: int, event: PressEvent) -> None:
        await self.workspace.remove_editor(account_id)

    async def _leave(self, event: PressEvent) -> None:
        await self.workspace.remove_editor(self.workspace._current().viewer_account_id)
        self.left = not self.workspace.notice

    async def _done(self, event: PressEvent) -> None:
        self.complete(event, None)
