"""Edition selection and release range editing for Discord builds and drafts."""

from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Literal, cast

import squid_ui as ui
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.i18n import tr
from squid.core.versions.domain import Edition, MinecraftVersion, ReleaseRange
from squid.core.versions.errors import InvalidVersionError
from squid_i18n import Text
from squid_ui.content.text import md
from squid_ui.ext.discord import PressEvent, Request, ScreenNode

if TYPE_CHECKING:
    from squid.bot.submission.ui.sections import AnswerWorkspace


def _label(claim: ReleaseClaim) -> str:
    end = f" - {claim.last}" if claim.kind == "between" else "+" if claim.kind == "from" else ""
    return f"{'!' if claim.exclude else ''}{claim.first}{end}"


def summary(declaration: BuildCompatibility, ranges: tuple[ReleaseRange, ...] = ()) -> str:
    lines = []
    for entry in declaration.editions:
        if entry.claims:
            releases = ", ".join(map(_label, entry.claims))
        else:
            releases = ", ".join(
                str(item).removeprefix(f"{entry.edition} ") for item in ranges if item.first.edition == entry.edition
            )
        lines.append(
            f"{entry.edition} · {releases or Text.resolve(tr(t'build-edit-release-unknown = Release unknown'))}"
        )
    return "\n".join(lines)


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
            nodes.append(ui.paragraph(md(t"{summary(BuildCompatibility((entry,)))}")).truncate())
            nodes.append(
                ui.action_row(
                    ui.action(
                        tr(t"build-edit-add-range = Add release or range"),
                        partial(self._add, entry),
                        key=f"add_{entry.edition}",
                    )
                )
            )
            if entry.claims:
                nodes.append(
                    ui.choices(
                        *(ui.choice(_label(claim)[:100], key=str(index)) for index, claim in enumerate(entry.claims)),
                        placeholder=tr(t"build-edit-remove-range = Remove release or range…"),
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
        entries = tuple(
            replace(each, claims=entry.claims[:index] + entry.claims[index + 1 :]) if each == entry else each
            for each in self.declaration.editions
        )
        await self.workspace.save_values(event.transaction, {"compatibility": BuildCompatibility(entries).to_json()})

    async def _add(self, entry: EditionClaims, event: PressEvent) -> None:
        declaration = self.declaration
        revision = self.workspace.revision
        releases = [
            MinecraftVersion.parse(option.value)
            for option in self.workspace.option_sets.get("approved_source_versions", ())
        ]

        def updated(values: Mapping[str, object]) -> BuildCompatibility:
            claim = ReleaseClaim(
                cast(Literal["exact", "from", "between"], values["kind"]),
                str(values["first"]).strip(),
                str(values["last"]).strip() if values.get("last") else None,
                values.get("exclude") is True,
            )
            return BuildCompatibility(
                tuple(
                    replace(each, claims=(*each.claims, claim)) if each == entry else each
                    for each in declaration.editions
                )
            )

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
                    ui.forms.ChoiceField(
                        key="kind",
                        label=tr(t"build-edit-release-range = Release range"),
                        default="exact",
                        options=(
                            ui.forms.ChoiceOption("exact", tr(t"build-edit-release-exact = Exact release"), "exact"),
                            ui.forms.ChoiceOption(
                                "from", tr(t"build-edit-release-onward = From release onward"), "from"
                            ),
                            ui.forms.ChoiceOption(
                                "between", tr(t"build-edit-release-between = Between releases"), "between"
                            ),
                        ),
                    ),
                    ui.forms.TextField(
                        key="first", label=tr(t"build-edit-first-release = Starting release"), maximum=80
                    ),
                    ui.forms.TextField(
                        key="last",
                        label=tr(t"build-edit-last-release = Ending release (for a closed range)"),
                        maximum=80,
                        required=False,
                    ),
                    ui.forms.ChoiceField(
                        key="exclude",
                        label=tr(t"build-edit-include-exclude = Include or exclude"),
                        default=False,
                        options=(
                            ui.forms.ChoiceOption("include", tr(t"build-edit-include = Include"), value=False),
                            ui.forms.ChoiceOption("exclude", tr(t"build-edit-exclude = Exclude"), value=True),
                        ),
                    ),
                ),
                validator=validate,
            ),
            key=f"add_range_{entry.edition}",
            on_submit=submit,
        )
