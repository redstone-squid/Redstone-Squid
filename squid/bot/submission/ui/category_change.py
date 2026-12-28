"""Moderator preview and confirmation for a build category change."""

from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Literal, Self, override

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.catalogue.build_label import BUILD_CATEGORY_EMOJI
from squid.bot.edit_controller import EditController
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.submission.ui.expandable_size import expansion_summary, tile_summary
from squid.core.actors import Actor
from squid.core.builds.application.category_edits import BUILD_CATEGORY_EDIT, BuildCategoryChange
from squid.core.builds.application.edit_schema import DoorChanges, ExtenderChanges
from squid.core.builds.domain import BuildCategory
from squid.core.builds.domain.door_form import TileableDoor
from squid.core.builds.errors import BuildNotFoundError
from squid.core.builds.models import Build, Door, Entrance, Extender
from squid.core.edits.domain import EditTarget, EditValues, RevisionConflictError
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_RECLASSIFY
from squid_i18n import Text
from squid_ui.ext.discord import PressEvent, ResponseSpec, Screen, ScreenNode, SessionSpec

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

router = AppRoutes()


class BuildCategoryEditor(Screen[int]):
    """Choose a destination, enter any known subtype facts, then confirm."""

    policy = ResponseSpec(audience="personal", timeout=600, session=SessionSpec("build-category"))
    change: BuildCategoryChange | None = ui.state(None)
    conflict: bool = ui.state(False)

    def __init__(
        self,
        build: Build,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        refresh: Callable[[], Awaitable[None]],
    ) -> None:
        self.build = build
        self.controller = EditController(client, actor, refresh)

    @router.route("/builds/{build_id}/category")
    @classmethod
    async def open(cls, request: AppRequest, build_id: int) -> Self:
        """Open a private moderator preview for changing one build's category."""
        client = request.client

        async def actor() -> Actor:
            return await client.actors.resolve(request, refresh=True)

        async def refresh() -> None:
            await client.refresh_posts("build", str(build_id))

        await client.current_application().permissions.require(await actor(), BUILD_SUBMISSION_RECLASSIFY)
        build = await client.current_application().builds.get(build_id)
        if build is None:
            raise BuildNotFoundError(build_id)
        return cls(build, client, actor, refresh)

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        if self.outcome is not None:
            return (ui.status(tr(t"build-category-saved = Build kind changed.")),)
        current = self.build.category.value
        build_id = self.build.id
        change = self.change
        saved = Text.join("\n", (tr(t"build-category-current = Current build kind: {current}"), *_facts(self.build)))
        nodes: list[ScreenNode] = [
            ui.heading(tr(t"build-category-heading = Change build kind for build #{build_id}")),
            ui.paragraph(saved),
        ]
        if self.conflict:
            nodes.append(
                ui.status(
                    tr(
                        t"build-category-conflict = This build changed. Open the build kind editor again to review the latest build."
                    ),
                    tone=ui.Tone.WARNING,
                )
            )
            return (ui.section(*nodes, accent=None),)
        nodes.append(
            ui.choices(
                *(
                    ui.choice(category.value, key=category.value, emoji=BUILD_CATEGORY_EMOJI[category])
                    for category in BuildCategory
                    if category is not self.build.category
                ),
                on_change=self._choose,
                selection=(change.category.value,) if change is not None else (),
                key="category",
                placeholder=tr(t"build-category-choose = Choose the new build kind"),
            )
        )
        if change is not None:
            destination = change.category.value
            staged = Build.from_spec(change.spec(self.build))
            nodes.append(
                ui.paragraph(
                    Text.join(
                        "\n",
                        (
                            tr(t"build-category-destination = New build kind: {destination}"),
                            *_facts(staged),
                        ),
                    )
                )
            )
            nodes.append(
                ui.paragraph(
                    tr(
                        t"build-category-preserved = The build ID, credits, links, overall dimensions, and tags carry over. "
                        t"Facts specific to the old build kind stay in edit history."
                    )
                )
            )
            controls = []
            if isinstance(staged, Door | Extender):
                controls.append(
                    ui.action(
                        tr(t"build-category-edit-details = Edit new details"), sd.on_press(self._details), key="details"
                    )
                )
            if isinstance(staged, Door):
                controls.append(
                    ui.action(
                        tr(t"build-category-edit-timings = Edit door timings"),
                        sd.on_press(self._timings),
                        key="timings",
                    )
                )
            controls.append(
                ui.action(
                    tr(t"build-category-confirm = Change build kind"),
                    sd.on_press(self._apply),
                    key="confirm",
                    tone=ui.Tone.WARNING,
                )
            )
            nodes.append(ui.actions(*controls, key="category-actions", overflow="menu"))
        return (ui.section(*nodes, accent=None),)

    async def _choose(self, event: ui.ChoiceEvent) -> None:
        category = BuildCategory(event.selected[0])
        if category is not self.build.category and (self.change is None or self.change.category is not category):
            self.change = BuildCategoryChange(category=category)

    async def _details(self, event: PressEvent) -> None:
        base = self.change
        if base is None:
            return
        if base.category is BuildCategory.DOOR:
            door = base.door or DoorChanges()
            staged = Build.from_spec(base.spec(self.build))
            assert isinstance(staged, Door)
            width, height, depth = staged.pictured.door_dimensions
            fields = (
                ui.forms.ChoiceField(
                    key="orientation",
                    label=tr(t"submissions-application-forms-door-orientation = Door type"),
                    required=False,
                    default=door.orientation,
                    options=tuple(
                        ui.forms.ChoiceOption(value, value, value) for value in ("Door", "Skydoor", "Trapdoor")
                    ),
                ),
                _size_field("width", tr(t"expandable-size-width = Opening width"), width),
                _size_field("height", tr(t"expandable-size-height = Opening height"), height),
                _size_field("depth", tr(t"expandable-size-depth = Opening depth"), depth),
            )

            async def submitted(event: ui.SubmitEvent) -> None:
                if self.change != base:
                    return
                values = event.values
                dimensions = (values["width"], values["height"], values["depth"])
                self.change = BuildCategoryChange(
                    category=base.category,
                    door=DoorChanges.model_validate(
                        door.model_dump(exclude_unset=True)
                        | {
                            "orientation": values["orientation"],
                            "door_dimensions": dimensions,
                        }
                    ),
                )

        elif base.category is BuildCategory.EXTENDER:
            extender = base.extender or ExtenderChanges()
            fields = (
                ui.forms.ChoiceField(
                    key="orientation",
                    label=tr(t"submissions-application-forms-movement-orientation = Direction"),
                    required=False,
                    default=extender.orientation,
                    options=tuple(
                        ui.forms.ChoiceOption(value, value, value) for value in ("Horizontal", "Upward", "Downward")
                    ),
                ),
                _size_field(
                    "extension_length",
                    tr(t"submissions-application-forms-extension-length = Extension length"),
                    extender.extension_length,
                ),
                _tick_field(
                    "extension_time",
                    tr(t"build-category-extension-ticks = Extension (game ticks)"),
                    extender.extension_time,
                ),
                _tick_field(
                    "retraction_time",
                    tr(t"build-category-retraction-ticks = Retraction (game ticks)"),
                    extender.retraction_time,
                ),
            )

            async def submitted(event: ui.SubmitEvent) -> None:
                if self.change == base:
                    self.change = BuildCategoryChange(
                        category=base.category, extender=ExtenderChanges.model_validate(event.values)
                    )

        else:
            return
        await event.present_form(
            ui.forms.FormSpec(tr(t"build-category-new-details = New build kind details"), fields),
            key="category-details",
            on_submit=submitted,
        )

    async def _timings(self, event: PressEvent) -> None:
        base = self.change
        if base is None or base.category is not BuildCategory.DOOR:
            return
        door = base.door or DoorChanges()
        labels = {
            "normal_opening_time": tr(t"build-category-opening-ticks = Opening time (game ticks)"),
            "normal_closing_time": tr(t"build-category-closing-ticks = Closing time (game ticks)"),
            "visible_opening_time": tr(t"build-category-visible-opening-ticks = Visible opening time (game ticks)"),
            "visible_closing_time": tr(t"build-category-visible-closing-ticks = Visible closing time (game ticks)"),
        }

        async def submitted(event: ui.SubmitEvent) -> None:
            if self.change == base:
                self.change = BuildCategoryChange(
                    category=base.category,
                    door=DoorChanges.model_validate(door.model_dump(exclude_unset=True) | dict(event.values)),
                )

        fields = tuple(_tick_field(key, label, getattr(door, key)) for key, label in labels.items())
        await event.present_form(
            ui.forms.FormSpec(tr(t"build-category-door-timings = Door timings"), fields),
            key="category-timings",
            on_submit=submitted,
        )

    async def _apply(self, event: PressEvent) -> None:
        if self.conflict or self.change is None:
            return
        await event.acknowledge()
        build_id = self.build.id
        try:
            await self.controller.bind(BUILD_CATEGORY_EDIT, EditTarget.build(build_id), self.build.revision).save(
                EditValues.of(self.change.model_dump(mode="json", exclude_unset=True)),
                tr(t"build-category-history = Change build kind"),
            )
        except RevisionConflictError:
            self.conflict = True
            return
        self.complete(event, build_id)


def _size_field(key: str, label: Text, value: int | None) -> ui.forms.IntField[Literal[False]]:
    return ui.forms.IntField(key=key, label=label, required=False, minimum=1, maximum=512, default=value)


def _tick_field(key: str, label: Text, value: int | None) -> ui.forms.IntField[Literal[False]]:
    return ui.forms.IntField(key=key, label=label, required=False, minimum=0, maximum=2**63 - 1, default=value)


def _facts(build: Build) -> tuple[Text, ...]:
    details: Mapping[str, object]
    if isinstance(build, Entrance):
        pictured = build.pictured
        width, height, depth = pictured.door_dimensions
        details = {
            "Door type": build.spec().door_type if isinstance(build, Door) else None,
            "Opening width": width,
            "Opening height": height,
            "Opening depth": depth,
            "Opening time (gt)": pictured.normal_opening_time,
            "Visible opening time (gt)": pictured.visible_opening_time,
            "Closing time (gt)": pictured.normal_closing_time,
            "Visible closing time (gt)": pictured.visible_closing_time,
        }
    elif isinstance(build, Extender):
        details = {
            "Direction": build.orientation,
            "Extension length": build.extension_length,
            "Extension time (gt)": build.extension_time,
            "Retraction time (gt)": build.retraction_time,
        }
    else:
        return ()
    lines = tuple(Text(t"{label}: {value}") for label, value in details.items() if value is not None)
    if isinstance(build, Door) and isinstance(build.scaling, TileableDoor) and build.scaling.tile is not None:
        summary = tile_summary(build.scaling.tile)
        return (*lines, tr(t"expansion-one-tile = One tile: {summary}"))
    if isinstance(build, Door) and build.formulas is not None:
        summary = expansion_summary(build.formulas)
        return (*lines, tr(t"expansion-other-sizes = Other sizes: {summary}"))
    return lines
