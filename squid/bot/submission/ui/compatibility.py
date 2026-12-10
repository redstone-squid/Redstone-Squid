"""Edition selection and release range editing for Discord builds and drafts."""

from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Literal, cast

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.i18n import tr
from squid.core.versions.domain import Edition, MinecraftVersion, ReleaseRange
from squid.core.versions.errors import InvalidVersionError
from squid_i18n import Text
from squid_ui.content.text import md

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

    def render(self) -> list[sd.ScreenNode]:
        editions = self.declaration.editions
        nodes: list[sd.ScreenNode] = [
            sl.choices(
                sl.choice("Java", key="Java"),
                sl.choice("Bedrock", key="Bedrock"),
                selection=tuple(entry.edition for entry in editions),
                key="editions",
                minimum=1,
                maximum=2,
                placeholder=tr(t"build-edit-editions = Editions"),
                on_change=self._select_editions,
            )
        ]
        for entry in editions:
            nodes.append(sl.paragraph(md(t"{summary(BuildCompatibility((entry,)))}")).truncate())
            nodes.append(
                sl.action_row(
                    sl.action(
                        tr(t"build-edit-add-range = Add release or range"),
                        partial(self._add, entry),
                        key=f"add_{entry.edition}",
                    )
                )
            )
            if entry.claims:
                menus = [
                    sl.choices(
                        *(
                            sl.choice(_label(claim)[:100], key=str(index))
                            for index, claim in enumerate(entry.claims[start : start + 25], start)
                        ),
                        placeholder=tr(t"build-edit-remove-range = Remove release or range…"),
                        key=f"remove_{entry.edition}_{start}",
                        on_change=partial(self._remove, entry),
                    )
                    for start in range(0, len(entry.claims), 25)
                ]
                nodes.append(sl.paginated(*menus, title="", key=f"ranges_{entry.edition}"))
        return nodes

    async def _select_editions(self, event: sl.ChoiceEvent) -> None:
        current = {entry.edition: entry for entry in self.declaration.editions}
        entries = tuple(current.get(name, EditionClaims(name)) for name in cast(tuple[Edition, ...], event.selected))
        await self.workspace.save_values(event.transaction, {"compatibility": BuildCompatibility(entries).to_json()})

    async def _remove(self, entry: EditionClaims, event: sl.ChoiceEvent) -> None:
        index = int(event.selected[0])
        entries = tuple(
            replace(each, claims=entry.claims[:index] + entry.claims[index + 1 :]) if each == entry else each
            for each in self.declaration.editions
        )
        await self.workspace.save_values(event.transaction, {"compatibility": BuildCompatibility(entries).to_json()})

    async def _add(self, entry: EditionClaims, event: sd.PressEvent) -> None:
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

        def validate(values: Mapping[str, object]) -> tuple[sl.forms.FormError, ...]:
            try:
                updated(values).resolve(releases)
            except InvalidVersionError as error:
                return (sl.forms.FormError(str(error)),)
            return ()

        async def submit(event: sl.SubmitEvent) -> None:
            await self.workspace.save_values(
                event.transaction, {"compatibility": updated(event.values).to_json()}, base_revision=revision
            )

        await event.present_form(
            sl.forms.FormSpec[sd.Request](
                entry.edition,
                (
                    sl.forms.ChoiceField(
                        key="kind",
                        label=tr(t"build-edit-release-range = Release range"),
                        default="exact",
                        options=(
                            sl.forms.ChoiceOption("exact", tr(t"build-edit-release-exact = Exact release"), "exact"),
                            sl.forms.ChoiceOption(
                                "from", tr(t"build-edit-release-onward = From release onward"), "from"
                            ),
                            sl.forms.ChoiceOption(
                                "between", tr(t"build-edit-release-between = Between releases"), "between"
                            ),
                        ),
                    ),
                    sl.forms.TextField(
                        key="first", label=tr(t"build-edit-first-release = Starting release"), maximum=80
                    ),
                    sl.forms.TextField(
                        key="last",
                        label=tr(t"build-edit-last-release = Ending release (for a closed range)"),
                        maximum=80,
                        required=False,
                    ),
                    sl.forms.ChoiceField(
                        key="exclude",
                        label=tr(t"build-edit-include-exclude = Include or exclude"),
                        default=False,
                        options=(
                            sl.forms.ChoiceOption("include", tr(t"build-edit-include = Include"), value=False),
                            sl.forms.ChoiceOption("exclude", tr(t"build-edit-exclude = Exclude"), value=True),
                        ),
                    ),
                ),
                validator=validate,
            ),
            key=f"add_range_{entry.edition}",
            on_submit=submit,
        )
