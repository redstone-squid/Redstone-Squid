"""Minecraft version answers for Discord builds and drafts."""

from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, cast

import squid_ui as ui
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims
from squid.core.i18n import tr
from squid.core.versions.domain import Edition, MinecraftVersion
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
            if entry.span is not None:
                nodes.append(
                    ui.action_row(
                        ui.action(
                            tr(t"build-edit-change-version = Change {edition} version"),
                            partial(self._change, entry),
                            key=f"change_{entry.edition}",
                        )
                    )
                )
            else:
                nodes.append(
                    ui.choices(
                        *(ui.choice(str(claim)[:100], key=str(index)) for index, claim in enumerate(entry.claims)),
                        placeholder=tr(t"build-edit-remove-range = Remove a version…"),
                        key=f"remove_{entry.edition}",
                        on_change=partial(self._remove, entry),
                    ).windowed()
                )
        return nodes

    async def _select_editions(self, event: ui.ChoiceEvent) -> None:
        current = {entry.edition: entry for entry in self.declaration.editions}
        entries = tuple(current.get(name, EditionClaims(name)) for name in cast(tuple[Edition, ...], event.selected))
        await self.workspace.save_values(event.transaction, {"compatibility": BuildCompatibility(entries).to_json()})

    async def _remove(self, entry: EditionClaims, event: ui.ChoiceEvent) -> None:
        index = int(event.selected[0])
        changed = replace(entry, claims=entry.claims[:index] + entry.claims[index + 1 :])
        await self.workspace.save_values(
            event.transaction, {"compatibility": self.declaration.with_edition(changed).to_json()}
        )

    async def _change(self, entry: EditionClaims, event: PressEvent) -> None:
        declaration = self.declaration
        revision = self.workspace.revision
        releases = [
            MinecraftVersion.parse(option.value)
            for option in self.workspace.option_sets.get("approved_source_versions", ())
        ]
        span = entry.span
        assert span is not None
        works, breaks = span

        def updated(values: Mapping[str, object]) -> BuildCompatibility:
            first, last = (str(values.get(key) or "").strip() or None for key in ("works", "breaks"))
            return declaration.with_edition(EditionClaims.of_span(entry.edition, first, last))

        def validate(values: Mapping[str, object]) -> tuple[ui.forms.FormError, ...]:
            try:
                updated(values).resolve(releases)
            except InvalidVersionError as error:
                return (ui.forms.FormError(str(error)),)
            return ()

        async def submit(event: ui.SubmitEvent) -> None:
            await self.workspace.save_values(
                event.transaction, {"compatibility": updated(event.values).to_json()}, base_revision=revision
            )

        await event.present_form(
            ui.forms.FormSpec[Request](
                entry.edition,
                (
                    ui.forms.TextField(
                        key="works",
                        label=tr(t"build-edit-works-from = Works from"),
                        description=tr(
                            t"build-edit-works-from-help = Leave blank for the newest version at submission."
                        ),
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
                validator=validate,
            ),
            key=f"change_version_{entry.edition}",
            on_submit=submit,
        )
