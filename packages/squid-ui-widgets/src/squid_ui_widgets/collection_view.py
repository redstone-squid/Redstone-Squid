"""Page a small in-memory collection and its commands together."""

from dataclasses import dataclass, replace
from typing import Self

import squid_ui as ui
from squid_ui.target_types import RenderTarget


@dataclass(frozen=True, slots=True)
class CollectionRow[KeyT: ui.Key]:
    """One visible item and the commands that belong to it."""

    item: ui.semantic.ListItem
    choices: tuple[ui.semantic.Choice[KeyT], ...]

    @classmethod
    def from_choice(cls, choice: ui.semantic.Choice[KeyT], *, summary: ui.TextLike | None = None) -> Self:
        """Use the same identity for the visible row and its picker option."""
        return cls(ui.bullet(choice.label if summary is None else summary, key=choice.key), (choice,))


def collection_view[R: RenderTarget, C, KeyT: ui.Key](
    *rows: CollectionRow[KeyT],
    key: str,
    on_change: ui.CommandLike[ui.ChoiceEvent[C, KeyT]],
    placeholder: ui.TextLike,
    page_size: int | None = None,
    selected: KeyT | None = None,
    detail: ui.LayoutNode[R, C] | None = None,
) -> ui.LayoutNode[R, C]:
    """Show commands for the visible rows, with optional detail for a selected item.

    For selection, give each row a choice keyed by its item ID. For commands,
    leave selected unset and give each command its own key.
    """
    active = selected if any(row.item.key == selected for row in rows) else None
    opened = ui.ref()
    listing = ui.bullets(
        *(replace(row.item, ref=opened) if row.item.key == active else row.item for row in rows),
        page_size=page_size,
    )
    if not any(row.choices for row in rows):
        return listing
    menu = ui.choices(
        *(ui.choice_row(*row.choices) for row in rows),
        key=key,
        placeholder=placeholder,
        selection=(active,) if active is not None else None,
        on_change=on_change,
    ).windowed(listing, initial=active)
    if active is None or detail is None:
        return menu

    def visible(ctx: ui.LayoutContext) -> tuple[ui.LayoutNode[R, C], ...]:
        return (detail,) if ctx.plan.page[opened].shown else ()

    return ui.stack(menu, ui.context(visible))
