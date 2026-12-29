"""Prepare video settings and activation rows, including detected input positions."""

from collections.abc import Awaitable, Callable, Mapping
from functools import partial
from typing import cast, override
from uuid import uuid4

from pydantic import ValidationError

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.ui import tr
from squid.core.schematics.application.video import VideoInteraction, VideoPosition, VideoRenderRequest
from squid_ui.ext.discord import ActionEvent, PressEvent, Request, ResponseSpec, Screen, SessionSpec, SubmitEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target

type VideoSubmit = Callable[[ActionEvent, VideoRenderRequest], Awaitable[None]]


class VideoEditor(Screen[VideoRenderRequest]):
    policy = ResponseSpec(timeout=300, session=SessionSpec("video-recipe"))
    seconds: int = ui.state(6)
    orbit: float = ui.state(180.0)
    simulate: bool = ui.state(True)
    interactions: Mapping[str, VideoInteraction] = ui.state(factory=dict)
    """Each activation, under an ID made for this editor."""
    activations = ui.ref()

    def __init__(
        self,
        recipe: VideoRenderRequest,
        *,
        candidates: tuple[VideoPosition, ...] = (),
        submit: VideoSubmit | None = None,
    ) -> None:
        self.recipe = recipe
        self.seconds = max(1, recipe.duration_ticks // 20)
        self.orbit = recipe.orbit_degrees
        self.simulate = recipe.simulation_enabled
        self.interactions = {uuid4().hex: item for item in recipe.interactions}
        self.submit = submit
        self.candidates = (
            widgets.Browser(
                ui.sources.ListSource(candidates),
                key="inputs",
                identity=lambda item: str(item),
                label=lambda item: " ".join(map(str, item)),
                detail=self._input_detail,
                pagination=ui.pages.auto(size=10),
                title=tr(t"video-detected-inputs = Detected input positions"),
                empty=tr(t"video-no-candidates = No detected input positions are available."),
            )
            if candidates
            else None
        )

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        nodes: list[ui.LayoutNode[ComponentsV2Target, Request]] = [
            ui.heading(tr(t"video-editor-title = Video recipe")),
            ui.note(f"{self.seconds}s · {self.orbit:g}°"),
            ui.form_trigger(
                tr(t"video-settings = Clip settings"),
                ui.forms.FormSpec[Request](
                    tr(t"video-settings = Clip settings"),
                    (
                        ui.forms.BoolField(
                            key="simulate", label=tr(t"video-simulate = Simulate the circuit"), default=self.simulate
                        ),
                        ui.forms.IntField(
                            key="seconds",
                            label=tr(t"video-seconds = Duration in seconds"),
                            minimum=1,
                            maximum=10,
                            default=self.seconds,
                        ),
                        ui.forms.FloatField(
                            key="orbit",
                            label=tr(t"video-orbit = Camera orbit in degrees"),
                            minimum=-360,
                            maximum=360,
                            default=self.orbit,
                        ),
                    ),
                ),
                key="settings",
                on_submit=self._settings,
            ),
        ]
        activations: list[ui.LayoutNode[ComponentsV2Target, Request]] = []
        for activation, item in sorted(self.interactions.items(), key=lambda entry: entry[1].tick):
            tick = item.tick
            position = (
                tr(t"video-automatic-input = Automatic input")
                if item.position is None
                else " ".join(map(str, item.position))
            )
            activations.append(
                ui.stack(
                    ui.paragraph(tr(t"video-activation-position = Tick {tick}: {position}")),
                    ui.actions(
                        ui.action(
                            tr(t"video-remove-activation = Remove activation"),
                            partial(self._remove, activation),
                            key=f"remove-{activation}",
                        ),
                        key=f"activation-{activation}",
                        overflow="menu",
                    ),
                    key=activation,
                ).unbreakable()
            )
        if activations:
            nodes.append(ui.paginated(*activations, key="activations", title="", ref=self.activations))
        nodes.append(
            ui.form_trigger(
                tr(t"video-add-activation = Add activation"),
                ui.forms.FormSpec[Request](
                    tr(t"video-add-activation = Add activation"),
                    (
                        ui.forms.IntField(
                            key="tick",
                            label=tr(t"video-tick = Tick (20 ticks per second)"),
                            minimum=0,
                            maximum=199,
                            default=20,
                        ),
                        *(
                            ui.forms.IntField(
                                key=axis,
                                label=axis.upper(),
                                required=False,
                                description=tr(
                                    t"video-coordinate-help = Leave all coordinates blank for automatic input detection."
                                ),
                            )
                            for axis in ("x", "y", "z")
                        ),
                    ),
                ),
                key="activation",
                on_submit=self._add,
            )
        )
        if self.candidates is not None:
            nodes.append(
                ui.note(tr(t"video-select-detected = Choose a detected input below to replace automatic activations."))
            )
            nodes.append(self.candidates)
        nodes.append(
            ui.actions(
                ui.action(tr(t"video-render = Render video"), self._apply, key="render"),
                ui.action(tr(t"video-cancel = Cancel"), self._cancel, key="cancel"),
                key="video-actions",
                overflow="menu",
            )
        )
        return tuple(nodes)

    def _input_detail(self, position: VideoPosition) -> ui.LayoutNode[ComponentsV2Target, Request]:
        return ui.actions(
            ui.action(tr(t"video-use-input = Use this input"), partial(self._use_input, position), key="use-input"),
            key="input-actions",
            overflow="menu",
        )

    async def _use_input(self, position: VideoPosition, event: PressEvent) -> None:
        if all(item.position is not None for item in self.interactions.values()):
            await event.notice(
                tr(
                    t"video-no-automatic-activation = Every activation already has a position. Add one with blank "
                    t"coordinates, then choose this input again."
                )
            )
            return
        self.interactions = {
            activation: item.model_copy(update={"position": position}) if item.position is None else item
            for activation, item in self.interactions.items()
        }

    async def _settings(self, event: SubmitEvent) -> None:
        self.seconds = cast(int, event.values["seconds"])
        self.orbit = cast(float, event.values["orbit"])
        self.simulate = cast(bool, event.values["simulate"])

    async def _add(self, event: SubmitEvent) -> None:
        coordinates = tuple(event.values.get(axis) for axis in ("x", "y", "z"))
        if any(value is not None for value in coordinates) and any(value is None for value in coordinates):
            await event.notice(
                tr(t"video-coordinates-required = Enter all three coordinates, or leave all three blank.")
            )
            return
        if len(self.interactions) >= 16:
            await event.notice(tr(t"video-too-many-activations = A video can contain at most 16 activations."))
            return
        item = VideoInteraction(
            tick=cast(int, event.values["tick"]),
            position=None if coordinates[0] is None else cast(VideoPosition, coordinates),
        )
        activation = uuid4().hex
        self.interactions = {**self.interactions, activation: item}
        event.reveal(self.activations, activation)

    async def _remove(self, activation: str, _event: PressEvent) -> None:
        self.interactions = {key: item for key, item in self.interactions.items() if key != activation}

    async def _apply(self, event: PressEvent) -> None:
        try:
            recipe = VideoRenderRequest.model_validate(
                self.recipe.model_dump()
                | {
                    "duration_ticks": self.seconds * 20,
                    "orbit_degrees": self.orbit,
                    "simulation_enabled": self.simulate,
                    "interactions": tuple(sorted(self.interactions.values(), key=lambda item: item.tick))
                    if self.simulate
                    else (),
                }
            )
        except ValidationError:
            await event.notice(
                tr(
                    t"video-activation-outside-clip = Every activation must be before the end of the clip. Increase the duration or remove late activations."
                )
            )
            return
        if self.submit is not None:
            await self.submit(event, recipe)
        self.complete(event, recipe)

    async def _cancel(self, event: PressEvent) -> None:
        self.cancel(event)
