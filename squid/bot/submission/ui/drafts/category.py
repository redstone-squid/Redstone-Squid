"""Move a draft to another build kind."""

from typing import Any, override
from uuid import UUID

import squid_ui as ui
from squid.bot.submission.ui.drafts.workspace import DraftWorkspace
from squid.bot.submission.ui.sections import (
    DETAIL_SESSION,
    closed_detail,
    done_row,
    field_names,
)
from squid.core.builds.form.fields import is_empty
from squid.core.i18n import tr
from squid_ui.ext.discord import (
    PressEvent,
    ResponseSpec,
    Screen,
    ScreenNode,
)


class DraftCategoryScreen(Screen[None]):
    """A private message for moving the draft to another category, which names the answers that would go."""

    policy = ResponseSpec(audience="personal", timeout=600, live_updates=True, session=DETAIL_SESSION)
    chosen: str | None = ui.state(None)

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.session_id: UUID | None = None
        self.workspace = workspace

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        ws = self.workspace
        if (closed := closed_detail(self, ws)) is not None:
            return closed
        target = self.chosen if self.chosen != ws.category else None
        children: list[Any] = [ui.heading(tr(t"draft-category-heading = Build kind"))]
        if ws.notice:
            children.append(ui.status(ws.notice, tone=ui.Tone.WARNING))
        children.append(
            ui.choices(
                *(ui.choice(category.label, key=category.code) for category in ws.manifest.categories),
                on_change=self._choose,
                selection=(target or ws.category,),
                key="category",
            )
        )
        if target is not None:
            stored = ws.stored_answers
            kept = ws.manifest.carried_answers(target, stored, origin=ws.origin)
            # A measurement's "approximate" mark goes with the measurement, so it isn't named.
            marks = {field.approximate_field for field in ws.manifest.fields_for(ws.category)}
            dropped = [key for key in stored if key not in kept and key not in marks and not is_empty(stored[key])]
            if dropped:
                lost = field_names(ws.manifest, ws.category, dropped)
                children.append(ui.paragraph(tr(t"draft-category-lost = These answers will be deleted: {lost}.")))
        children.extend(
            (
                ui.divider().keep_with_next(),
                done_row(self._done)
                if target is None
                else ui.actions(
                    ui.action(
                        tr(t"draft-category-confirm = Change build kind"),
                        self._change,
                        key="change",
                        emphasis=ui.semantic.Emphasis.STRONG,
                    ),
                    ui.action(tr(t"draft-category-cancel = Cancel"), self._done, key="cancel"),
                    key="change-row",
                    overflow="menu",
                ),
            )
        )
        return (ui.section(*children, accent=ui.AccentRole.BRAND),)

    async def _choose(self, event: ui.ChoiceEvent) -> None:
        self.chosen = event.selected[0]

    async def _change(self, event: PressEvent) -> None:
        if self.chosen is None:
            return
        await self.workspace.change_category(self.chosen)
        if not self.workspace.notice:
            self.complete(event, None)

    async def _done(self, event: PressEvent) -> None:
        self.complete(event, None)
