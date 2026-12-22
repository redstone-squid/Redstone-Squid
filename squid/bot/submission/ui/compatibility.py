"""Minecraft version answers for Discord builds and drafts."""

from collections.abc import Callable, Mapping, Sequence
from functools import partial
from typing import TYPE_CHECKING, Any, cast

import squid_ui as ui
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims
from squid.core.i18n import tr
from squid.core.versions.domain import Edition, MinecraftVersion, ReleaseCatalogue
from squid.core.versions.errors import InvalidVersionError
from squid_ui.content.text import md
from squid_ui.ext.discord import PressEvent, Request, ScreenNode

if TYPE_CHECKING:
    from squid.bot.submission.ui.sections import AnswerWorkspace


def summary(declaration: BuildCompatibility) -> str:
    return "\n".join(map(str, declaration.editions))


class CompatibilityEditor:
    def __init__(self, workspace: AnswerWorkspace) -> None:
        self.workspace = workspace

    @property
    def declaration(self) -> BuildCompatibility:
        return BuildCompatibility.from_json(self.workspace.answers["compatibility"])

    def render(self) -> list[ScreenNode]:
        editions = self.declaration.editions
        nodes: list[ScreenNode] = [
            ui.choices(
                ui.choice("Java", key="Java"),
                ui.choice("Bedrock", key="Bedrock"),
                selection=tuple(entry.edition for entry in editions),
                key="editions",
                minimum=1,
                maximum=2,
                placeholder=tr(t"build-edit-editions = Editions"),
                on_change=self._select_editions,
            )
        ]
        for entry in editions:
            edition = entry.edition
            nodes.append(ui.paragraph(md(t"{entry!s}")).truncate())
            ranges = ui.action(
                tr(t"build-edit-ranges = Edit {edition} ranges"),
                partial(self._change_ranges, entry),
                key=f"ranges_{edition}",
            )
            if entry.span is None:
                nodes.append(ui.action_row(ranges))
            else:
                change = ui.action(
                    tr(t"build-edit-change-version = Change {edition} version"),
                    partial(self._change, entry, entry.span),
                    key=f"change_{edition}",
                )
                nodes.append(ui.action_row(change, ranges))
        return nodes

    async def _select_editions(self, event: ui.ChoiceEvent) -> None:
        current = {entry.edition: entry for entry in self.declaration.editions}
        entries = tuple(current.get(name, EditionClaims(name)) for name in cast(tuple[Edition, ...], event.selected))
        await self.workspace.save_values(event.transaction, {"compatibility": BuildCompatibility(entries).to_json()})

    async def _change(self, entry: EditionClaims, span: tuple[str | None, str | None], event: PressEvent) -> None:
        works, breaks = span
        await self._present(
            entry,
            event,
            (
                ui.forms.TextField(
                    key="works",
                    label=tr(t"build-edit-works-from = Works from"),
                    description=tr(t"build-edit-works-from-help = Leave blank for the newest version at submission."),
                    default=works,
                    maximum=80,
                    required=False,
                ),
                ui.forms.TextField(
                    key="breaks",
                    label=tr(t"build-edit-breaks-in = Stops working in"),
                    default=breaks,
                    maximum=80,
                    required=False,
                ),
            ),
            lambda values: EditionClaims.of_span(entry.edition, values["works"] or None, values["breaks"] or None),
        )

    async def _change_ranges(self, entry: EditionClaims, event: PressEvent) -> None:
        await self._present(
            entry,
            event,
            (
                ui.forms.TextField(
                    key="ranges",
                    label=tr(t"build-edit-ranges-label = Versions it works in"),
                    description=tr(t"build-edit-ranges-help = For example 1.16-1.20.4, 1.21+"),
                    default=", ".join(map(str, entry.claims)) or None,
                    maximum=1000,
                ),
            ),
            lambda values: EditionClaims.parse(entry.edition, values["ranges"], self._releases),
        )

    @property
    def _releases(self) -> ReleaseCatalogue:
        options = self.workspace.option_sets.get("approved_source_versions", ())
        return ReleaseCatalogue(MinecraftVersion.parse(option.value) for option in options)

    async def _present(
        self,
        entry: EditionClaims,
        event: PressEvent,
        fields: Sequence[ui.forms.TextField[Any]],
        read: Callable[[Mapping[str, str]], EditionClaims],
    ) -> None:
        """Ask for one edition's versions, and save the claims `read` makes of the trimmed text."""
        declaration = self.declaration
        revision = self.workspace.revision

        def updated(values: Mapping[str, object]) -> BuildCompatibility:
            return declaration.with_edition(
                read({field.key: str(values.get(field.key) or "").strip() for field in fields})
            )

        def validate(values: Mapping[str, object]) -> tuple[ui.forms.FormError, ...]:
            try:
                updated(values).resolve(self._releases)
            except InvalidVersionError as error:
                return (ui.forms.FormError(str(error)),)
            return ()

        async def submit(event: ui.SubmitEvent) -> None:
            await self.workspace.save_values(
                event.transaction, {"compatibility": updated(event.values).to_json()}, base_revision=revision
            )

        await event.present_form(
            ui.forms.FormSpec[Request](entry.edition, tuple(fields), validator=validate),
            key=f"versions_{entry.edition}_{fields[0].key}",
            on_submit=submit,
        )
