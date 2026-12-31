"""Minecraft version answers for Discord builds and drafts."""

from collections.abc import Mapping
from functools import partial
from typing import TYPE_CHECKING, cast

import squid_ui as ui
from squid.core.builds.domain.version_spec import EditionSpec, VersionSpec
from squid.core.i18n import tr
from squid.core.versions.domain import Edition, MinecraftVersion, ReleaseCatalogue
from squid.core.versions.errors import InvalidVersionError
from squid_ui.content.text import md
from squid_ui.ext.discord import PressEvent, Request, ScreenNode

if TYPE_CHECKING:
    from squid.bot.submission.ui.sections import AnswerWorkspace


def summary(declaration: VersionSpec) -> str:
    return str(declaration)


class CompatibilityEditor:
    def __init__(self, workspace: AnswerWorkspace) -> None:
        self.workspace = workspace

    @property
    def declaration(self) -> VersionSpec:
        return VersionSpec.from_json(self.workspace.answers["version_spec"])

    def render(self) -> list[ScreenNode]:
        editions = self.declaration.editions
        return [
            ui.choices(
                ui.choice("Java", key="Java"),
                ui.choice("Bedrock", key="Bedrock"),
                selection=tuple(editions),
                minimum=1,
                maximum=2,
                placeholder=tr(t"build-edit-editions = Editions"),
                on_change=self._select_editions,
            ),
            *(node for name, entry in editions.items() for node in self._edition(name, entry)),
        ]

    def _edition(self, edition: Edition, entry: EditionSpec) -> tuple[ScreenNode, ...]:
        return (
            ui.paragraph(md(t"{edition} {entry!s}")).truncate(),
            ui.action_row(
                ui.action(
                    tr(t"build-edit-change-version = Change {edition} version"),
                    partial(self._change, edition, entry),
                )
            ),
        )

    async def _select_editions(self, event: ui.ChoiceEvent) -> None:
        current = self.declaration.editions
        entries = {name.lower(): current.get(name, EditionSpec()) for name in cast(tuple[Edition, ...], event.selected)}
        await self.workspace.save_values(event.transaction, {"version_spec": VersionSpec.from_json(entries).to_json()})

    async def _change(self, edition: Edition, entry: EditionSpec, event: PressEvent) -> None:
        declaration = self.declaration
        revision = self.workspace.revision
        current = str(entry)
        options = self.workspace.option_sets.get("approved_source_versions", ())
        releases = ReleaseCatalogue(MinecraftVersion.parse(option.value) for option in options)

        def updated(values: Mapping[str, object]) -> VersionSpec:
            text = str(values.get("versions") or "").strip()
            changed = entry if text == current else EditionSpec.parse(edition, text, releases)
            return declaration.model_copy(update={edition.lower(): changed}).normalized(releases)

        def validate(values: Mapping[str, object]) -> tuple[ui.forms.FormError, ...]:
            try:
                updated(values)
            except InvalidVersionError as error:
                return (ui.forms.FormError(str(error)),)
            return ()

        async def submit(event: ui.SubmitEvent) -> None:
            await self.workspace.save_values(
                event.transaction, {"version_spec": updated(event.values).to_json()}, base_revision=revision
            )

        await event.present_form(
            ui.forms.FormSpec[Request](
                edition,
                (
                    ui.forms.TextField(
                        key="versions",
                        label=tr(t"build-edit-versions-label = Versions it works in"),
                        description=tr(
                            t"build-edit-versions-help = Such as 1.21+ or 1.16-1.20.4. Blank means the newest at submission."
                        ),
                        default=current or None,
                        maximum=1000,
                        required=False,
                    ),
                ),
                validator=validate,
            ),
            key=f"change_version_{edition}",
            on_submit=submit,
        )
